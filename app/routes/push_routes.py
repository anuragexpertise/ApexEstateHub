import ipaddress
import logging
import os
from urllib.parse import urlsplit

from flask import Blueprint, jsonify, request

from app.auth.jwt_handler import authenticate_bearer
from app.services.push_service import (
    remove_push_subscription,
    save_push_subscription,
)

logger = logging.getLogger(__name__)
push_bp = Blueprint('push', __name__)

VAPID_PUBLIC_KEY = os.getenv('VAPID_PUBLIC') or os.getenv('VAPID_PUBLIC_KEY')


def _is_public_https(url):
    """The server POSTs to whatever endpoint is stored, so refuse plain HTTP and local or private addresses."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or '').rstrip('.')
    except (TypeError, ValueError, AttributeError):
        return False
    if parts.scheme != 'https' or '.' not in host and ':' not in host:
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return not host.endswith(('.localhost', '.local', '.internal'))


def _bearer_user_id():
    """Return (user_id, error_response). The user is re-resolved from the
    database and the token must be an ACCESS token (refresh tokens used to be
    accepted here)."""
    header = request.headers.get('Authorization', '')
    token = header.removeprefix('Bearer ')
    if not token:
        return None, (jsonify({'error': 'Authorization token required'}), 401)
    user, error = authenticate_bearer(token)
    if error:
        return None, (jsonify({'error': 'Invalid or expired token'}), 401)
    return user.id, None

@push_bp.route('/api/push/vapid-public-key')
def vapid_public_key():
    if not VAPID_PUBLIC_KEY:
        return jsonify({'error': 'VAPID public key not configured'}), 500
    return jsonify({'publicKey': VAPID_PUBLIC_KEY})

@push_bp.route('/api/push/subscribe', methods=['POST'])
def subscribe():
    """Save browser push subscription"""
    try:
        data = request.get_json()
        
        if not data or not _is_public_https(data.get('endpoint')):
            return jsonify({'error': 'Invalid subscription data'}), 400
        
        user_id, _auth_err = _bearer_user_id()
        if _auth_err:
            return _auth_err
        
        success = save_push_subscription(user_id, data)
        
        if success:
            logger.info(f"Push subscription saved for user {user_id}")
            return jsonify({'message': 'Subscription saved successfully'}), 200
        else:
            return jsonify({'error': 'Failed to save subscription'}), 500
            
    except Exception:
        logger.exception("Subscribe error")
        return jsonify({'error': 'Failed to save subscription'}), 500

@push_bp.route('/api/push/subscription', methods=['DELETE'])
def delete_subscription():
    """Delete push subscription"""
    try:
        user_id, _auth_err = _bearer_user_id()
        if _auth_err:
            return _auth_err
        data = request.get_json(silent=True) or {}
        endpoint = data.get('endpoint')
        if endpoint:
            remove_push_subscription(user_id, endpoint)
        else:
            from database.db_manager import db
            db._execute(
                "DELETE FROM push_subscriptions WHERE user_id = %s",
                (user_id,),
            )
        
        logger.info(f"Push subscription deleted for user {user_id}")
        return jsonify({'message': 'Subscription deleted successfully'}), 200
        
    except Exception:
        logger.exception("Delete subscription error")
        return jsonify({'error': 'Failed to delete subscription'}), 500


@push_bp.route('/api/push/fcm-token', methods=['POST'])
def save_fcm_token():
    """Save FCM registration token for mobile push notifications."""
    try:
        data = request.get_json()
        fcm_token = data.get('fcm_token') if data else None
        if not fcm_token or not isinstance(fcm_token, str):
            return jsonify({'error': 'fcm_token is required'}), 400

        user_id, _auth_err = _bearer_user_id()
        if _auth_err:
            return _auth_err
        from database.db_manager import db
        db._execute(
            "UPDATE users SET push_token = %s, push_enabled = TRUE WHERE id = %s",
            (fcm_token, user_id)
        )
        logger.info(f"FCM token saved for user {user_id}")
        return jsonify({'message': 'FCM token saved'}), 200
    except Exception:
        logger.exception("Save FCM token error")
        return jsonify({'error': 'Failed to save FCM token'}), 500


@push_bp.route('/api/push/fcm-token', methods=['DELETE'])
def delete_fcm_token():
    """Remove stored FCM token."""
    try:
        user_id, _auth_err = _bearer_user_id()
        if _auth_err:
            return _auth_err
        from database.db_manager import db
        db._execute(
            "UPDATE users SET push_token = NULL, push_enabled = FALSE WHERE id = %s",
            (user_id,)
        )
        logger.info(f"FCM token deleted for user {user_id}")
        return jsonify({'message': 'FCM token removed'}), 200
    except Exception:
        logger.exception("Delete FCM token error")
        return jsonify({'error': 'Failed to remove FCM token'}), 500
