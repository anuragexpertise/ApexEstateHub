# app/security/portals.py
"""
Owner portal / Admin portal choice for an office-bearer.

A flat owner who holds a seat on the Managing Committee has ONE login with TWO faces:

  * the Owner portal  (session role "apartment"): their flat, their gate pass (APT), their vote;
  * the Admin portal  (session role "admin"):     committee work, their admin pass (ADM).

The stored users.role is NOT touched (database functions and the ADM gate-pass check read it); only the SESSION role
follows the portal the person chose. The choice lives in the server-side session (and in a `portal` claim of API
tokens), is re-checked against the committee_offices table on every request (User.get), and the Admin portal can
never be reached once the seat has ended. Owner is always the safe default.
"""
from __future__ import annotations

from flask import has_request_context, session

from database.db_manager import db

PORTAL_OWNER = "owner"
PORTAL_ADMIN = "admin"
PORTALS = (PORTAL_OWNER, PORTAL_ADMIN)

_SESSION_KEY = "portal"
_ROLE_FOR_PORTAL = {PORTAL_OWNER: "apartment", PORTAL_ADMIN: "admin"}


def has_active_office(society_id, user_id) -> bool:
    """True while this login holds a committee seat whose term has started and not ended (India time)."""
    row = db._execute(
        "SELECT 1 FROM committee_offices WHERE society_id = %s AND user_id = %s AND status = 'active' "
        "AND term_start <= (NOW() AT TIME ZONE 'Asia/Kolkata')::date "
        "AND (term_end IS NULL OR term_end >= (NOW() AT TIME ZONE 'Asia/Kolkata')::date)",
        (society_id, user_id), fetch_one=True)
    return bool(row)


def seat_holder_portals(role, society_id, user_id, linked_id, is_master_admin=False) -> list[str]:
    """The portals this login may open: [] for everybody except a flat owner who holds an active committee seat.

    `role` is the STORED role: an appointed owner is stored as 'admin' (committee_service.appoint) but is still the
    owner of a flat (linked_id), which is exactly what tells them apart from the society's own admin login."""
    if is_master_admin or not society_id or linked_id is None or role not in ("apartment", "admin"):
        return []
    return list(PORTALS) if has_active_office(society_id, user_id) else []


def normalize_portal(value) -> str | None:
    v = str(value or "").strip().lower()
    return v if v in PORTALS else None


def has_core_office(society_id, user_id) -> bool:
    """True while this login holds an active President / Secretary / Treasurer seat (India time)."""
    row = db._execute(
        "SELECT 1 FROM committee_offices WHERE society_id = %s AND user_id = %s AND status = 'active' "
        "AND office_code IN ('president','secretary','treasurer') "
        "AND term_start <= (NOW() AT TIME ZONE 'Asia/Kolkata')::date "
        "AND (term_end IS NULL OR term_end >= (NOW() AT TIME ZONE 'Asia/Kolkata')::date)",
        (society_id, user_id), fetch_one=True)
    return bool(row)


def preferred_portal(society_id, user_id, portals) -> str | None:
    """Where a login with no stated choice lands: a Core officer opens the Admin portal (reached as their office);
    everybody else with two portals opens the Owner portal. Never a portal they cannot open."""
    if not portals or PORTAL_ADMIN not in portals or not society_id:
        return None
    return PORTAL_ADMIN if has_core_office(society_id, user_id) else None


def resolve_portal(portals, wanted, preferred=None) -> str | None:
    """The portal to open: the wanted one if this login may open it; else the `preferred` landing (Admin for a Core
    officer) if allowed; else Owner. None when there is no choice. A stated 'owner' is always honoured."""
    if not portals:
        return None
    w = normalize_portal(wanted)
    if w == PORTAL_ADMIN and PORTAL_ADMIN in portals:
        return PORTAL_ADMIN
    if w is None and normalize_portal(preferred) == PORTAL_ADMIN and PORTAL_ADMIN in portals:
        return PORTAL_ADMIN
    return PORTAL_OWNER


def role_for_portal(portal) -> str:
    return _ROLE_FOR_PORTAL[portal]


def label_for_portal(portal) -> str:
    return "Admin Portal" if portal == PORTAL_ADMIN else "Owner Portal"


# ── the server-side session ──────────────────────────────────────────────────────────────────────────────────

def session_portal() -> str | None:
    return normalize_portal(session.get(_SESSION_KEY)) if has_request_context() else None


def remember_portal(portal) -> None:
    if not has_request_context():
        return
    if normalize_portal(portal):
        session[_SESSION_KEY] = portal
    else:
        session.pop(_SESSION_KEY, None)


def forget_portal() -> None:
    if has_request_context():
        session.pop(_SESSION_KEY, None)


def switch_portal(user_id, wanted):
    """Move this login to the wanted portal. Returns (user, None) or (None, reason).

    The wanted portal is only a request: User.get re-resolves it against the committee table, and Admin is refused
    unless a seat is held today. Owner is always allowed for a login that has two portals."""
    from app.models.user import User
    wanted = normalize_portal(wanted)
    if wanted is None:
        return None, "Choose the Owner Portal or the Admin Portal."
    user = User.get(user_id, portal=wanted)
    if user is None:
        return None, "Your login could not be found."
    if not user.portals:
        return None, "This login has only one portal."
    if user.portal != wanted:
        return None, "The Admin Portal opens only while you hold a seat on the Managing Committee."
    remember_portal(wanted)
    return user, None
