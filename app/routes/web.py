# app/routes/web.py
import logging

from flask import Blueprint, jsonify, redirect, make_response, request

from app.utils.i18n import COOKIE_NAME, LANGUAGES

log = logging.getLogger(__name__)
web_bp = Blueprint('web', __name__)


@web_bp.route('/')
def index():
    return redirect('/dashboard/')


@web_bp.route('/i18n/set-language', methods=['POST'])
def set_language():
    """Persist the chosen language in a cookie and redirect back."""
    data = request.get_json(silent=True) or {}
    lang = (data.get('lang') or request.args.get('lang') or '').strip()
    if lang not in LANGUAGES:
        return jsonify({'success': False, 'message': 'Unsupported language'}), 400
    resp = make_response(jsonify({'success': True, 'lang': lang}))
    resp.set_cookie(COOKIE_NAME, lang, max_age=60 * 60 * 24 * 365, httponly=True, samesite='Lax')
    return resp


@web_bp.route('/health')
@web_bp.route('/healthz')
def health():
    """Liveness + DB reachability. Unauthenticated by design (Render health
    check); never returns exception text."""
    try:
        from database.db_manager import db
        if db.is_healthy():
            return jsonify({'status': 'ok', 'db': 'connected'})
        return jsonify({'status': 'error', 'db': 'disconnected'}), 503
    except Exception:  # noqa: BLE001
        log.exception("health check failed")
        return jsonify({'status': 'error', 'db': 'unavailable'}), 503
