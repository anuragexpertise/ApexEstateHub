# app/routes/scan.py
"""
Server-side QR scan endpoint.
POST /api/scan-qr  { "imageData": "data:image/png;base64,..." }
→ { "status": "success"|"error", "qr_data": "...", "message": "..." }

Uses OpenCV's built-in QRCodeDetector (cv2.QRCodeDetector) rather than
pyzbar/zbar. pyzbar is a ctypes wrapper around the native libzbar shared
library — it doesn't ship with the pip package, and Render's native Python
runtime has no apt/Aptfile mechanism to install system packages (Render's
own docs list "your project requires OS-level packages" as one of the
specific cases where you need to switch to a Dockerfile-based deploy
instead). opencv-python-headless is a pure pip dependency already in
requirements.txt and its QRCodeDetector needs nothing extra at the OS
level, so this keeps the app on Render's native runtime with zero deploy
config changes.

Trade-off: cv2.QRCodeDetector is somewhat less tolerant of extreme angles/
blur/low light than zbar. For a gate-scanning use case (static printed QR,
held reasonably flat) this is normally more than sufficient. If you later
need zbar's robustness, that requires moving this service to a Dockerfile
deploy on Render (apt-get install libzbar0 there) and reverting to pyzbar.
"""
import base64
import logging

import numpy as np
from flask import Blueprint, jsonify, request
from flask_login import current_user

scan_bp = Blueprint("scan", __name__, url_prefix="/api")
log = logging.getLogger(__name__)

# The scanner UI posts one frame every 2 s (30/minute) for as long as the camera
# is on, whether or not a QR is in view. The limit leaves room for camera
# restarts and up to three gate devices sharing one login.
_SCAN_LIMIT = 90
_SCAN_WINDOW_SECONDS = 60.0

# ~6 MB of decoded image as a base64 data URL; a camera frame is far smaller.
_MAX_IMAGE_CHARS = 8_000_000


@scan_bp.route("/scan-qr", methods=["POST"])
def scan_qr():
    # This endpoint decodes arbitrary uploaded images with OpenCV; it used to be
    # reachable with no session at all (free CPU for anyone on the internet).
    # Same-origin fetches from the scanner UI carry the session cookie.
    if not current_user.is_authenticated:
        return jsonify({"status": "error", "message": "Authentication required"}), 401
    # OpenCV decoding is CPU-heavy, so frames are capped per user.
    from app.utils.rate_limit import rate_ok, retry_after
    key = f"scan:{current_user.get_id()}"
    if not rate_ok(key, _SCAN_LIMIT, _SCAN_WINDOW_SECONDS):
        wait = retry_after(key, _SCAN_WINDOW_SECONDS)
        return (jsonify({"status": "error", "message": "Too many scans, slow down"}),
                429, {"Retry-After": str(wait)})
    if not request.is_json:
        return jsonify({"status": "error", "message": "Expected JSON"}), 400

    data       = request.get_json(silent=True) or {}
    image_data = data.get("imageData", "")

    if not image_data:
        return jsonify({"status": "error", "message": "No imageData provided"}), 400
    if len(image_data) > _MAX_IMAGE_CHARS:
        return jsonify({"status": "error", "message": "Image too large"}), 413

    # Strip data-URL header
    try:
        _header, encoded = image_data.split(",", 1)
        img_bytes = base64.b64decode(encoded)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"status": "error", "message": f"Decode error: {exc}"}), 400

    # OpenCV decode
    try:
        import cv2
        arr   = np.frombuffer(img_bytes, np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return jsonify({"status": "error", "message": "Could not decode image"}), 400
    except Exception as exc:  # noqa: BLE001
        log.exception("scan-qr: OpenCV error")
        return jsonify({"status": "error", "message": f"OpenCV error: {exc}"}), 500

    # QR detection — cv2's built-in detector, no native zbar library needed
    try:
        detector = cv2.QRCodeDetector()
        qr_data, _points, _ = detector.detectAndDecode(frame)
    except Exception as exc:  # noqa: BLE001
        log.exception("scan-qr: QR detect error")
        return jsonify({"status": "error", "message": f"QR detect error: {exc}"}), 500

    if not qr_data:
        return jsonify({"status": "error", "message": "No QR code detected"}), 200

    return jsonify({
        "status":   "success",
        "qr_data":  qr_data.strip(),
        "message":  "QR decoded",
    }), 200
