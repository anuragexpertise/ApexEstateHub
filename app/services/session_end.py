"""What sign-out must undo besides the Flask session: the JWT pair and this browser's push subscription."""
import logging
from urllib.parse import unquote

from flask import request

from app.auth.jwt_handler import revoke_token
from app.services.push_service import remove_push_subscription

log = logging.getLogger(__name__)

PUSH_COOKIE = 'eh_push_endpoint'   # set by static/js/push.js


def end_credentials(auth):
    """Revoke the tokens held in `auth` and stop pushing to this browser. Never raises: sign-out must complete."""
    auth = auth or {}
    user_id = None
    for key in ('access_token', 'refresh_token'):
        try:
            user_id = revoke_token(auth.get(key)) or user_id
        except Exception:  # noqa: BLE001
            log.exception("could not revoke %s at sign-out", key)
    endpoint = unquote(request.cookies.get(PUSH_COOKIE, ''))
    if user_id and endpoint:
        remove_push_subscription(user_id, endpoint)
