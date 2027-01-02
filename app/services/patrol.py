"""Patrol SQL shared by the KPI cards, the drill-down lists and profiles, and the patrol job, so they cannot disagree.

A PENDING task whose window has closed IS missed, even before the hourly job has written that down: tasks last 15
minutes, so every reader uses TASK_STATUS and not the stored column. All times compare against the database's NOW(),
in the session timezone (Asia/Kolkata), which also writes assigned_at, expires_at and scanned_at.
"""
from __future__ import annotations

from database.db_manager import db

TASK_MINUTES = 15
TASK_STATUSES = ("COMPLETED", "MISSED", "PENDING")

TASK_STATUS = "(CASE WHEN pt.status = 'PENDING' AND pt.expires_at < NOW() THEN 'MISSED' ELSE pt.status END)"

_TASK_FROM = """
    FROM patrol_tasks pt
    LEFT JOIN patrol_locations pl ON pl.id = pt.location_id
    LEFT JOIN users u ON u.id = pt.security_user_id
"""
# A scalar subquery, not a join: two scans inside one window must not list the task twice.
_TASK_SELECT = f"""
    SELECT pt.id, pt.assigned_at, pt.expires_at, {TASK_STATUS} AS status,
           pl.location_name, u.name AS guard_name, u.id AS guard_code,
           (SELECT MIN(ps.scanned_at) FROM patrol_scans ps
             WHERE pt.status = 'COMPLETED' AND ps.society_id = pt.society_id
               AND ps.security_user_id = pt.security_user_id AND ps.location_id = pt.location_id
               AND ps.scanned_at BETWEEN pt.assigned_at AND pt.expires_at) AS completed_at
""" + _TASK_FROM

_SCAN_FROM = """
    FROM patrol_scans ps
    JOIN patrol_locations pl ON pl.id = ps.location_id
    JOIN users u ON u.id = ps.security_user_id
"""
_SCAN_SELECT = """
    SELECT ps.id, ps.scanned_at, pl.location_name, u.name AS guard_name, u.id AS guard_code, ps.notes
""" + _SCAN_FROM


def task_count_sql(status: str, own: bool = False) -> str:
    """Today's tasks in one status. Params: society_id, plus the guard's users.id when own=True."""
    if status not in TASK_STATUSES:
        raise ValueError(f"unknown patrol task status {status!r}")
    guard = " AND pt.security_user_id = %s" if own else ""
    return (f"SELECT COUNT(*) AS v FROM patrol_tasks pt WHERE pt.society_id = %s{guard} "
            f"AND pt.assigned_at >= CURRENT_DATE AND {TASK_STATUS} = '{status}'")


def _where(alias: str, time_col: str, sid, filters: dict, search) -> tuple[str, list]:
    where, params = f" WHERE {alias}.society_id = %s", [sid]
    guard = filters.get("security_user_id") or filters.get("user_id")
    if guard:
        where += f" AND {alias}.security_user_id = %s"
        params.append(guard)
    if filters.get("today"):                       # set by the KPI drill-down: the card counts today only
        where += f" AND {alias}.{time_col} >= CURRENT_DATE"
    if filters.get("date_from"):
        where += f" AND {alias}.{time_col} >= %s"
        params.append(filters["date_from"])
    if filters.get("date_to"):                     # whole of the last day
        where += f" AND {alias}.{time_col} < %s::date + 1"
        params.append(filters["date_to"])
    if search:
        where += " AND pl.location_name ILIKE %s"
        params.append(f"%{search}%")
    return where, params


def list_queries(entity: str, sid, filters: dict, search, limit: int, offset: int):
    """((sql, params), (count_sql, count_params)) for "patrol_scans" or "patrol_tasks"."""
    if entity == "patrol_scans":
        select, source, order = _SCAN_SELECT, _SCAN_FROM, "ps.scanned_at DESC, ps.id DESC"
        where, params = _where("ps", "scanned_at", sid, filters, search)
    else:
        select, source, order = _TASK_SELECT, _TASK_FROM, "pt.assigned_at DESC, pt.id DESC"
        where, params = _where("pt", "assigned_at", sid, filters, search)
        if filters.get("status"):
            where += f" AND {TASK_STATUS} = %s"
            params.append(filters["status"])
    sql = f"{select}{where} ORDER BY {order} LIMIT %s OFFSET %s"
    return (sql, (*params, limit, offset)), (f"SELECT COUNT(*) AS n{source}{where}", tuple(params))


def get_record(entity_singular: str, pk, sid, own_user_id=None) -> dict | None:
    """One patrol scan or task for its profile card; own_user_id limits a guard to their own."""
    select, alias = (_SCAN_SELECT, "ps") if entity_singular == "patrol_scan" else (_TASK_SELECT, "pt")
    sql, params = f"{select} WHERE {alias}.id = %s AND {alias}.society_id = %s", [pk, sid]
    if own_user_id:
        sql += f" AND {alias}.security_user_id = %s"
        params.append(own_user_id)
    row = db._execute(sql, tuple(params), fetch_one=True)
    return dict(row) if row else None
