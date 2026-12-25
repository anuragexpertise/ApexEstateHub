# app/routes/auth.py

import logging

import jwt
from flask import Blueprint, jsonify, request, session
from flask_login import current_user, login_required, login_user, logout_user

# SECURITY (fixed 2026-08): JWT_SECRET and token generation now come from
# app.auth.jwt_handler — the single source of truth. This module used to
# define its own JWT_SECRET with a different fallback default, which risked
# login-minted tokens and @token_required-verified tokens using different
# signing keys if JWT_SECRET_KEY was ever unset in an environment.
#
# BUG FIX: this used to import generate_tokens_for AS generate_tokens and then call
# generate_tokens(user_obj). generate_tokens_for takes (user_id, email, role, society_id), so every call here
# raised TypeError (login and refresh answered 500 after the session was already created). generate_tokens(user)
# is the User-taking wrapper and is what these routes need.
from app.auth.jwt_handler import (
    JWT_SECRET,
    _portal_kw,
    generate_tokens,
    issued_before_password_change,
    token_required,
)
from app.models.user import User
from app.security import portals as portal_choice
from app.security.roles import portal_home
from app.utils.rate_limit import rate_ok
from database.db_manager import db

log = logging.getLogger(__name__)

auth_bp = Blueprint('auth', __name__, url_prefix='/auth')


def _redirect_url(role, society_id):
    return portal_home(role)


# ── Login ─────────────────────────────────────────────

@auth_bp.route('/login', methods=['POST'])
def login():
    data       = request.json or {}
    email      = data.get('email')
    password   = data.get('password')
    pin        = data.get('pin')
    pattern    = data.get('pattern')
    society_id = data.get('society_id')
    method     = data.get('method', 'password')
    # An owner who holds a committee seat may ask for the Admin portal ("portal": "admin"); everybody else, and
    # anyone who does not ask, opens the Owner portal. The request is re-checked against the committee table.
    wanted_portal = data.get('portal')
    # PIN / pattern only work from a trusted device: the token comes in the JSON body (native clients) or from the
    # httpOnly "eh_device" cookie (browsers). It is issued after a PASSWORD login with "remember_device": true.
    device_token = data.get('device_token') or None

    # IP-based rate limit on password logins: 5 attempts per minute per client IP.
    if method == 'password':
        _ip = request.remote_addr or "unknown"
        if not rate_ok(f"login:{_ip}", 5, 60.0):
            log.warning("Login rate limit exceeded for ip=%s", _ip)
            return jsonify({'success': False, 'message': 'Too many login attempts. Try again later.'}), 429

    user_dict = None

    try:
        if method == 'password' and password:
            from app.services.auth_service import authenticate_user
            user_dict = authenticate_user(email, password, society_id)
        elif method == 'pin' and pin:
            from app.services.auth_service import authenticate_pin
            user_dict = authenticate_pin(email, pin, society_id, device_token)
        elif method == 'pattern' and pattern:
            from app.services.auth_service import authenticate_pattern
            user_dict = authenticate_pattern(email, pattern, society_id, device_token)
        else:
            return jsonify({'success': False, 'message': 'Invalid authentication method'}), 400
    except Exception:
        # DB/network failure during auth — never let this 500 uncaught.
        # A bare 500 has no JSON body, which login.html's fetch().then(r=>r.json())
        # can't parse; it falls into a generic catch and mislabels a DB outage
        # as a network error. Returning real JSON here keeps the message accurate.
        import logging
        logging.getLogger(__name__).exception("Login DB/service error (method=%s)", method)
        return jsonify({
            'success': False,
            'message': 'Service temporarily unavailable — please try again shortly',
        }), 503

    if not user_dict:
        return jsonify({'success': False, 'message': 'Invalid credentials'}), 401

    # A13: expired society plans cannot log in (master has no society and is exempt).
    if user_dict.get('role') != 'master':
        from app.security.plan_guard import PLAN_EXPIRED_MESSAGE, society_plan_expired
        if society_plan_expired(user_dict.get('society_id')):
            return jsonify({'success': False, 'message': PLAN_EXPIRED_MESSAGE}), 403

    portals = user_dict.get('portals') or []
    portal = portal_choice.resolve_portal(
        portals, wanted_portal,
        portal_choice.preferred_portal(user_dict.get('society_id'), user_dict['user_id'], portals))
    role = portal_choice.role_for_portal(portal) if portal else user_dict['role']
    if portal:
        portal_choice.remember_portal(portal)
    else:
        portal_choice.forget_portal()

    user_obj = User(
        user_id=user_dict['user_id'],
        email=user_dict['email'],
        role=role,
        society_id=user_dict.get('society_id'),
        linked_id=user_dict.get('linked_id'),
        portal=portal,
        portals=portals,
    )
    login_user(user_obj, remember=data.get('remember', False))

    from app.services import device_service
    issued_device_token = None
    if method == 'password':
        issued_device_token = device_service.after_password_login(user_obj.id, bool(data.get('remember_device')))
    else:
        device_service.after_quick_login()

    access_token, refresh_token, _ajti, _rjti = generate_tokens(user_obj)

    body = {
        'success':       True,
        'access_token':  access_token,
        'refresh_token': refresh_token,
        'user':          user_obj.to_dict(),
        'redirect':      _redirect_url(user_obj.role, user_obj.society_id),
        'portal':        portal,
        'portals':       portals,
    }
    if issued_device_token:
        body['device_token'] = issued_device_token     # for clients that cannot keep the cookie; shown once
    return jsonify(body)


# ── Token refresh ─────────────────────────────────────────────

@auth_bp.route('/refresh', methods=['POST'])
def refresh_token():
    data  = request.json or {}
    token = data.get('refresh_token')
    if not token:
        return jsonify({'success': False, 'message': 'Refresh token required'}), 400
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=['HS256'], options={'require': ['exp']})
        if payload.get('type') != 'refresh':
            raise ValueError('Not a refresh token')
    except jwt.ExpiredSignatureError:
        return jsonify({'success': False, 'message': 'Refresh token expired'}), 401
    except Exception:  # noqa: BLE001
        return jsonify({'success': False, 'message': 'Invalid refresh token'}), 401

    from app.auth.token_blacklist import is_blacklisted
    if payload.get('jti') and is_blacklisted(payload['jti']):
        return jsonify({'success': False, 'message': 'Session ended - please sign in again'}), 401

    try:
        user = User.get(payload['user_id'], **_portal_kw(payload))
    except Exception:
        # DB/network failure looking up the user — distinct from "bad token"
        import logging
        logging.getLogger(__name__).exception("Token refresh DB error")
        return jsonify({
            'success': False,
            'message': 'Service temporarily unavailable — please try again shortly',
        }), 503

    if not user:
        return jsonify({'success': False, 'message': 'User not found'}), 401

    # A password change or reset voids every refresh token issued before it (see jwt_handler.password_changed_epoch).
    if issued_before_password_change(user.id, payload.get('iat')):
        return jsonify({'success': False, 'message': 'Session ended - please sign in again'}), 401

    # user.role is already resolved by User.get() (admin + no society +
    # is_master_admin -> master). The old "no society => master" shortcut
    # here ignored the is_master_admin flag, so it could promote an
    # unflagged society-less admin to master in the token.
    access_token, _rt, _ajti, _rjti = generate_tokens(user)
    return jsonify({'success': True, 'access_token': access_token})


# ── Owner / Admin portal switch (office-bearers) ───────────────────────────────────────────────────────────

@auth_bp.route('/portal', methods=['POST'])
@token_required
def switch_portal(acting_user):
    """Move an office-bearer between the Owner and Admin portals. Returns a fresh token pair that carries the choice.

    Admin is granted only while a committee seat is held today (checked inside portals.switch_portal)."""
    wanted = (request.get_json(silent=True) or {}).get('portal')
    user, err = portal_choice.switch_portal(acting_user.id, wanted)
    if err:
        return jsonify({'success': False, 'message': err}), 403
    access_token, refresh_token, _ajti, _rjti = generate_tokens(user)
    return jsonify({
        'success':       True,
        'access_token':  access_token,
        'refresh_token': refresh_token,
        'user':          user.to_dict(),
        'portal':        user.portal,
        'portals':       user.portals,
        'redirect':      _redirect_url(user.role, user.society_id),
    })


# ── Logout ────────────────────────────────────────────────────

@auth_bp.route('/logout', methods=['POST'])
@login_required
def logout():
    from app.services import device_service
    device_service.sign_out_this_device((request.get_json(silent=True) or {}).get('device_token'))  # this device needs the password next time
    # Revoke the bearer (JWT) access token, if one was used, so it can't be
    # replayed after logout even before its natural expiry.
    token = (request.headers.get('Authorization') or '').removeprefix('Bearer ').strip()
    if token:
        try:
            from app.auth.jwt_handler import verify_token
            from app.auth.token_blacklist import _exp_to_tstz, blacklist_token
            payload = verify_token(token)
            if not payload.get('error'):
                jti = payload.get('jti')
                if jti:
                    blacklist_token(
                        jti, current_user.id, 'access',
                        _exp_to_tstz(payload.get('exp')), reason='logout',
                    )
        except Exception:
            log.exception("logout token revocation failed")
    from app.services.session_end import end_credentials
    end_credentials({'refresh_token': (request.get_json(silent=True) or {}).get('refresh_token')})
    logout_user()
    session.clear()
    return jsonify({'success': True, 'message': 'Logged out'})


# ── Auth check ─────────────────────────────────────────────────

@auth_bp.route('/check-auth', methods=['GET'])
def check_auth():
    if current_user.is_authenticated:
        return jsonify({'authenticated': True, 'user': current_user.to_dict()})
    return jsonify({'authenticated': False}), 401


# ── Society list (used by society_select page) ────────────────

@auth_bp.route('/societies', methods=['GET'])
def get_societies_list():
    try:
        societies = db._execute(
            "SELECT id, name, address, logo FROM societies s WHERE NOT COALESCE((to_jsonb(s)->>'login_hidden')::boolean, FALSE) ORDER BY name",
            fetch_all=True,
        )
        return jsonify({'societies': societies or []})
    except Exception:
        import logging
        logging.getLogger(__name__).exception("societies list failed")
        return jsonify({'error': 'Unable to load societies'}), 500


# ── Push notification subscription ─────────────────────────────

@auth_bp.route('/subscribe-push', methods=['POST'])
@login_required
def subscribe_push():
    try:
        subscription = request.json
        if not subscription:
            return jsonify({'success': False, 'message': 'No subscription data'}), 400
        from app.services.push_service import save_push_subscription
        ok = save_push_subscription(current_user.id, subscription)
        return jsonify({'success': ok})
    except Exception:
        log.exception("subscribe-push failed for user %s", current_user.id)
        return jsonify({'success': False, 'message': 'Unable to save subscription. Try again shortly.'}), 500


@auth_bp.route('/unsubscribe-push', methods=['POST'])
@login_required
def unsubscribe_push():
    try:
        from app.services.push_service import (
            get_push_subscriptions,
            remove_push_subscription,
        )
        subs = get_push_subscriptions(current_user.id)
        for sub in subs:
            remove_push_subscription(current_user.id, sub["endpoint"])
        return jsonify({'success': True})
    except Exception:
        log.exception("unsubscribe-push failed for user %s", current_user.id)
        return jsonify({'success': False, 'message': 'Unable to remove subscription. Try again shortly.'}), 500
