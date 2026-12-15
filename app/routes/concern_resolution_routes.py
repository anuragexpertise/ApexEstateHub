# app/routes/concern_resolution_routes.py
"""
GET /concern-resolution/<note_id>/photo — the photo attached to a concern's resolution note.

Society and role come from the Flask-Login session, never the URL. Allowed: admin and supervisor of the
society, the note's author, and the apartment that raised the concern. Other staff cannot fetch it.
"""
from __future__ import annotations

from flask import Blueprint, Response, abort

from app.security.audit_context import (
    get_current_linked_id,
    get_current_society_id,
    get_current_user_id,
    get_current_user_role,
)
from app.services import concern_resolution as cr

concern_resolution_bp = Blueprint("concern_resolution", __name__, url_prefix="/concern-resolution")


def may_view(role, user_id, linked_id, row) -> bool:
    if role in ("admin", "supervisor"):
        return True
    if user_id is not None and row.get("author_id") == user_id:
        return True
    if role == "apartment":
        return (row.get("created_by") == user_id) or (
            linked_id is not None and row.get("apartment_id") == linked_id)
    return False


def _session_scope():
    """(user_id, society_id) of the signed-in user, from the server session; 401 with no session."""
    uid = get_current_user_id()
    sid = get_current_society_id()
    if uid is None or not sid:
        abort(401)
    return uid, int(sid)


@concern_resolution_bp.route("/<int:note_id>/photo")
def photo(note_id: int):
    uid, sid = _session_scope()
    row = cr.get_photo(note_id, sid)
    if not row:
        abort(404)
    if not may_view(get_current_user_role(), uid, get_current_linked_id(), row):
        abort(403)
    resp = Response(bytes(row["photo"]), mimetype=row.get("photo_mime") or "image/webp")
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp
