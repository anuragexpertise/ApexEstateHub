# app/services/employee_attendance.py
"""
Duty and attendance for the society's own employees: Accountant (ACC), Supervisor (SPV), Staff (STF), Security (SEC).

Duty is one fact: an open gate_access row (clocked in, no time_out yet) means OnDuty. That same row is the attendance
record, so nothing is kept twice. Daily attendance (first in, last out, minutes on duty) is rolled up on read by
fn_employee_attendance, which means a clock-in from any path - the attendance QR, the security portal's clock buttons,
a gate scan - lands in the register without anything extra to keep in step.

Who is an employee, and which id identifies them in gate_access.entity_id:
  ACC / SPV / STF  a team login with no table of its own            -> users.id
  SEC              a guard, whose login points at security_staff     -> users.linked_id (security_staff.id)

The gate pass for these four is status Active AND duty OnDuty (fn_evaluate_gate_pass). Status is the login's
users.active, and for a guard also security_staff.active, so a deactivated guard cannot be on duty either.
"""
from __future__ import annotations

import math
from datetime import date

from app.security.roles import CODE_FOR_ROLE, EMPLOYEE_ROLES
from database.db_manager import db


def resolve_employee(society_id: int, user_id: int) -> dict | None:
    """The employee behind a logged-in users.id of THIS society, or None if that login is not an employee.

    Returns {user_id, name, role, code, entity_id, active}. `active` is the status half of the gate pass: the login
    is enabled and, for a guard, the security_staff record is too. A guard whose login has no security_staff record
    behind it has no entity_id to clock in under, so is not resolved.
    """
    if not society_id or not user_id:
        return None
    row = db._execute(
        "SELECT u.id, u.name, u.role, u.linked_id, u.active AS login_active, ss.active AS staff_active "
        "  FROM users u "
        "  LEFT JOIN security_staff ss ON u.role = 'security' AND ss.id = u.linked_id "
        " WHERE u.id = %s AND u.society_id = %s AND u.role = ANY(%s)",
        (int(user_id), int(society_id), list(EMPLOYEE_ROLES)), fetch_one=True,
    )
    if not row:
        return None
    is_guard = row["role"] == "security"
    entity_id = row.get("linked_id") if is_guard else row["id"]
    if not entity_id:
        return None
    active = bool(row.get("login_active")) and (bool(row.get("staff_active")) if is_guard else True)
    return {
        "user_id": row["id"],
        "name": row.get("name"),
        "role": row["role"],
        "code": CODE_FOR_ROLE[row["role"]],
        "entity_id": entity_id,
        "active": active,
    }


def toggle_duty(society_id: int, code: str, entity_id: int, actor_user_id: int | None, method: str = "manual") -> str:
    """Clock the employee in if they are off duty, out if they are on duty. Returns 'clock_in' or 'clock_out'.

    `actor_user_id` is who recorded it: the employee themselves for a self clock-in, which is how the attendance QR
    works. Callers resolve the employee first (resolve_employee) and check they are active."""
    open_row = db._execute(
        """SELECT id FROM gate_access
           WHERE society_id=%s AND entity_id=%s AND role=%s AND time_out IS NULL
           ORDER BY time_in DESC LIMIT 1""",
        (society_id, entity_id, code), fetch_one=True,
    )
    if open_row:
        db._execute("UPDATE gate_access SET time_out=NOW(), updated_by=%s WHERE id=%s",
                    (actor_user_id, open_row["id"]))
        return "clock_out"
    db._execute(
        """INSERT INTO gate_access (society_id, role, entity_id, time_in, created_by, method)
           VALUES (%s, %s, %s, NOW(), %s, %s)""",
        (society_id, code, entity_id, actor_user_id, method),
    )
    return "clock_in"


def _open_shift(society_id: int, code: str, entity_id: int):
    return db._execute(
        "SELECT id, time_in FROM gate_access WHERE society_id=%s AND entity_id=%s AND role=%s AND time_out IS NULL "
        "ORDER BY time_in DESC LIMIT 1", (society_id, entity_id, code), fetch_one=True)


METHODS_NEEDING_PROOF = ("qr", "patrol", "nfc", "geofence")
MAX_GPS_ACCURACY_M = 100      # a fix worse than this proves nothing about being on site


def proof_required(society_id: int) -> bool:
    row = db._execute("SELECT attendance_proof_mode FROM societies WHERE id=%s", (int(society_id),), fetch_one=True)
    return bool(row) and row.get("attendance_proof_mode") == "required"


def distance_m(lat1, lon1, lat2, lon2) -> float:
    """Great-circle distance in metres (haversine)."""
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp, dl = p2 - p1, math.radians(float(lon2) - float(lon1))
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371000.0 * 2 * math.asin(math.sqrt(h))


def _valid_fix(lat, lon) -> bool:
    try:
        return -90 <= float(lat) <= 90 and -180 <= float(lon) <= 180
    except (TypeError, ValueError):
        return False


def verify_proof(society_id: int, method: str, lat=None, lon=None, accuracy=None,
                 patrol_payload: str | None = None) -> tuple[dict | None, str | None]:
    """Check ONE kind of proof for a clock-in. Returns ({method, lat, lon, patrol_location_id}, None) or (None, why).

      geofence  the GPS fix is inside the society's geofence (radius_m), and accurate enough to mean something.
      patrol    the scanned QR is an active patrol location of THIS society.
      nfc       same, and the location's tag is NFC-enabled.
    The timed attendance QR is proved in qr_service.validate_attendance_qr, not here."""
    sid = int(society_id)
    if method == "geofence":
        soc = db._execute("SELECT geofence_lat, geofence_lon, geofence_radius_m FROM societies WHERE id=%s", (sid,), fetch_one=True) or {}
        if soc.get("geofence_lat") is None or soc.get("geofence_lon") is None:
            return None, "Location check is not set up for this society"
        if not _valid_fix(lat, lon):
            return None, "Could not read your location"
        try:
            if accuracy is not None and float(accuracy) > MAX_GPS_ACCURACY_M:
                return None, "Location is too imprecise - move to open sky and try again"
        except (TypeError, ValueError):
            return None, "Could not read your location"
        d = distance_m(soc["geofence_lat"], soc["geofence_lon"], lat, lon)
        if d > int(soc["geofence_radius_m"]):
            return None, f"You are about {int(d)} m from the society (limit {int(soc['geofence_radius_m'])} m)"
        return {"method": "geofence", "lat": float(lat), "lon": float(lon), "patrol_location_id": None}, None
    if method in ("patrol", "nfc"):
        payload = (patrol_payload or "").strip()
        if not payload:
            return None, "Scan the patrol tag first"
        loc = db._execute("SELECT id, nfc_enabled FROM patrol_locations WHERE society_id=%s AND qr_payload=%s AND active=TRUE",
                          (sid, payload), fetch_one=True)
        if not loc:
            return None, "That tag is not a patrol point of this society"
        if method == "nfc" and not loc.get("nfc_enabled"):
            return None, "That patrol point is not NFC-enabled"
        return {"method": method, "lat": None, "lon": None, "patrol_location_id": loc["id"]}, None
    return None, "Unknown attendance method"


def clock_in(society_id: int, user_id: int, actor_user_id: int | None = None, method: str = "manual",
             lat=None, lon=None, accuracy=None, patrol_payload: str | None = None) -> tuple[bool, str]:
    """Start a shift for the employee behind `user_id` (a users.id). Returns (ok, message).

    Refuses a login that is not one of this society's employees, a deactivated employee (they cannot clock in, as
    with the attendance QR), and a second open shift. One statement, so two quick clicks cannot open two rows.
    When the society requires proof (societies.attendance_proof_mode = 'required') the plain button is refused and a
    geofence fix or a patrol / NFC scan is verified here; the timed QR goes through qr_service."""
    emp = resolve_employee(society_id, user_id)
    if not emp:
        return False, "Only the society's own employees keep attendance."
    if not emp["active"]:
        return False, "This account is inactive; contact the society admin."
    proof = {"method": "manual", "lat": None, "lon": None, "patrol_location_id": None}
    if method in METHODS_NEEDING_PROOF:
        proof, why = verify_proof(society_id, method, lat, lon, accuracy, patrol_payload)
        if not proof:
            return False, why
    elif proof_required(society_id):
        return False, "Clock in by scanning the attendance QR or a patrol tag, or by sharing your location at the society."
    row = db._execute(
        """INSERT INTO gate_access (society_id, role, entity_id, time_in, created_by, method, proof_lat, proof_lon, patrol_location_id)
           SELECT %s, %s, %s, NOW(), %s, %s, %s, %s, %s
            WHERE NOT EXISTS (SELECT 1 FROM gate_access
                               WHERE society_id=%s AND entity_id=%s AND role=%s AND time_out IS NULL)
        RETURNING id""",
        (society_id, emp["code"], emp["entity_id"], actor_user_id or user_id, proof["method"], proof["lat"], proof["lon"],
         proof["patrol_location_id"], society_id, emp["entity_id"], emp["code"]), fetch_one=True)
    return (True, "Clocked in") if row else (False, "Already clocked in. Clock out first.")


def clock_out(society_id: int, user_id: int, actor_user_id: int | None = None) -> tuple[bool, str]:
    """End the open shift of the employee behind `user_id`. Returns (ok, message). Allowed even when the account
    has been deactivated, so nobody is left on duty because their login was switched off mid-shift."""
    emp = resolve_employee(society_id, user_id)
    if not emp:
        return False, "Only the society's own employees keep attendance."
    row = db._execute(
        """UPDATE gate_access SET time_out = NOW(), updated_by = %s
            WHERE id = (SELECT id FROM gate_access
                         WHERE society_id=%s AND entity_id=%s AND role=%s AND time_out IS NULL
                         ORDER BY time_in DESC LIMIT 1)
        RETURNING id""",
        (actor_user_id or user_id, society_id, emp["entity_id"], emp["code"]), fetch_one=True)
    return (True, "Clocked out") if row else (False, "You are not clocked in.")


def my_attendance(society_id: int, user_id: int, limit: int = 8) -> dict | None:
    """What the employee's own Attendance page shows: current duty and the latest shifts (newest first).
    {'on_duty_since': datetime|None, 'shifts': [{time_in, time_out}], 'active': bool}; None if not an employee."""
    emp = resolve_employee(society_id, user_id)
    if not emp:
        return None
    open_row = _open_shift(society_id, emp["code"], emp["entity_id"])
    shifts = db._execute(
        "SELECT time_in, time_out FROM gate_access WHERE society_id=%s AND entity_id=%s AND role=%s "
        "ORDER BY time_in DESC LIMIT %s", (society_id, emp["entity_id"], emp["code"], int(limit)),
        fetch_all=True) or []
    return {"on_duty_since": open_row["time_in"] if open_row else None, "shifts": shifts, "active": emp["active"]}


def attendance_register(society_id: int, date_from: date | None = None, date_to: date | None = None) -> list[dict]:
    """Daily attendance for every employee of the society, one row per person per day, oldest day last.

    Defaults to the last 31 days. Society scoping is inside the SQL function, not left to the caller."""
    rows = db._execute(
        "SELECT * FROM fn_employee_attendance(%s, %s, %s)",
        (int(society_id), date_from, date_to), fetch_all=True,
    )
    return [dict(r) for r in (rows or [])]


# ── Agencies ────────────────────────────────────────────────────────────────────────────────────────────────────
# Security and staff may be supplied by a vendor agency (employee_agency). The agency reads attendance for ITS people
# only; society-employed people (no row) never appear in an agency's data.

def agency_of(society_id: int, code: str, entity_id: int) -> dict | None:
    return db._execute(
        "SELECT ea.vendor_id, COALESCE(v.business_name, v.name) AS agency FROM employee_agency ea "
        "JOIN vendors v ON v.id = ea.vendor_id WHERE ea.society_id=%s AND ea.role_code=%s AND ea.entity_id=%s",
        (int(society_id), code, int(entity_id)), fetch_one=True)


def set_agency(society_id: int, code: str, entity_id: int, vendor_id: int | None) -> tuple[bool, str]:
    """Admin action: put a guard / staff / supervisor under an agency, or (vendor_id None) back to direct employment."""
    if code not in ("SEC", "SPV", "STF"):
        return False, "Only security, supervisors and staff can be supplied by an agency"
    if vendor_id is None:
        db._execute("DELETE FROM employee_agency WHERE society_id=%s AND role_code=%s AND entity_id=%s",
                    (int(society_id), code, int(entity_id)))
        return True, "Now employed directly by the society"
    if not db._execute("SELECT 1 AS x FROM vendors WHERE id=%s AND society_id=%s", (int(vendor_id), int(society_id)), fetch_one=True):
        return False, "That agency is not a vendor of this society"
    table_ok = db._execute(
        "SELECT 1 AS x FROM security_staff WHERE id=%s AND society_id=%s" if code == "SEC"
        else "SELECT 1 AS x FROM users WHERE id=%s AND society_id=%s",
        (int(entity_id), int(society_id)), fetch_one=True)
    if not table_ok:
        return False, "That person is not in this society"
    db._execute(
        "INSERT INTO employee_agency (society_id, vendor_id, role_code, entity_id) VALUES (%s,%s,%s,%s) "
        "ON CONFLICT (society_id, role_code, entity_id) DO UPDATE SET vendor_id = EXCLUDED.vendor_id",
        (int(society_id), int(vendor_id), code, int(entity_id)))
    return True, "Agency updated"


def agency_attendance(society_id: int, vendor_id: int, date_from: date | None = None, date_to: date | None = None) -> list[dict]:
    """One row per shift for the people this agency supplied to this society (default: last 31 days)."""
    rows = db._execute(
        """SELECT ea.role_code, ea.entity_id,
                  COALESCE(ss.name, u.name, u.email) AS person,
                  g.time_in, g.time_out, g.method
             FROM employee_agency ea
             JOIN gate_access g ON g.society_id = ea.society_id AND g.role = ea.role_code AND g.entity_id = ea.entity_id
             LEFT JOIN security_staff ss ON ea.role_code = 'SEC' AND ss.id = ea.entity_id
             LEFT JOIN users u ON ea.role_code <> 'SEC' AND u.id = ea.entity_id
            WHERE ea.society_id = %s AND ea.vendor_id = %s
              AND g.time_in::date >= COALESCE(%s, CURRENT_DATE - 31)
              AND g.time_in::date <= COALESCE(%s, CURRENT_DATE)
            ORDER BY g.time_in DESC""",
        (int(society_id), int(vendor_id), date_from, date_to), fetch_all=True)
    return [dict(r) for r in (rows or [])]
