# app/services/document_delivery.py
"""
Save as PDF and Email for every printable document, from the signed spec (document_spec.py).

The Dash callbacks in callbacks/document_actions*.py are thin: they hand the browser's token to prepare_pdf(), which verifies it
against the SERVER session (user id, society id, role), applies an administrator's edit of the NOC / Agreement text, refuses a
blocked document, and draws the PDF with document_pdf.render_pdf(). email_document() then sends that PDF as an attachment
through mailer.send_email(), with an address check and a per-user send limit so the feature cannot be used as a mail relay.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict, deque

from app.security.audit_context import (
    get_current_society_id,
    get_current_user_id,
    get_current_user_role,
)
from app.services import document_pdf, document_spec, mailer

log = logging.getLogger(__name__)

RATE_LIMIT = 10                 # e-mails per user ...
RATE_WINDOW = 600               # ... per this many seconds (per web worker)
_sends: dict = defaultdict(deque)
_lock = threading.Lock()


class DeliveryError(Exception):
    """A problem to show the person, in plain words."""


def verified_spec(token) -> dict:
    """The verified spec for the SERVER session (user, society, role), or DeliveryError."""
    role = get_current_user_role()
    try:
        return document_spec.verify_spec(token, user_id=get_current_user_id(), society_id=get_current_society_id(),
                                         any_society=(role == "master"))
    except document_spec.SpecError as exc:
        raise DeliveryError(str(exc)) from exc


def archive_copy(spec: dict, edited_text, event: str):
    """
    The sealed, hashed PDF that document_archive files for an NOC or an Agreement (events "printed" / "issued" / "emailed"), as
    (file name, bytes); None when the document has no archive, the person is not the society's administrator, or the archive
    refuses (then the caller falls back to the plain PDF and the reason is logged). It never raises.
    """
    ar = spec.get("archive")
    if not ar or get_current_user_role() != "admin":
        return None
    sid, uid = get_current_society_id(), get_current_user_id()
    try:
        from app.services import document_archive as da
        if ar.get("kind") == "noc":
            text = edited_text[:document_spec.MAX_EDIT_CHARS] if isinstance(edited_text, str) else None
            row = da.archive_noc(sid, int(ar["id"]), text, event=event, created_by=uid,
                                 society_name=spec.get("society_name", ""), society_address=spec.get("society_address", ""))
        elif ar.get("kind") == "agreement":
            row = da.archive_agreement(sid, int(ar["id"]), event=event, created_by=uid)
        else:
            return None
        meta, data = da.read_verified(sid, row["id"])
        return (row.get("filename") or meta.get("filename") or f"{spec['filename']}.pdf"), data
    except Exception:                                                     # noqa: BLE001 - never block printing / saving
        log.exception("sealed copy of %s %s could not be filed", ar.get("kind"), ar.get("id"))
        return None


def archive_on_print(token, edited_text=None) -> None:
    """Print happens in the browser; the server files the sealed copy (administrators only, never blocks)."""
    try:
        spec = verified_spec(token)
    except DeliveryError:
        return
    if not spec.get("blocked"):
        archive_copy(spec, edited_text, "printed")


def prepare_pdf(token, edited_text=None, event: str = "issued") -> tuple[dict, str, bytes]:
    """(verified spec, file name, PDF bytes) for a card's signed token. NOC / Agreement: the administrator's sealed archive copy."""
    role = get_current_user_role()
    spec = verified_spec(token)
    if spec.get("blocked"):
        raise DeliveryError(spec["blocked"])
    sealed = archive_copy(spec, edited_text, event)
    if sealed:
        return spec, sealed[0], sealed[1]
    spec = document_spec.apply_text_edit(spec, edited_text, role=role)
    try:
        pdf = document_pdf.render_pdf(spec)
    except Exception as exc:                                              # noqa: BLE001
        log.exception("PDF for %s failed", spec.get("kind"))
        raise DeliveryError("The PDF could not be created. Please try again.") from exc
    return spec, f"{spec['filename']}.pdf", pdf


def clean_address(addr) -> str:
    from email_validator import EmailNotValidError, validate_email
    addr = (addr or "").strip()
    try:
        return validate_email(addr, check_deliverability=False).normalized
    except EmailNotValidError as exc:
        raise DeliveryError("Please enter a valid e-mail address.") from exc


def _take_slot(uid) -> None:
    now = time.monotonic()
    with _lock:
        q = _sends[uid]
        while q and now - q[0] > RATE_WINDOW:
            q.popleft()
        if len(q) >= RATE_LIMIT:
            raise DeliveryError("Too many e-mails sent in a short time. Please wait a few minutes and try again.")
        q.append(now)


def reset_rate_limit() -> None:
    with _lock:
        _sends.clear()


def email_document(token, edited_text, to_addr) -> dict:
    """
    Verify, draw and e-mail the PDF. Returns {"spec", "name", "pdf", "to", "sent"}. `sent` is False only when this server has no
    SMTP host configured; the caller then offers the PDF as a download instead. Any other problem raises DeliveryError.
    """
    to_addr = clean_address(to_addr)
    spec, name, pdf = prepare_pdf(token, edited_text, event="emailed")
    if not mailer.smtp_configured():
        return {"spec": spec, "name": name, "pdf": pdf, "to": to_addr, "sent": False}
    _take_slot(get_current_user_id())
    body = spec.get("email_body") or f"Please find attached: {spec.get('title') or 'document'}.\n\n{spec.get('society_name') or ''}".strip()
    if not mailer.send_email(to_addr, spec.get("subject") or spec.get("title") or "Document", body, attachments=[(name, pdf, "application/pdf")]):
        raise DeliveryError("The e-mail could not be sent. Please check the address and try again.")
    log.info("document %s e-mailed by user %s (society %s)", spec.get("kind"), get_current_user_id(), get_current_society_id())
    return {"spec": spec, "name": name, "pdf": pdf, "to": to_addr, "sent": True}
