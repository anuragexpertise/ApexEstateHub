# app/routes/attendance_routes.py
"""
GET /agency/attendance.csv?from=YYYY-MM-DD&to=YYYY-MM-DD

A vendor agency downloads the attendance of the guards / staff it supplied to its society. Society and agency come
from the Flask-Login session (vendor login -> linked vendors.id), never from the URL, and only people recorded in
employee_attendance's employee_agency table for THAT agency are returned.
"""
from __future__ import annotations

import csv
import io
from datetime import date

from flask import Blueprint, Response, abort, request

from app.security.audit_context import (
    get_current_linked_id,
    get_current_society_id,
    get_current_user_id,
    get_current_user_role,
)
from app.services import employee_attendance as ea

attendance_bp = Blueprint("attendance_agency", __name__, url_prefix="/agency")
_ROLE = {"SEC": "Security", "SPV": "Supervisor", "STF": "Staff"}


def _day(name):
    raw = request.args.get(name)
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        abort(400)


def _cell(v) -> str:
    """Spreadsheet formula injection: a name starting with = + - @ would run as a formula when opened."""
    t = "" if v is None else str(v)
    return "'" + t if t[:1] in ("=", "+", "-", "@") else t


def _agency_scope():
    """(society_id, vendor_id) of the signed-in agency, from the server session. 401 with no session, 403 for any
    role but a vendor with a linked vendor record."""
    if get_current_user_id() is None:
        abort(401)
    sid, vid = get_current_society_id(), get_current_linked_id()
    if get_current_user_role() != "vendor" or not sid or not vid:
        abort(403)
    return sid, vid


@attendance_bp.route("/attendance.csv")
def attendance_csv():
    sid, vid = _agency_scope()
    rows = ea.agency_attendance(int(sid), int(vid), _day("from"), _day("to"))
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Person", "Role", "Clock in", "Clock out", "Minutes", "Proof"])
    for r in rows:
        mins = int((r["time_out"] - r["time_in"]).total_seconds() // 60) if r["time_out"] else ""
        w.writerow([_cell(r["person"]), _ROLE.get(r["role_code"], r["role_code"]), r["time_in"].isoformat(sep=" ", timespec="minutes"),
                    r["time_out"].isoformat(sep=" ", timespec="minutes") if r["time_out"] else "", mins, r["method"] or "manual"])
    resp = Response(out.getvalue(), mimetype="text/csv")
    resp.headers["Content-Disposition"] = "attachment; filename=agency-attendance.csv"
    resp.headers["Cache-Control"] = "private, no-store"
    return resp
