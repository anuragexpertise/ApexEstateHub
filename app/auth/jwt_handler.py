import logging
import os
import time
import uuid
from functools import wraps

import jwt
from flask import jsonify, request

from app.auth.token_blacklist import _exp_to_tstz, blacklist_token, is_blacklisted
from app.models.user import User
from database.db_manager import db

log = logging.getLogger(__name__)

# ── SECURITY (fixed 2026-08): this is now the ONLY place JWT_SECRET is
# read from the environment. Previously app/routes/auth.py defined its
# own independent copy of JWT_SECRET with a DIFFERENT fallback string
# ('change-me-in-production' vs this module's 'your-jwt-secret-key-
# change-this'). Both read the same JWT_SECRET_KEY env var, so this only
# mattered if that var was ever unset in some environment — but if it
# was, tokens minted by /auth/login (routes/auth.py's fallback) would
# silently fail verification in @token_required (this module's
# fallback), and vice versa, since jwt.decode() requires an exact key
# match. app/routes/auth.py now imports JWT_SECRET and
# generate_tokens_for() from here instead of redefining them.
# SECURITY: signing-key policy now lives in app/security/secret_policy.py and is
# shared with app/config.py (Flask SECRET_KEY / Config.JWT_SECRET_KEY), so the
# two can never drift apart again. In production a missing, known-default or
# short key refuses to boot; elsewhere it falls back to a random per-process key
# (never a constant that is identical on every machine).
from app.security.secret_policy import is_production, resolve_secret  # noqa: F401

JWT_SECRET = resolve_secret('JWT_SECRET_KEY')
JWT_ACCESS_TOKEN_EXPIRES = int(os.getenv('JWT_ACCESS_TOKEN_EXPIRES', 3600))  # 1 hour  # noqa: PLW1508
JWT_REFRESH_TOKEN_EXPIRES = int(os.getenv('JWT_REFRESH_TOKEN_EXPIRES', 2592000))  # 30 days  # noqa: PLW1508


def _portal_kw(payload) -> dict:
    """{'portal': ...} when the token carries the Owner/Admin portal of an office-bearer, else nothing."""
    portal = (payload or {}).get('portal')
    return {'portal': portal} if portal else {}


def generate_tokens_for(user_id, email, role, society_id=None, portal=None):
    """
    Core token generator — everything else (generate_tokens(user) below,
    and app/routes/auth.py's login/refresh routes) wraps this so there is
    exactly one place that builds JWT payloads and signs them.

    Every token carries a unique `jti` (JWT ID) so it can be individually
    revoked via the blacklist (app/auth/token_blacklist.py) — e.g. on
    logout, password change or account disable.
    """
    now = int(time.time())
    access_jti = uuid.uuid4().hex
    refresh_jti = uuid.uuid4().hex
    access_payload = {
        'user_id': user_id,
        'email': email,
        'role': role,
        'society_id': society_id,
        'type': 'access',
        'jti': access_jti,
        'iat': now,
        'exp': now + JWT_ACCESS_TOKEN_EXPIRES
    }

    refresh_payload = {
        'user_id': user_id,
        'type': 'refresh',
        'jti': refresh_jti,
        'iat': now,
        'exp': now + JWT_REFRESH_TOKEN_EXPIRES
    }

    # Owner / Admin portal of an office-bearer. Like every claim it is only a REQUEST: User.get() re-checks it against
    # the committee table, so an expired seat cannot keep the Admin portal open through a long-lived token.
    if portal:
        access_payload['portal'] = portal
        refresh_payload['portal'] = portal

    access_token = jwt.encode(access_payload, JWT_SECRET, algorithm='HS256')
    refresh_token = jwt.encode(refresh_payload, JWT_SECRET, algorithm='HS256')

    return access_token, refresh_token, access_jti, refresh_jti


def generate_tokens(user):
    """Generate access and refresh tokens for a User model instance."""
    return generate_tokens_for(user.id, user.email, user.role, user.society_id,
                               portal=getattr(user, 'portal', None))

def verify_token(token):
    """Verify a JWT's signature and expiry and return its payload.

    The payload is only PROOF THAT WE ISSUED THIS TOKEN. Never authorise from
    its role/society claims — they go stale (a demoted admin keeps the old
    role until expiry). Use authenticate_bearer() to get the current identity.
    """
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=['HS256'], options={'require': ['exp']})
    except jwt.ExpiredSignatureError:
        return {'error': 'Token expired'}
    except jwt.InvalidTokenError:
        return {'error': 'Invalid token'}


def password_changed_epoch(user_id):
    """Whole seconds since the epoch (UTC) of the user's last password change, or None when there is no cutoff.

    users.password_changed_at is stamped by the trg_users_password_changed trigger, so every writer is covered. It is
    FLOORed, never rounded: a token is minted with a whole-second `iat`, and a sign-in half a second AFTER a change
    must not be judged older than it. The price is that a token minted in the same second BEFORE the change survives.

    A database that has not had the column added yet (run `alter_database.py --upsert`) has no cutoff; that is logged,
    not raised, so a deploy that lands before the migration does not lock everybody out."""
    try:
        row = db._execute(
            "SELECT FLOOR(EXTRACT(EPOCH FROM password_changed_at))::BIGINT AS changed FROM users WHERE id = %s",
            (user_id,), fetch_one=True)
    except Exception:  # noqa: BLE001
        log.warning("password_changed_at lookup failed for user_id=%s; no cutoff applied", user_id, exc_info=True)
        return None
    changed = (row or {}).get('changed')
    return int(changed) if changed is not None else None


def issued_before_password_change(user_id, iat):
    """True when a token minted at `iat` pre-dates the user's last password change, so it must be refused.

    A token with no usable `iat` is treated as stale, but only for an account that has a cutoff at all."""
    changed = password_changed_epoch(user_id)
    if changed is None:
        return False
    try:
        return int(iat) < changed
    except (TypeError, ValueError):
        return True


def authenticate_bearer(token, expected_type='access'):
    """Resolve a bearer token to the CURRENT user, from the database.

    Returns (user, None) on success or (None, error_message). Only the token's
    signature, expiry, type and user_id are used; role, society_id and
    linked_id are re-read from the database on every call, so a role change,
    demotion or deleted account takes effect on the next request instead of
    when the token expires. A refresh token is rejected where an access
    token is expected (it used to be accepted by every push route).

    Revocation: a blacklisted jti is refused immediately, even before expiry.
    """
    payload = verify_token(token)
    if payload.get('error'):
        return None, payload['error']
    if payload.get('type') != expected_type:
        return None, 'Invalid token type'
    jti = payload.get('jti')
    if jti and is_blacklisted(jti):
        return None, 'Token revoked'
    user_id = payload.get('user_id')
    if not user_id:
        return None, 'Invalid token'
    user = User.get(user_id, **_portal_kw(payload))
    if user is None:
        return None, 'User not found'
    if issued_before_password_change(user_id, payload.get('iat')):
        return None, 'Token revoked'        # the password changed after this token was issued
    return user, None


def revoke_token(token, reason='logout'):
    """Blacklist one of our own access or refresh tokens. Returns its user_id, or None if there was nothing to revoke."""
    if not token:
        return None
    payload = verify_token(token)
    if payload.get('error') or not payload.get('jti') or not payload.get('user_id'):
        return None
    blacklist_token(payload['jti'], payload['user_id'], payload.get('type') or 'access',
                    _exp_to_tstz(payload.get('exp')), reason=reason)
    return payload['user_id']


def refresh_access_token(refresh_token):
    """Generate new access token using refresh token.

    Refresh-token rotation: the presented refresh jti is blacklisted once a
    new access token is issued, so the old refresh token can never be reused.
    """
    payload = verify_token(refresh_token)
    if payload.get('error') or payload.get('type') != 'refresh':
        return None, 'Invalid refresh token'
    jti = payload.get('jti')
    if jti and is_blacklisted(jti):
        return None, 'Token revoked'
    user = User.get(payload.get('user_id'), **_portal_kw(payload))
    if not user:
        return None, 'User not found'
    if issued_before_password_change(user.id, payload.get('iat')):
        return None, 'Token revoked'        # a refresh token must not outlive a password change

    # Rotate: retire the refresh token just used.
    if jti:
        blacklist_token(
            jti, user.id, 'refresh',
            _exp_to_tstz(payload.get('exp')), reason='rotated',
        )

    access_token, _rt, _ajti, _rjti = generate_tokens(user)
    return access_token, None


def _bearer_from_request():
    header = request.headers.get('Authorization', '')
    return header.removeprefix('Bearer ')


def token_required(f):
    """Require a valid access token and pass the DB-resolved user as the FIRST
    argument (`def view(current_user, ...)`). Identity is re-resolved from the
    database on every request — see authenticate_bearer()."""
    @wraps(f)
    def decorated(*args, **kwargs):
        token = _bearer_from_request()
        if not token:
            return jsonify({'error': 'Token is missing'}), 401

        user, error = authenticate_bearer(token)
        if error:
            return jsonify({'error': error}), 401

        # Same shape as before, but built from the database, not the token.
        request.user_payload = {
            'user_id': user.id, 'email': user.email, 'role': user.role,
            'society_id': user.society_id, 'linked_id': user.linked_id,
            'type': 'access',
        }
        return f(user, *args, **kwargs)

    return decorated


def role_required(allowed_roles):
    """Like token_required, but also requires the CURRENT role to be allowed."""
    def decorator(f):
        @wraps(f)
        @token_required
        def decorated(current_user, *args, **kwargs):
            if current_user.role not in allowed_roles:
                return jsonify({'error': 'Insufficient permissions'}), 403
            return f(current_user, *args, **kwargs)
        return decorated
    return decorator
