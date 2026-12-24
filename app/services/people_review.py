"""Admin follow-ups: shifts nobody closed, and switching deactivated vendors or guards back on."""
from __future__ import annotations

from datetime import datetime, timedelta

from app.security.service_guard import audit_event
from app.utils import now_ist
from database.db_manager import db

OPEN_SHIFT_HOURS = 16    # an open shift older than this is flagged; nothing is closed automatically
MAX_SHIFT_HOURS = 24
_TABLES = {"vendor": "vendors", "security": "security_staff"}


def _now() -> datetime:
    return now_ist().replace(tzinfo=None)    # gate_access holds IST wall-clock time


def stale_shifts(society_id: int) -> list[dict]:
    rows = db._execute(
        """SELECT g.id, g.role, g.time_in, COALESCE(s.name, u.name, u.email, 'Unknown') AS name
             FROM gate_access g
             LEFT JOIN security_staff s ON g.role = 'SEC' AND s.id = g.entity_id AND s.society_id = g.society_id
             LEFT JOIN users u ON g.role <> 'SEC' AND u.id = g.entity_id AND u.society_id = g.society_id
            WHERE g.society_id = %s AND g.role IN ('ACC', 'SPV', 'STF', 'SEC')
              AND g.time_out IS NULL AND g.time_in < %s
            ORDER BY g.time_in""",
        (society_id, _now() - timedelta(hours=OPEN_SHIFT_HOURS)), fetch_all=True)
    return [dict(r) for r in rows or []]


def close_shift(society_id: int, actor_id: int, shift_id: int, time_out: str) -> tuple[bool, str]:
    """Record the real clock-out time the admin confirmed."""
    shift = next((s for s in stale_shifts(society_id) if s["id"] == int(shift_id)), None)
    if not shift:
        return False, "That shift is no longer awaiting review."
    try:
        out = datetime.fromisoformat(time_out or "").replace(tzinfo=None)
    except ValueError:
        return False, "Enter the date and time the person left."
    if not shift["time_in"] < out <= min(_now(), shift["time_in"] + timedelta(hours=MAX_SHIFT_HOURS)):
        return False, f"Clock-out must be after clock-in, within {MAX_SHIFT_HOURS} hours of it and not in the future."
    row = db._execute("UPDATE gate_access SET time_out = %s, updated_by = %s "
                      "WHERE id = %s AND society_id = %s AND time_out IS NULL RETURNING id",
                      (out, actor_id, int(shift_id), society_id), fetch_one=True)
    if not row:
        return False, "That shift has already been closed."
    audit_event("SHIFT_CLOSED_ON_REVIEW", "gate_access", shift_id, after={"time_out": out.isoformat()},
                society_id=society_id)
    return True, "Shift closed."


def inactive_people(society_id: int) -> list[dict]:
    rows = db._execute(
        """SELECT 'vendor' AS kind, id, COALESCE(business_name, name) AS name FROM vendors
            WHERE society_id = %s AND active = FALSE
           UNION ALL
           SELECT 'security', id, name FROM security_staff WHERE society_id = %s AND active = FALSE
            ORDER BY 1, 3""", (society_id, society_id), fetch_all=True)
    return [dict(r) for r in rows or []]


def reactivate(society_id: int, actor_id: int, kind: str, person_id: int) -> tuple[bool, str]:
    """Switch a vendor or guard back on; a database trigger re-enables the linked login."""
    table = _TABLES.get(kind)
    if not table:
        return False, "Choose a vendor or guard."
    row = db._execute(f"UPDATE {table} SET active = TRUE, updated_by = %s "
                      "WHERE id = %s AND society_id = %s AND active = FALSE RETURNING id",
                      (actor_id, int(person_id), society_id), fetch_one=True)
    if not row:
        return False, "Already active, or not found."
    audit_event("PERSON_REACTIVATED", table, person_id, society_id=society_id)
    return True, "Reactivated. Their login works again."
