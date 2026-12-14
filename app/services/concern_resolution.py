# app/services/concern_resolution.py
"""
Resolve a concern WITH evidence — remark (required) and photo (optional).

Who does what
  * Staff / Supervisor with their OWN 'assigned' row  -> resolve_own()
  * Supervisor / Admin, on behalf of the people still working
    ('assigned' rows other than an admin's own)       -> resolve_on_behalf()
  * Closing stays loaders.close_concern() (refuses while anyone is mid-job).

The status write and the note are ONE statement (CTE), so a note can never
exist for a resolve that did not happen, nor a resolve without its note.
Vendors and Security keep their one-click resolve.
"""
from __future__ import annotations

import hashlib
import logging
from io import BytesIO

from database.db_manager import db

log = logging.getLogger(__name__)

# Set to True to make a photo mandatory for the self-resolve (Staff/Supervisor).
PHOTO_REQUIRED = False
MAX_REMARK_CHARS = 1000
MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_PHOTO_BYTES = 150 * 1024
PHOTO_MAX_DIMENSION = 1024
SELF_ROLES = ("STF", "SPV")
BEHALF_ROLES = ("admin", "supervisor")


def clean_remark(remark) -> tuple[str | None, str | None]:
    text = (remark or "").strip()
    if not text:
        return None, "Add a remark describing what was done"
    if len(text) > MAX_REMARK_CHARS:
        return None, f"Remark is too long (max {MAX_REMARK_CHARS} characters)"
    return text, None


def prepare_photo(raw: bytes | None) -> tuple[tuple | None, str | None]:
    """((webp_bytes, mime, sha256), None) | (None, None) when no photo | (None, error).

    The upload is decoded and re-encoded, so whatever the client claimed
    (extension, MIME) is irrelevant and non-images are rejected."""
    if not raw:
        return None, None
    if len(raw) > MAX_UPLOAD_BYTES:
        return None, "Photo is too large (max 8 MB)"
    try:
        from PIL import Image, ImageOps
        img = Image.open(BytesIO(raw))
        img.verify()
        img = Image.open(BytesIO(raw))
        img = ImageOps.exif_transpose(img)  # phone photos arrive rotated
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")
        img.thumbnail((PHOTO_MAX_DIMENSION, PHOTO_MAX_DIMENSION))
    except Exception:  # noqa: BLE001
        return None, "That file is not a readable image"
    quality = 85
    while quality >= 20:
        buf = BytesIO()
        img.save(buf, format="WEBP", quality=quality, method=6)
        data = buf.getvalue()
        if len(data) <= MAX_PHOTO_BYTES:
            return (data, "image/webp", hashlib.sha256(data).hexdigest()), None
        quality -= 10
    return None, "Photo is too detailed to store - take a closer or simpler picture"


def resolve_own(concern_id, society_id, role_code, user_id, remark, raw_photo=None) -> tuple[bool, str]:
    """Staff / Supervisor resolves their OWN assigned row, with remark (+photo)."""
    if role_code not in SELF_ROLES or not user_id:
        return False, "Only the assigned staff or supervisor can resolve this way"
    text, err = clean_remark(remark)
    if err:
        return False, err
    photo, err = prepare_photo(raw_photo)
    if err:
        return False, err
    if PHOTO_REQUIRED and not photo:
        return False, "A photo is required to resolve this concern"
    data, mime, sha = photo if photo else (None, None, None)
    row = db._execute(
        "WITH upd AS ("
        "  UPDATE concerns_assigns SET status='resolved', resolved_by=:uid, updated_at=NOW() "
        "  WHERE concern_id=:cid AND society_id=:sid AND role=:role "
        "    AND entity_id=:uid AND status='assigned' RETURNING id) "
        "INSERT INTO concern_resolution_notes "
        "  (concern_id, assignment_id, society_id, author_id, author_role, on_behalf, remark, photo, photo_mime, photo_sha256) "
        "SELECT :cid, upd.id, :sid, :uid, :role, FALSE, :remark, :photo, :mime, :sha FROM upd "
        "RETURNING id, assignment_id",
        {"uid": user_id, "cid": concern_id, "sid": society_id, "role": role_code,
         "remark": text, "photo": data, "mime": mime, "sha": sha},
        fetch_one=True,
    )
    if not row:
        return False, "No active (assigned) assignment found for you on this concern"
    _audit(user_id, row["assignment_id"], concern_id, role_code, user_id, society_id, text)
    return True, "Marked resolved"


def resolve_on_behalf(concern_id, society_id, actor_id, actor_role, remark, raw_photo=None) -> tuple[bool, str]:
    """Supervisor / Admin resolves every non-admin row still 'assigned'."""
    if actor_role not in BEHALF_ROLES or not actor_id:
        return False, "Only a supervisor or admin can resolve on behalf of the team"
    text, err = clean_remark(remark)
    if err:
        return False, err
    photo, err = prepare_photo(raw_photo)
    if err:
        return False, err
    data, mime, sha = photo if photo else (None, None, None)
    author_role = "ADM" if actor_role == "admin" else "SPV"
    rows = db._execute(
        "WITH upd AS ("
        "  UPDATE concerns_assigns SET status='resolved', resolved_by=:uid, updated_at=NOW() "
        "  WHERE concern_id=:cid AND society_id=:sid AND role <> 'ADM' AND status='assigned' "
        "  RETURNING id, role, entity_id), "
        "note AS ("
        "  INSERT INTO concern_resolution_notes "
        "    (concern_id, assignment_id, society_id, author_id, author_role, on_behalf, remark, photo, photo_mime, photo_sha256) "
        "  SELECT :cid, (SELECT MIN(id) FROM upd), :sid, :uid, :arole, TRUE, :remark, :photo, :mime, :sha "
        "  WHERE EXISTS (SELECT 1 FROM upd) RETURNING id) "
        "SELECT upd.id, upd.role, upd.entity_id FROM upd",
        {"uid": actor_id, "cid": concern_id, "sid": society_id, "arole": author_role,
         "remark": text, "photo": data, "mime": mime, "sha": sha},
        fetch_all=True,
    ) or []
    if not rows:
        return False, "Nobody is currently working on this concern"
    for r in rows:
        _audit(actor_id, r["id"], concern_id, r["role"], r["entity_id"], society_id,
               f"resolved on behalf: {text}")
    return True, f"Marked resolved ({len(rows)} assignee{'s' if len(rows) != 1 else ''})"


def _audit(actor_id, assignment_id, concern_id, role, entity_id, society_id, remark):
    """The note row is already committed; a failed audit append must not
    turn a completed resolve into an error toast."""
    try:
        from app.services.workflow_service import log_concern_transition
        log_concern_transition(actor_id, assignment_id, concern_id, "assigned", "resolved",
                               role, entity_id, None, society_id, comment=remark[:200])
    except Exception:  # noqa: BLE001
        log.exception("concern_transitions append failed (concern=%s assignment=%s)", concern_id, assignment_id)


def list_notes(concern_id: int, society_id: int) -> list[dict]:
    """Notes for the profile card (no photo bytes)."""
    return db._execute(
        "SELECT n.id, n.assignment_id, n.author_role, n.on_behalf, n.remark, "
        "       (n.photo IS NOT NULL) AS has_photo, n.created_at, COALESCE(u.name, u.email) AS author_name "
        "FROM concern_resolution_notes n LEFT JOIN users u ON u.id = n.author_id "
        "WHERE n.concern_id=%s AND n.society_id=%s ORDER BY n.created_at",
        (concern_id, society_id), fetch_all=True,
    ) or []


def get_photo(note_id: int, society_id: int) -> dict | None:
    return db._execute(
        "SELECT n.photo, n.photo_mime, n.author_id, n.concern_id, c.apartment_id, c.created_by "
        "FROM concern_resolution_notes n JOIN concerns c ON c.id = n.concern_id "
        "WHERE n.id=%s AND n.society_id=%s AND n.photo IS NOT NULL",
        (note_id, society_id), fetch_one=True,
    )
