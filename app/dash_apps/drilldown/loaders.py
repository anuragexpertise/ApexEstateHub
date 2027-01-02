# app/dash_apps/drilldown/loaders.py
"""
THIN LOADERS — Database queries only, no business logic.
All heavy calculations are done in PostgreSQL functions.

Entity map for load_list():
  apartments      → fn_apartments_list
  vendors         → fn_vendors_list
  security        → fn_security_list
  events          → fn_events_list
  concerns        → concerns table
  gate_logs       → fn_gate_logs_named
  receipts        → fn_receipts_list
  expenses        → fn_expenses_list
  cashbook        → fn_cashbook_paired_v3 (Cash/Chq split, FY-scoped)
  receivables     → fn_receivables_named   (read-only, all portals)
  payables        → fn_payables_named      (read-only, all portals)
  assets          → fn_asset_list          (admin CRUD + view)
  accounts        → fn_accounts_list
  societies       → fn_societies_list
  apt_charges     → fn_apt_charges_list
  ven_charges     → fn_ven_charges_list
"""

from __future__ import annotations

from datetime import date

import psycopg2

from app.dash_apps.drilldown import curated as _cur
from app.services.icai_statements import export_gate
from app.utils import today_ist
from database.db_manager import db
from database.money import D

PAGE_SIZE = 15

DB_ERROR_KEYWORDS = [
    "no database connection",
    "error in processing",
    "error in querying",
    "operationalerror",
    "connection",
    "network",
    "server closed",
    "could not connect",
    "timeout",
    "timed out",
    "connection refused",
    "connection reset",
    "network is unreachable",
]


def _is_db_error(e: Exception) -> bool:
    """True when the exception looks like a database / network connectivity
    failure rather than a SQL logic error (e.g. column-not-found).

    Checks both error-message keywords and psycopg2 connection-level
    exception types, because str(psycopg2.OperationalError(...)) yields
    only the human message (e.g. "server closed the connection") which
    does not contain the word "operationalerror".
    """
    s = str(e).lower()
    return (
        any(kw in s for kw in DB_ERROR_KEYWORDS)
        or isinstance(e, (psycopg2.OperationalError, psycopg2.InterfaceError))
    )


def _sid(f): return f.get("society_id")
def _apt_id(f): return f.get("apartment_id")
def _ven_id(f): return f.get("vendor_id")
def _eid(f): return f.get("entity_id")
def _sec_id(f): return f.get("security_id")


# ════════════════════════════════════════════════════════════════════════════
# CONCERN ASSIGNMENTS — helpers for the assign-to modal
# ════════════════════════════════════════════════════════════════════════════

def get_concern_assignments(concern_id: int) -> list[dict]:
    """Return structured assignment rows for a concern."""
    try:
        return db._execute(
            "SELECT * FROM fn_concern_assignments(%s)", (concern_id,), fetch_all=True
        ) or []
    except Exception:  # noqa: BLE001
        return []


def list_assignable_admins(society_id: int, search: str | None = None, concern_id: int | None = None) -> list[dict]:
    """List admin users assignable to concerns. If `concern_id` is given,
    each row also carries `assign_status`/`assign_bid_amount` for THIS
    concern (NULL if the admin has no concerns_assigns row yet) — lets the
    Assign modal show each candidate's current lifecycle stage instead of
    a plain checked/unchecked checkbox (§2.2)."""
    sql = "SELECT u.id, u.name, u.email"
    if concern_id:
        sql += ", ca.status AS assign_status, ca.bid_amount AS assign_bid_amount"
    sql += " FROM users u"
    if concern_id:
        sql += " LEFT JOIN concerns_assigns ca ON ca.entity_id = u.id AND ca.role='ADM' AND ca.concern_id=%s"
    sql += " WHERE u.society_id=%s AND u.role='admin'"
    params: list = ([concern_id] if concern_id else []) + [society_id]
    if search:
        sql += " AND (u.name ILIKE %s OR u.email ILIKE %s)"
        params += [f"%{search}%", f"%{search}%"]
    sql += " ORDER BY u.name"
    return db._execute(sql, tuple(params), fetch_all=True) or []


def list_assignable_vendors(society_id: int, search: str | None = None, concern_id: int | None = None) -> list[dict]:
    """List vendors assignable to concerns. See list_assignable_admins()
    docstring re: the optional `concern_id` status enrichment.

    2026-08: when `concern_id` is given, this now also FILTERS (not just
    enriches) to vendors still "in play" for this concern's invite round —
    status IN ('invited', 'bid_submitted'). Declined vendors, and vendors
    never invited to this concern at all, are excluded from the Assign
    candidate pool. This is a deliberate behavior change: the Assign modal
    now expects an Invite round to have happened first for vendors (Admin
    and Security candidates are unaffected — always listed in full,
    concern_id or not). See Concerns_Workflow_Review.md §2.10."""
    sql = "SELECT v.id, v.business_name, v.name, v.mobile"
    if concern_id:
        sql += ", ca.status AS assign_status, ca.bid_amount AS assign_bid_amount"
    sql += " FROM vendors v"
    if concern_id:
        sql += " JOIN concerns_assigns ca ON ca.entity_id = v.id AND ca.role='VND' AND ca.concern_id=%s AND ca.status IN ('invited', 'bid_submitted')"
    sql += " WHERE v.society_id=%s AND v.active=TRUE"
    params: list = ([concern_id] if concern_id else []) + [society_id]
    
    if concern_id:
        sql += " AND v.service_type ILIKE (SELECT concern_type FROM concerns WHERE id=%s)"
        params.append(concern_id)

    if search:
        sql += " AND (v.business_name ILIKE %s OR v.name ILIKE %s)"
        params += [f"%{search}%", f"%{search}%"]
    sql += " ORDER BY v.business_name"
    return db._execute(sql, tuple(params), fetch_all=True) or []


def list_assignable_security(society_id: int, search: str | None = None, concern_id: int | None = None) -> list[dict]:
    """List security staff assignable to concerns. See list_assignable_admins()
    docstring re: the optional `concern_id` status enrichment."""
    sql = "SELECT s.id, s.name, s.mobile, s.shift"
    if concern_id:
        sql += ", ca.status AS assign_status, ca.bid_amount AS assign_bid_amount"
    sql += " FROM security_staff s"
    if concern_id:
        sql += " LEFT JOIN concerns_assigns ca ON ca.entity_id = s.id AND ca.role='SEC' AND ca.concern_id=%s"
    sql += " WHERE s.society_id=%s AND s.active=TRUE"
    params: list = ([concern_id] if concern_id else []) + [society_id]
    if search:
        sql += " AND s.name ILIKE %s"
        params.append(f"%{search}%")
    sql += " ORDER BY s.name"
    return db._execute(sql, tuple(params), fetch_all=True) or []


_TEAM_ASSIGNEE_FILTERS = (("spv_assignee_id", "SPV"), ("stf_assignee_id", "STF"))

# Needs Triage: open concerns nobody has taken on yet. A concern a vendor has merely been invited to (or bid on) is
# still waiting for a decision, so it stays in the queue; one with an assigned / accepted / resolved row is not.
TRIAGE_WHERE = (" AND c.status='open' AND NOT EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id "
                "AND ca.status IN ('assigned','accepted','resolved'))")
TRIAGE_ORDER = "c.created_at ASC"   # oldest first: the longest-waiting concern is at the top (Created column)


# ── Staff / Supervisor concern scope (server-side; set from the session, never the browser) ──────────────────
# Staff see only concerns they are assigned to (any status, so their finished work stays visible).
# A supervisor sees what they hold a row on, what they assigned to others (they resolve on the team's behalf),
# and the Needs Triage queue (open, nobody taken it on) which they must see to assign it.
# Applied even when a card sets society_wide, which is meant for the all-concerns KPI total only.
def team_scope_sql(role, user_id, alias="c"):
    """(extra WHERE, params) limiting concerns for a staff/supervisor login; ('', []) for every other role."""
    if role not in ("staff", "supervisor"):
        return "", []
    if not user_id:
        return " AND FALSE", []          # a team login with no identity sees nothing, never everything
    code = "STF" if role == "staff" else "SPV"
    clause = (f" AND (EXISTS (SELECT 1 FROM concerns_assigns tsa WHERE tsa.concern_id={alias}.id "
              f"AND tsa.role='{code}' AND tsa.entity_id=%s)")
    params = [user_id]
    if role == "supervisor":
        clause += (f" OR EXISTS (SELECT 1 FROM concerns_assigns tsb WHERE tsb.concern_id={alias}.id AND tsb.assigned_by=%s)"
                   f" OR ({alias}.status='open' AND NOT EXISTS (SELECT 1 FROM concerns_assigns tsc "
                   f"WHERE tsc.concern_id={alias}.id AND tsc.status IN ('assigned','accepted','resolved')))")
        params.append(user_id)
    return clause + ")", params


def _session_team_scope():
    from app.security.audit_context import get_current_user_id, get_current_user_role
    return team_scope_sql(get_current_user_role(), get_current_user_id())


def _team_assignee_sql(filters: dict, assigned_status):
    """Extra WHERE + params narrowing concerns to the ones assigned to this supervisor / staff login."""
    extra, params = "", []
    for key, code in _TEAM_ASSIGNEE_FILTERS:
        uid = filters.get(key)
        if not uid:
            continue
        extra += f" AND EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id AND ca.role='{code}' AND ca.entity_id=%s"
        params.append(uid)
        if assigned_status:
            extra += " AND ca.status=%s"
            params.append(assigned_status)
        extra += ")"
    return extra, params


def _list_assignable_team_logins(role: str, society_id: int, search: str | None, concern_id: int | None) -> list[dict]:
    """Team logins (users.role = supervisor / staff) assignable to concerns. concerns_assigns.entity_id is users.id
    for these, as it is for admins. Disabled logins (users.active = FALSE) are never offered."""
    assign_role = {"supervisor": "SPV", "staff": "STF"}[role]
    sql = "SELECT u.id, u.name, u.email"
    if concern_id:
        sql += ", ca.status AS assign_status, ca.bid_amount AS assign_bid_amount"
    sql += " FROM users u"
    if concern_id:
        sql += " LEFT JOIN concerns_assigns ca ON ca.entity_id = u.id AND ca.role=%s AND ca.concern_id=%s"
    sql += " WHERE u.society_id=%s AND u.role=%s AND COALESCE(u.active, TRUE)=TRUE"
    params: list = ([assign_role, concern_id] if concern_id else []) + [society_id, role]
    if search:
        sql += " AND (u.name ILIKE %s OR u.email ILIKE %s)"
        params += [f"%{search}%", f"%{search}%"]
    sql += " ORDER BY u.name"
    return db._execute(sql, tuple(params), fetch_all=True) or []


def list_assignable_supervisors(society_id: int, search: str | None = None, concern_id: int | None = None) -> list[dict]:
    """Supervisor logins assignable to concerns. See list_assignable_admins() re: the optional `concern_id` enrichment."""
    return _list_assignable_team_logins("supervisor", society_id, search, concern_id)


def list_assignable_staff(society_id: int, search: str | None = None, concern_id: int | None = None) -> list[dict]:
    """Staff logins assignable to concerns. See list_assignable_admins() re: the optional `concern_id` enrichment."""
    return _list_assignable_team_logins("staff", society_id, search, concern_id)


def humanize_assignment(row: dict) -> str:
    """Return human-readable label for an assignment row."""
    role = row.get("role", "")
    name = row.get("entity_name", "")
    if role == "ADM":
        return f"Admin: {name}"
    if role == "VND":
        return f"Vendor: {name}"
    if role == "SEC":
        return f"Security: {name}"
    if role == "SPV":
        return f"Supervisor: {name}"
    if role == "STF":
        return f"Staff: {name}"
    return name or f"{row.get('role')}-{row.get('entity_id')}"


# ════════════════════════════════════════════════════════════════════════════
# CONCERNS WORKFLOW — unified per-assignee lifecycle (2026-07)
#
#   invited -> bid_submitted -> assigned -> resolved -> closed
#
# All six stages (CREATE/INVITE/BID/ASSIGN/RESOLVE/CLOSE) now live on the
# single concerns_assigns table — concerns_invite has been retired.
# concerns.status is a trigger-synced aggregate of concerns_assigns.status
# (see fn_sync_concern_status in estatehub.sql) — these helpers only ever
# write concerns_assigns.status, never concerns.status directly.
#
# Every helper here is a STAGE TRANSITION, not an unconditional write: it
# declares which predecessor stage(s) it may move a row from, so a stale
# button (or a replayed callback) can never drag a row backwards.
# ════════════════════════════════════════════════════════════════════════════

# Re-inviting means "put this candidate back in the bidding pool", so any row
# that has already been formally picked (or finished) must be left alone —
# otherwise a re-invite silently demotes a working 'assigned'/'accepted'
# assignee back to 'invited' and wipes the bid they submitted.
RE_INVITE_BLOCKED_STAGES = ("assigned", "accepted", "resolved", "closed")

# Re-assigning is a legitimate mid-flight correction ('assigned' -> 'assigned'
# to a different person), but an admin who has already ACCEPTED the job has
# committed to it, and resolved/closed rows are final history.
REASSIGN_BLOCKED_STAGES = ("accepted", "resolved", "closed")

# A concern can only be closed once nothing is still being worked on. Rows
# still at 'invited'/'bid_submitted'/'declined' are not in flight — they are
# candidates nobody picked — so they don't block closure.
CLOSE_BLOCKING_STAGES = ("assigned", "accepted")


def _lock_assignment(concern_id: int, society_id: int, role: str, entity_id: int) -> dict | None:
    """SELECT ... FOR UPDATE the caller's own concerns_assigns row (if any).

    Every stage transition in this module runs through here first so the
    guard reads the row's CURRENT status under a row lock, rather than
    relying on a conditional UPDATE (INSERT ... ON CONFLICT ... DO UPDATE ...
    WHERE status NOT IN (...)) whose outcome the caller can only see as a
    bare "no row returned" with no idea which stage blocked it.
    """
    row = db._execute(
        "SELECT id, status, bid_amount FROM concerns_assigns "
        "WHERE concern_id=%s AND society_id=%s AND role=%s AND entity_id=%s FOR UPDATE",
        (concern_id, society_id, role, entity_id), fetch_one=True,
    )
    return dict(row) if row else None


def get_concern_assignment_status(concern_id: int, society_id: int, role: str, entity_id: int) -> str | None:
    """The caller's own lifecycle stage on this concern, or None if they have
    no assignment row at all. Backs the per-portal button gating in
    renderers.py so "can I resolve this?" is answered from security's own row
    rather than from some other admin's row on the same concern."""
    row = _lock_assignment(concern_id, society_id, role, entity_id)
    return (row or {}).get("status")


def concern_is_closable(concern_id: int, society_id: int) -> bool:
    """True when close_concern() would actually succeed — i.e. the concern has
    at least one assignment row and nobody is still mid-job. Used by
    renderers.py to show the Close button only where it will do something
    (it used to render at every stage, including on an untouched concern)."""
    rows = db._execute(
        "SELECT status FROM concerns_assigns WHERE concern_id=%s AND society_id=%s",
        (concern_id, society_id), fetch_all=True,
    ) or []
    if not rows:
        return False
    return not any((r or {}).get("status") in CLOSE_BLOCKING_STAGES for r in rows)


def list_invitable_vendors(society_id: int, search: str | None = None, concern_id: int | None = None) -> list[dict]:
    """List vendors that can be invited to bid on concerns. If `concern_id`
    is given, each row also carries `assign_status`/`assign_bid_amount` for
    THIS concern, so the Invite modal can show e.g. "already Assigned" next
    to a name instead of a plain checkbox (§2.2)."""
    sql = "SELECT v.id, v.business_name, v.name, v.mobile"
    if concern_id:
        sql += ", ca.status AS assign_status, ca.bid_amount AS assign_bid_amount"
    sql += " FROM vendors v"
    if concern_id:
        sql += " LEFT JOIN concerns_assigns ca ON ca.entity_id = v.id AND ca.role='VND' AND ca.concern_id=%s"
    sql += " WHERE v.society_id=%s AND v.active=TRUE"
    params: list = ([concern_id] if concern_id else []) + [society_id]
    
    if concern_id:
        sql += " AND v.service_type ILIKE (SELECT concern_type FROM concerns WHERE id=%s)"
        params.append(concern_id)

    if search:
        sql += " AND (v.business_name ILIKE %s OR v.name ILIKE %s)"
        params += [f"%{search}%", f"%{search}%"]
    sql += " ORDER BY v.business_name"
    return db._execute(sql, tuple(params), fetch_all=True) or []


def list_invitable_security(society_id: int, search: str | None = None, concern_id: int | None = None) -> list[dict]:
    """List security staff that can be invited to bid on concerns. See
    list_invitable_vendors() docstring re: the optional `concern_id` status
    enrichment."""
    sql = "SELECT s.id, s.name, s.mobile, s.shift"
    if concern_id:
        sql += ", ca.status AS assign_status, ca.bid_amount AS assign_bid_amount"
    sql += " FROM security_staff s"
    if concern_id:
        sql += " LEFT JOIN concerns_assigns ca ON ca.entity_id = s.id AND ca.role='SEC' AND ca.concern_id=%s"
    sql += " WHERE s.society_id=%s AND s.active=TRUE"
    params: list = ([concern_id] if concern_id else []) + [society_id]
    if search:
        sql += " AND s.name ILIKE %s"
        params.append(f"%{search}%")
    sql += " ORDER BY s.name"
    return db._execute(sql, tuple(params), fetch_all=True) or []


def invite_concern_assignee(concern_id: int, society_id: int, role: str, entity_id: int, invited_by: int) -> tuple[bool, str]:
    """INVITE stage: invite a VENDOR to submit a bid.

    role must be 'VND'. Security staff are NOT invited: per the Concerns
    workflow spec they never bid (bid_submitted is vendor-only — see
    BID_ROLE_CODE in concern_bid_callbacks.py), so an 'invited' SEC row would
    sit with no legal way forward except a direct Assign. They are placed on a
    concern straight at 'assigned' instead (see assign_concern, and the SEC
    branch of invite_to_callbacks.py's submit), skipping the bidding round
    entirely.

    Safe to call again on an existing row ONLY while that row is still a
    candidate (i.e. 'invited', 'bid_submitted' or 'declined'). A row that has
    reached 'assigned'/'accepted'/'resolved'/'closed' is left untouched —
    re-inviting used to reset it to 'invited' and NULL its bid_amount, which
    silently demoted a working assignee.
    """
    if role != "VND":
        if role == "SEC":
            return False, "Security staff are assigned directly, not invited — use Assign"
        return False, "Only vendors can be invited"
    existing = _lock_assignment(concern_id, society_id, role, entity_id)
    if existing and existing.get("status") in RE_INVITE_BLOCKED_STAGES:
        return False, f"Already {existing.get('status')} for this concern — cannot re-invite"
    if existing:
        db._execute(
            "UPDATE concerns_assigns SET status='invited', bid_amount=NULL, invited_by=%s, updated_at=NOW() "
            "WHERE concern_id=%s AND society_id=%s AND role=%s AND entity_id=%s",
            (invited_by, concern_id, society_id, role, entity_id), fetch_one=True,
        )
    else:
        db._execute(
            "INSERT INTO concerns_assigns (concern_id, society_id, role, entity_id, invited_by, status, bid_amount) "
            "VALUES (%s, %s, %s, %s, %s, 'invited', NULL)",
            (concern_id, society_id, role, entity_id, invited_by), fetch_one=True,
        )
    return True, "Invitation sent"


# Sanity ceiling for a single concern's bid — catches fat-finger entry
# (e.g. an extra zero or two). Not a hard business rule, just a guardrail;
# raise it here if a society genuinely needs bigger single-concern jobs.
MAX_BID_AMOUNT = 1_000_000  # ₹10,00,000


def submit_concern_bid(concern_id: int, society_id: int, role: str, entity_id: int, bid_amount) -> tuple[bool, str]:
    """BID stage: the invited vendor submits (or revises) their bid_amount.
    Valid from status='invited' OR 'bid_submitted' — a vendor who realises
    their first figure was wrong can correct it before the admin assigns
    anyone. Anything further along ('assigned' onwards) is rejected: the bid
    has already been actioned."""
    if role != "VND":
        if role == "SEC":
            return False, "Security staff do not bid on concerns"
        return False, "Only vendors can bid on a concern"
    try:
        bid = D(bid_amount)
        if bid <= 0:
            return False, "Bid amount must be positive"
        if bid > MAX_BID_AMOUNT:
            return False, f"Bid amount looks too high (max ₹{MAX_BID_AMOUNT:,.0f}) — please double-check"
    except (TypeError, ValueError):
        return False, "Enter a valid bid amount"
    # Check the stage under the row lock rather than as a conditional UPDATE
    # predicate, so a rejected bid can say WHY ("you've already been
    # assigned") instead of the generic "no pending invitation found".
    existing = _lock_assignment(concern_id, society_id, role, entity_id)
    if not existing or existing.get("status") not in ("invited", "bid_submitted"):
        return False, "No pending invitation found for you on this concern"
    # 'submitted'/'bid_submitted' is a vendor self-service leg (no grant), but
    # it still gets an append-only audit row so the concern lifecycle has a
    # complete trail. authorize(permission=None) is a passthrough.
    from app.services.workflow_service import authorize, log_concern_transition
    allowed, reason = authorize(None, None, society_id)
    if not allowed:
        return False, f"Permission denied: {reason}"
    from_state = existing.get("status")
    row = db._execute(
        "UPDATE concerns_assigns SET bid_amount=%s, status='bid_submitted', updated_at=NOW() "
        "WHERE concern_id=%s AND society_id=%s AND role=%s AND entity_id=%s "
        "RETURNING id",
        (bid, concern_id, society_id, role, entity_id), fetch_one=True,
    )
    if row:
        log_concern_transition(None, row.get("id"), concern_id,
                               from_state, "bid_submitted", role, entity_id,
                               None, society_id, comment="bid_submitted")
    return True, "Bid submitted"


def decline_concern_assignment(concern_id: int, society_id: int, role: str, entity_id: int) -> tuple[bool, str]:
    """DECLINE stage: opts the caller out of a concern.

    VND: the invited vendor opts out before bidding. Only valid from
    status='invited' — once a bid is submitted there's nothing to "decline"
    (the admin either picks it via assign_concern() or doesn't). Declined
    rows ARE re-invitable: invite_concern_assignee() resets any candidate row
    (invited/bid_submitted/declined) back to 'invited', and 'declined' was
    never in RE_INVITE_BLOCKED_STAGES, so no change was needed there.
    Declined vendors also drop out of the Assign modal's candidate pool —
    see list_assignable_vendors().

    SEC: rejected outright. Security never bid, so there is no invitation to
    decline; the "Decline" button is vendor-only in profile_actions.py and
    the handler in drilldown_callbacks.py only ever resolves role='VND'.
    Leaving this open here would have let security decline a job they had
    already been assigned.

    ADM: an assigned admin declines the assignment outright. Only valid
    from status='assigned' (admins skip invite/bid — see assign_concern()),
    per the Admin portal's 'Decline' action in the Concerns workflow spec."""
    if role not in ("ADM", "VND"):
        return False, "Only vendors or admins can decline a concern"
    if role == "SEC":
        return False, "Security staff cannot decline a concern"
    from app.services.workflow_service import (
        Permission,
        authorize,
        log_concern_transition,
    )
    from_status = "assigned" if role == "ADM" else "invited"
    # ADM decline is an admin action on the security-critical surface; the
    # granting/delegation check runs through can_do. VND 'Decline' is
    # self-service (the invited vendor opts out) — permission=None passes the
    # gate through, and the audit row records the transition with
    # permission_used=NULL. For VND the acting user is not passed by the
    # caller (entity_id is the vendor entity, not a user id), so actor_id=None.
    permission = Permission.CONCERN_RESOLVE if role == "ADM" else None
    actor_id = entity_id if role == "ADM" else None
    allowed, reason = authorize(actor_id, permission, society_id)
    if not allowed:
        return False, f"Permission denied: {reason}"
    row = db._execute(
        "UPDATE concerns_assigns SET status='declined', updated_at=NOW() "
        "WHERE concern_id=%s AND society_id=%s AND role=%s AND entity_id=%s AND status=%s "
        "RETURNING id",
        (concern_id, society_id, role, entity_id, from_status), fetch_one=True,
    )
    if not row:
        msg = "No active assignment found for you on this concern" if role == "ADM" \
            else "No pending invitation found for you on this concern"
        return False, msg
    log_concern_transition(actor_id, row["id"], concern_id,
                           from_status, "declined", role, entity_id,
                           permission, society_id, comment="decline")
    return True, "Declined"


def accept_concern_assignment(concern_id: int, society_id: int, entity_id: int) -> tuple[bool, str]:
    """ACCEPT stage — ADM only: the assigned admin formally accepts the
    concern before doing the work and later marking it resolved. Only
    valid from status='assigned'. Per the Concerns workflow spec's Admin
    portal 'Accept' action (admin's concerns_assigns.status='accepted').
    Also gates the Security portal's 'Resolved' button (see
    resolve_concern_assignment / the caller in drilldown_callbacks.py),
    which is enabled only once an admin's row on the same concern reaches
    this state."""
    from app.services.workflow_service import (
        Permission,
        authorize,
        log_concern_transition,
    )
    allowed, reason = authorize(int(entity_id), Permission.CONCERN_RESOLVE,
                                society_id)
    if not allowed:
        return False, f"Permission denied: {reason}"
    row = db._execute(
        "UPDATE concerns_assigns SET status='accepted', updated_at=NOW() "
        "WHERE concern_id=%s AND society_id=%s AND role='ADM' AND entity_id=%s AND status='assigned' "
        "RETURNING id",
        (concern_id, society_id, entity_id), fetch_one=True,
    )
    if not row:
        return False, "No active (assigned) assignment found for you on this concern"
    log_concern_transition(int(entity_id), row["id"], concern_id,
                           "assigned", "accepted", "ADM", entity_id,
                           Permission.CONCERN_RESOLVE, society_id, comment="accept")
    return True, "Accepted"


def assign_concern(concern_id: int, society_id: int, role: str, entity_id: int, assigned_by: int) -> tuple[bool, str]:
    """ASSIGN stage: formally assign an entity to the concern. Works both as
    'accept the bid' (promotes an existing invited/bid_submitted row to
    'assigned') and as a direct shortcut that skips invite/bid entirely
    (e.g. security staff, or price already agreed offline).

    Refuses to overwrite a row that has already been ACCEPTED by an admin or
    reached resolved/closed (REASSIGN_BLOCKED_STAGES) — the old guard only
    excluded resolved/closed, so re-assigning dropped an accepted admin back
    to 'assigned' and silently discarded their acceptance. Re-pointing a
    still-'assigned' row at somebody else stays allowed: that is a genuine
    mid-flight correction.

    Also drops any OTHER still-open (invited/bid_submitted) rows of the SAME
    role for this concern — formally choosing one vendor's bid implicitly
    declines the others who bid but weren't picked. Belt-and-suspenders
    alongside the fn_sync_concern_status aggregation fix (2026-08): that fix
    already stops leftover invited/bid_submitted rows from blocking a
    concern's 'resolved' status, but cleaning them up here also keeps the
    Invite/Assign modals from showing stale "still invited" candidates for a
    slot that's already filled. Different-role rows (e.g. a separately
    assigned SEC row) are untouched.
    """
    from app.services.workflow_service import (
        Permission,
        authorize,
        log_concern_transition,
    )
    allowed, reason = authorize(assigned_by, Permission.CONCERN_ASSIGN, society_id)
    if not allowed:
        return False, f"Permission denied: {reason}"
    existing = _lock_assignment(concern_id, society_id, role, entity_id)
    if existing and existing.get("status") in REASSIGN_BLOCKED_STAGES:
        return False, f"Already {existing.get('status')} for this concern — cannot reassign"
    from_state = existing.get("status") if existing else None
    if existing:
        db._execute(
            "UPDATE concerns_assigns SET status='assigned', assigned_by=%s, updated_at=NOW() "
            "WHERE concern_id=%s AND society_id=%s AND role=%s AND entity_id=%s",
            (assigned_by, concern_id, society_id, role, entity_id), fetch_one=True,
        )
    else:
        db._execute(
            "INSERT INTO concerns_assigns (concern_id, society_id, role, entity_id, assigned_by, status, bid_amount) "
            "VALUES (%s, %s, %s, %s, %s, 'assigned', NULL)",
            (concern_id, society_id, role, entity_id, assigned_by), fetch_one=True,
        )
        # refresh `existing` so the audit row has the new assignment id + status
        existing = db._execute(
            "SELECT id, status FROM concerns_assigns "
            "WHERE concern_id=%s AND society_id=%s AND role=%s AND entity_id=%s",
            (concern_id, society_id, role, entity_id), fetch_one=True,
        )
    log_concern_transition(assigned_by, (existing or {}).get("id"), concern_id,
                           from_state, "assigned", role, entity_id,
                           Permission.CONCERN_ASSIGN, society_id, comment="assign")

    db._execute(
        "DELETE FROM concerns_assigns "
        "WHERE concern_id=%s AND society_id=%s AND role=%s AND entity_id != %s "
        "AND status IN ('invited', 'bid_submitted')",
        (concern_id, society_id, role, entity_id),
    )
    return True, "Assigned"


def resolve_concern_assignment(concern_id: int, society_id: int, role: str, entity_id: int,
                                resolved_by: int | None = None) -> tuple[bool, str]:
    """RESOLVE stage: mark the caller's OWN concerns_assigns row as resolved
    (e.g. vendor/security marking their work done). Only valid from
    status='assigned' for VND/SEC. ADM rows go through the extra 'accepted'
    step first (see accept_concern_assignment) so an admin's row must be
    status='accepted' before it can be resolved, per the Concerns workflow
    spec's Admin portal 'Resolved' action. The concerns.status aggregate
    ('resolved' once every *touched* assignee row is resolved/closed — see
    fn_sync_concern_status) is updated automatically by the sync trigger.
    `resolved_by` is optional for backward compatibility with any existing
    callers."""
    from_status = "accepted" if role == "ADM" else "assigned"
    from app.services.workflow_service import (
        Permission,
        authorize,
        log_concern_transition,
    )
    # ADM leg is an admin/owner action on the security-critical surface: enforce
    # the delegation-aware grant. VND/SEC legs are self-service (the caller's
    # OWN assigned row) — they carry no grant requirement, so authorize() with
    # permission=None is a no-op passthrough, but the audit row still records
    # the transition with permission_used=NULL.
    permission = Permission.CONCERN_RESOLVE if role == "ADM" else None
    actor_id = resolved_by
    allowed, reason = authorize(actor_id, permission, society_id)
    if not allowed:
        return False, f"Permission denied: {reason}"
    row = db._execute(
        "UPDATE concerns_assigns SET status='resolved', resolved_by=%s, updated_at=NOW() "
        "WHERE concern_id=%s AND society_id=%s AND role=%s AND entity_id=%s AND status=%s "
        "RETURNING id",
        (resolved_by, concern_id, society_id, role, entity_id, from_status), fetch_one=True,
    )
    if not row:
        msg = "No active (accepted) assignment found for you on this concern" if role == "ADM" \
            else "No active (assigned) assignment found for you on this concern"
        return False, msg
    log_concern_transition(resolved_by, row["id"], concern_id,
                           from_status, "resolved", role, entity_id,
                           permission, society_id, comment="resolve")
    return True, "Marked resolved"


def is_any_admin_accepted(concern_id: int, society_id: int) -> bool:
    """True if ANY admin (role='ADM') assignment on this concern has
    reached status='accepted'. Per the Concerns workflow spec, the Security
    portal's 'Resolved' button additionally requires this — but only ever
    TOGETHER WITH the caller holding their own 'assigned' SEC row (see
    resolve_concern_assignment). On its own it used to be the whole gate,
    which offered the button to a guard who had never been assigned and then
    failed the write with "No active (assigned) assignment found"."""
    row = db._execute(
        "SELECT 1 FROM concerns_assigns WHERE concern_id=%s AND society_id=%s "
        "AND role='ADM' AND status='accepted' LIMIT 1",
        (concern_id, society_id), fetch_one=True,
    )
    return bool(row)


def close_concern(concern_id: int, society_id: int, closed_by: int | None = None, checked: bool = False) -> tuple[bool, str]:
    """CLOSE stage — admin/owner action: close a concern for ALL assignees
    at once. The sync trigger then rolls concerns.status up to 'closed' too.

    Guarded (it previously had none, and unconditionally reported success):
      * a concern with no assignment rows at all is NOT closable — the write
        matched nothing, the trigger left concerns.status at 'open', and the
        caller was still told "Concern closed" and sent a close push.
      * while any assignee is still 'assigned'/'accepted' the job is live,
        so closure is refused rather than stamping a working assignment
        'closed'.
    Rows still at invited/bid_submitted/declined are candidates nobody
    picked — they don't block closure, and marking them 'closed' simply
    retires them.
    `closed_by` is optional for backward compatibility with existing callers.
    """
    rows = db._execute(
        "SELECT status FROM concerns_assigns WHERE concern_id=%s AND society_id=%s",
        (concern_id, society_id), fetch_all=True,
    ) or []
    if not rows:
        return False, "Nobody has been assigned to this concern yet — invite or assign someone first"
    if any((r or {}).get("status") in CLOSE_BLOCKING_STAGES for r in rows):
        return False, "Work is still in progress — every assignee must mark it resolved first"
    if not checked:
        # Closing a concern is a non-financial activity: once a Core office is seated the maker/checker table asks for
        # a check (Supervisor for an owner's closure, Core seats for an officer's). Nothing closes until it is signed.
        from app.security.audit_context import get_current_user_role
        from app.services import maker_checker_service as _mcs
        try:
            _cid, needs, mc_msg = _mcs.open_check(
                society_id, closed_by, "concern_close", "concern", concern_id, f"Close concern #{concern_id}",
                "owner" if get_current_user_role() == "apartment" else None)
        except Exception as exc:  # noqa: BLE001 - fail closed: no maker/checker row for this login
            return False, f"This concern cannot be closed by you: {exc}"
        if needs:
            return False, mc_msg or "Sent for checking"
    db._execute(
        "UPDATE concerns_assigns SET status='closed', closed_by=%s, updated_at=NOW() "
        "WHERE concern_id=%s AND society_id=%s AND status <> 'closed' RETURNING id",
        (closed_by, concern_id, society_id), fetch_all=True,
    )
    return True, "Concern closed"


def _current_fy() -> int:
    """Financial-year start year for 'today' (1-Apr..31-Mar cycle). Mirrors
    fn_current_financial_year() in estatehub.sql — keep both in sync."""
    today = today_ist()
    return today.year - 1 if today.month < 4 else today.year


def _fy_date_range(fy: int) -> tuple[date, date]:
    """(start, end) dates for a given financial-year start year."""
    return date(fy, 4, 1), date(fy + 1, 3, 31)


def get_qr_reissue_log(society_id: int, limit: int = 20) -> list[dict]:
    """
    Recent QR revoke/reissue actions for this society, newest first — the
    audit trail shown under the Settings-tab "Re-issue QR" tool. old_nonce/
    new_nonce are masked to their last 2 digits in the SELECT itself so a
    scanned/leaked full nonce doesn't sit in this admin-facing log too.
    """
    rows = db._execute(
        """SELECT rl.role_code, rl.entity_id, rl.entity_label,
                  RIGHT(rl.old_nonce, 2) AS old_nonce_tail,
                  RIGHT(rl.new_nonce, 2) AS new_nonce_tail,
                  rl.reason, rl.created_at, u.name AS actor_name
           FROM qr_reissue_log rl
           LEFT JOIN users u ON u.id = rl.actor_user_id
           WHERE rl.society_id = %s
           ORDER BY rl.created_at DESC
           LIMIT %s""",
        (society_id, limit), fetch_all=True,
    )
    return rows or []


def get_available_financial_years(society_id: int) -> list[int]:
    """
    FY-start-year options for the Financials tab's FY selector: the
    society's calc_start_date's year through the current FY, inclusive.
    Mirrors _current_fy()'s Apr-Mar cycle for both ends.
    """
    row = db._execute(
        "SELECT calc_start_date FROM societies WHERE id = %s",
        (society_id,), fetch_one=True,
    )
    calc_start = (row or {}).get("calc_start_date")
    if not calc_start:
        return [_current_fy()]
    start_fy = calc_start.year - 1 if calc_start.month < 4 else calc_start.year
    end_fy = _current_fy()
    start_fy = min(start_fy, end_fy)
    return list(range(start_fy, end_fy + 1))


def fy_label(fy: int) -> str:
    """'2025-26' style label for a FY-start-year."""
    return f"{fy}-{str(fy + 1)[-2:]}"


# Calendar months in FY display order (Apr..Mar), for the Cashbook KPI
# card's Month Selector. fn_cashbook_month_page takes p_month as a plain
# calendar month (1-12) and resolves the calendar year itself from
# (fy, month) — see that function's header comment for the Dec->Jan
# rollover reasoning this mirrors.
MONTH_OPTIONS: list[dict] = [
    {"value": m, "label": lbl} for m, lbl in [
        (4, "Apr"), (5, "May"), (6, "Jun"), (7, "Jul"), (8, "Aug"), (9, "Sep"),
        (10, "Oct"), (11, "Nov"), (12, "Dec"), (1, "Jan"), (2, "Feb"), (3, "Mar"),
    ]
]


def get_month_options() -> list[dict]:
    """[{'value': 4, 'label': 'Apr'}, ...] in FY display order (Apr..Mar)."""
    return MONTH_OPTIONS


def _current_fy_month() -> int:
    """Today's plain calendar month (1-12) — default selection for the
    Cashbook KPI card's Month Selector."""
    return today_ist().month


def get_account_options(society_id: int) -> list[dict]:
    """[{'id': 633, 'label': 'CiH', 'depth': 2}, ...] in depth-first tree
    order, for the Ledger card's Ledger Account selector. Backed by
    fn_accounts_hierarchy — same shared source of truth the Accounts list
    card's TreeView uses (see render_accounts_tree_card in renderers.py),
    so the dropdown's ordering always matches the tree's."""
    rows = db._execute(
        "SELECT id, COALESCE(tab_name, name) AS label, depth "
        "FROM fn_accounts_hierarchy(%s, NULL)",
        (society_id,), fetch_all=True,
    ) or []
    return [{"id": r["id"], "label": r["label"], "depth": r["depth"]} for r in rows]


def get_income_tax_mutuality_summary(society_id: int, fy: int) -> dict | None:
    """
    Wraps fn_income_tax_summary_fy(society_id, fy) — mutual vs non_mutual
    income/expense breakup for the FY, reshaped into a flat dict for the
    on-screen KPI card in render_fy_closing_card. Returns None on any
    failure so the caller can hide the card rather than error the page.
    """
    try:
        rows = db._execute(
            "SELECT * FROM fn_income_tax_summary_fy(%s,%s)",
            (society_id, fy), fetch_all=True,
        ) or []
    except Exception:  # noqa: BLE001
        return None

    totals = {
        ("Income", "mutual"): 0.0, ("Income", "non_mutual"): 0.0,
        ("Expense", "mutual"): 0.0, ("Expense", "non_mutual"): 0.0,
    }
    for row in rows:
        key = (row.get("category"), row.get("nature"))
        if key in totals:
            totals[key] += D(row.get("total_amount") or 0)

    return {
        "mutual_income": totals[("Income", "mutual")],
        "non_mutual_income": totals[("Income", "non_mutual")],
        "non_mutual_expense": totals[("Expense", "non_mutual")],
        "taxable_estimate": totals[("Income", "non_mutual")] - totals[("Expense", "non_mutual")],
    }


def get_fy_closing_report(society_id: int, fy: int) -> tuple[list[dict], str | None]:
    """
    Wraps fn_fy_closing_report(society_id, fy). The function resolves the
    society's Dep account internally (fn_resolve_depreciation_account,
    ILIKE 'Depreciation%') — no separate lookup needed here.

    Returns (rows, error_message). error_message is set (rows == []) if
    the query itself fails (e.g. no accounts seeded yet for this society).
    """
    try:
        rows = db._execute(
            "SELECT * FROM fn_fy_closing_report(%s,%s)",
            (society_id, fy), fetch_all=True,
        ) or []
        return rows, None
    except Exception as e:  # noqa: BLE001
        return [], str(e)


# ── FY CLOSE / statutory reserve appropriation ─────────────────────────────
# The UP Apartment Act 2010 and the 2011 Model Bye-Laws say common profits form the
# nucleus of the reserve funds but fix NO percentage. The share of net surplus moved to
# the Reserve Fund at FY close is therefore society policy: the regime parameter
# `reserve_appropriation_pct` (seeded 25, set by General Body resolution). Passing
# reserve_pct=None (the default) uses that parameter. fn_fy_close_preview is the read-only half (surplus, proposed
# amount, and every reason the close would be refused) so the card can explain
# itself before the admin commits; fn_fy_close_reserve_appropriation is the
# write half. Both are idempotent per (society, FY) — see the fy_closures
# table comment in estatehub.sql.

DEFAULT_RESERVE_APPROPRIATION_PCT = None   # None -> the society's `reserve_appropriation_pct` rule


def get_fy_close_preview(society_id: int, fy: int,
                         reserve_pct: float | None = DEFAULT_RESERVE_APPROPRIATION_PCT) -> tuple[dict | None, str | None]:
    """
    Read-only close preview for the FY Closing card: net surplus for the FY,
    the amount a `reserve_pct` appropriation would move, which account would
    receive it, and `blockers` explaining why the close button is disabled.

    Returns (preview_dict_or_None, error_message). A None preview with no
    error is a legitimate answer when the society has no accounts seeded yet.
    """
    try:
        row = db._execute(
            "SELECT * FROM fn_fy_close_preview(%s,%s,%s)",
            (society_id, fy, reserve_pct), fetch_one=True,
        )
        return (row or None), None
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def close_fy_with_reserve_appropriation(society_id: int, fy: int,
                                        reserve_pct: float | None = DEFAULT_RESERVE_APPROPRIATION_PCT,
                                        created_by: int | None = None) -> tuple[dict | None, str | None]:
    """
    Close the FY and post the statutory reserve appropriation:
        Dr  Income Expenditure A/c
            Cr  Reserve Fund
    for `reserve_pct` of the FY's net surplus.

    Refuses on books that do not balance. Idempotent — a second call for the
    same (society, FY) returns status 'already_closed' having posted nothing,
    so a double click or two admins racing cannot double-appropriation the
    reserve.

    Returns (result_dict_or_None, error_message). The error_message carries
    the SQL exception text, which is already written to be human-readable
    (e.g. the statutory-lock message from fn_process_fund_utilization, or the
    unbalanced-books message).

    The shared export/FY-close gate runs first so no entry path skips the
    close controls (ICAI5 A3): a blocked close returns the list of failed
    controls and posts nothing.
    """
    # Shared gate: books balance, ledger chain verifies, arrears tie, and
    # creditors tie must all pass before the year may be closed.
    gate = export_gate(society_id, fy)
    if not gate["allowed"]:
        failed = [name for name, c in (gate.get("controls") or {}).items()
                  if not c.get("passed")]
        detail = gate.get("reason") or "controls failed"
        if failed:
            detail += "; failed controls: " + ", ".join(failed)
        return None, detail

    try:
        row = db._execute(
            "SELECT * FROM fn_fy_close_reserve_appropriation(%s,%s,%s,%s)",
            (society_id, fy, reserve_pct, created_by), fetch_one=True,
        )
        return (row or None), None
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def get_fy_closure_history(society_id: int, limit: int = 10) -> list[dict]:
    """
    Past FY closures for this society, most recent first.

    The closing user's name is resolved in a second query rather than a
    LEFT JOIN: it keeps this a plain single-table select (which the test
    fake's SQL engine can execute) and it is one extra round trip on a
    list that is rendered once per FY Closing card load.
    """
    try:
        closures = db._execute(
            """SELECT * FROM fy_closures
               WHERE society_id = %s
               ORDER BY financial_year DESC
               LIMIT %s""",
            (society_id, limit), fetch_all=True,
        ) or []
        if not closures:
            return []

        closed_by = {c["closed_by"] for c in closures if c.get("closed_by")}
        names: dict[int, str] = {}
        if closed_by:
            user_rows = db._execute(
                "SELECT id, name FROM users WHERE id = ANY(%s)",
                (list(closed_by),), fetch_all=True,
            ) or []
            names = {u["id"]: u.get("name") for u in user_rows}

        for c in closures:
            c["closed_by_username"] = names.get(c.get("closed_by"))
        return closures
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_fy_closure_history: {e}")
        return []


def get_receipts_payments_fy(society_id: int, fy: int) -> tuple[list[dict], str | None]:
    """
    Wraps fn_receipts_payments_fy(society_id, fy).
    Returns Receipts & Payments Account rows (cash basis).
    """
    try:
        rows = db._execute(
            "SELECT * FROM fn_receipts_payments_fy(%s,%s)",
            (society_id, fy), fetch_all=True,
        ) or []
        return rows, None
    except Exception as e:  # noqa: BLE001
        return [], str(e)


def get_income_expenditure_fy(society_id: int, fy: int) -> tuple[list[dict], str | None]:
    """
    Wraps fn_income_expenditure_fy(society_id, fy).
    Returns Income & Expenditure Account rows (accrual basis).
    """
    try:
        rows = db._execute(
            "SELECT * FROM fn_income_expenditure_fy(%s,%s)",
            (society_id, fy), fetch_all=True,
        ) or []
        return rows, None
    except Exception as e:  # noqa: BLE001
        return [], str(e)


def get_balance_sheet_fy(society_id: int, fy: int) -> tuple[list[dict], str | None]:
    """
    Wraps fn_balance_sheet_fy(society_id, fy).
    Returns Balance Sheet rows (position statement).
    """
    try:
        rows = db._execute(
            "SELECT * FROM fn_balance_sheet_fy(%s,%s)",
            (society_id, fy), fetch_all=True,
        ) or []
        return rows, None
    except Exception as e:  # noqa: BLE001
        return [], str(e)


def get_member_ledger(
    society_id: int, entity_id: int, role: str,
    page: int = 1, page_size: int = 50,
    financial_year: int | None = None
) -> tuple[list[dict], int, str | None]:
    """
    "My Transactions" passbook — every entry posted against this member's
    Sundry Debtors balance, in chronological order, with a running
    balance. Works for role in ('apartment','vendor','security') since
    fn_post_receivable_accrual / fn_verify_receivable / fn_pay_apartment_
    dues_fifo all tag both legs with entity_id + role.

    This is the practical answer to "give each owner a subaccount under
    Sundry Debtors": rather than a chart-of-accounts row per apartment/
    vendor/guard, transactions.entity_id + .role (added specifically to
    disambiguate the three entity tables — see estatehub.sql) already let
    us filter down to one member's own entries. Restricting to acc_id
    under "Sundry Debtors" (the control account 8 and its Digital/Cash
    leaves 81/82) is what turns that filter into a real personal ledger:
    Dr rows are amounts billed to this member (posted at receivable
    creation, accrual basis, 2026-08), Cr rows are amounts collected from
    them, and the running balance is what they currently owe — the same
    shape as a "Flat 101 Debtors Account" ledger, without a per-member
    accounts.id row.

    Opening dues: a bill that was brought in from before EstateHub (Annex C arrears at onboarding, history imports) has
    no accrual journal, so its Dr is not among the transactions. One synthetic Dr line, "Opening dues brought
    forward", stands in for it: per bill, amount minus the Dr already posted for that bill, so the closing
    balance equals the Pending Dues card (Σ amount − paid_amount of the open bills). It is dated the day of the
    member's first ledger entry or their oldest such bill, whichever is earlier, and carries id 0.

    Returns (rows, total_count, error). Each row: trx_date, acc_particulars,
    entry_side ('Dr'/'Cr'), amount, mode, running_balance, breakdown.
    """
    try:
        offset = (page - 1) * page_size
        params = [society_id, entity_id, role, society_id, entity_id, role, society_id, entity_id, role]
        
        # We use a CTE to calculate the running balance and component breakdown over the 
        # *entire* history, so that paginating/filtering doesn't break the balance.
        query = """
            WITH src AS (
                SELECT t.id, t.trx_date, t.acc_particulars, t.entry_side, t.amount, t.mode, t.journal_id
                FROM transactions t
                JOIN accounts a ON a.id = t.acc_id AND a.society_id = t.society_id
                WHERE t.society_id = %s
                  AND t.entity_id = %s
                  AND t.role = %s
                  AND a.name ILIKE '%%Sundry Debtors%%'
                UNION ALL
                SELECT 0, LEAST(o.first_bill,
                                COALESCE((SELECT MIN(t3.trx_date) FROM transactions t3
                                          JOIN accounts a3 ON a3.id = t3.acc_id AND a3.society_id = t3.society_id
                                          WHERE t3.society_id = %s AND t3.entity_id = %s AND t3.role = %s
                                            AND a3.name ILIKE '%%Sundry Debtors%%'), o.first_bill)),
                       'Opening dues brought forward', 'Dr', o.gap, 'opening', NULL::int
                FROM (
                    SELECT MIN(g.period_month) AS first_bill, SUM(g.gap) AS gap
                    FROM (
                        SELECT r.period_month,
                               GREATEST(r.amount - COALESCE((
                                   SELECT SUM(t4.amount) FROM transactions t4
                                   JOIN accounts a4 ON a4.id = t4.acc_id AND a4.society_id = t4.society_id
                                   WHERE t4.society_id = r.society_id AND t4.source_table = 'receivables'
                                     AND t4.source_id = r.id AND t4.entry_side = 'Dr'
                                     AND a4.name ILIKE '%%Sundry Debtors%%'), 0), 0) AS gap
                        FROM receivables r
                        WHERE r.society_id = %s AND r.entity_id = %s AND r.role = %s
                          AND r.status NOT IN ('cancelled', 'rejected', 'credit')
                    ) g
                    WHERE g.gap > 0
                ) o
                WHERE o.gap > 0
            ),
            ledger AS (
                SELECT t.id, t.trx_date, t.acc_particulars, t.entry_side, t.amount,
                       t.mode,
                       SUM(CASE WHEN t.entry_side = 'Dr' THEN t.amount ELSE -t.amount END)
                           OVER (ORDER BY t.trx_date, t.id
                                 ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_balance,
                       (
                           SELECT string_agg(a2.name || ': ' || t2.amount, ', ')
                           FROM transactions t2
                           JOIN accounts a2 ON a2.id = t2.acc_id AND a2.society_id = t2.society_id
                           WHERE t2.journal_id = t.journal_id
                             AND t2.id != t.id
                       ) AS breakdown
                FROM src t
            )
            SELECT *, count(*) OVER() AS total_count
            FROM ledger
            WHERE 1=1
        """
        
        if financial_year:
            query += " AND trx_date >= %s AND trx_date <= %s"
            params.extend([f"{financial_year}-04-01", f"{financial_year + 1}-03-31"])

        query += """
            ORDER BY trx_date DESC, id DESC
            LIMIT %s OFFSET %s
        """
        params.extend([page_size, offset])
        
        rows = db._execute(query, tuple(params), fetch_all=True) or []
        total_count = rows[0]["total_count"] if rows else 0
        return rows, total_count, None
    except Exception as e:  # noqa: BLE001
        return [], 0, str(e)


# ════════════════════════════════════════════════════════════════════════════
# LOAD LIST
# ════════════════════════════════════════════════════════════════════════════

def _shape_cashbook_month_rows(raw_rows: list[dict]) -> tuple[list[dict], int]:
    """
    Turns fn_cashbook_month_page's flat per-row output (month_opening_balance
    / month_closing_balance / total_row_count / is_first_page / is_last_page
    repeated on every row) into the row list render_list_card actually
    displays: a synthetic 'CiH'/'B/F' row_type='bf' row on the page that
    starts the month, the real transaction rows as row_type='txn', and a
    synthetic 'CiH'/'C/F' row_type='closing' row on the page that ends the
    month — bracketing whatever page is currently in view, per spec, rather
    than only ever showing on page 1 / the last page.

    Column names match fn_cashbook_paired_v3/fn_cashbook_month_page's
    cr_*/dr_*/cih_running contract (2026-08) — see estatehub.sql. A month
    with zero transactions returns a single synthetic SQL row with all
    cr_/dr_ fields NULL (is_first_page = is_last_page = TRUE) — that
    becomes just the B/F row here (skipped as a transaction row, and the
    C/F append below reuses the same balance since opening == closing).
    """
    if not raw_rows:
        return [], 0

    meta = raw_rows[0]
    opening = meta.get("month_opening_balance")
    closing = meta.get("month_closing_balance")
    total = int(meta.get("total_row_count") or 0)
    is_first = bool(meta.get("is_first_page"))
    is_last = bool(meta.get("is_last_page"))
    month_start = meta.get("row_date")

    shaped: list[dict] = []
    if is_first:
        shaped.append({
            "row_type": "bf", "row_date": month_start,
            "cr_account_name": "CiH", "cr_particulars": "B/F",
            "cih_running": opening,
        })

    for r in raw_rows:
        if r.get("cr_account_name") is None and r.get("dr_account_name") is None:
            continue  # the synthetic empty-month row — already represented by the B/F row above
        shaped.append({**r, "row_type": "txn"})

    if is_last:
        shaped.append({
            "row_type": "closing", "row_date": month_start,
            "dr_account_name": "CiH", "dr_particulars": "C/F",
            "cih_running": closing,
        })

    return shaped, total


def _security_where(filters: dict) -> str:
    """WHERE over fn_security_list() for the on/off duty cards; shared by load_list() and _build_list_sql()."""
    conds = []
    gate_pass = filters.get("gate_pass")
    if isinstance(gate_pass, dict):
        if gate_pass.get("eq") is True or gate_pass.get("gt") is not None:
            conds.append("gate_pass = TRUE")
        elif gate_pass.get("eq") is False:
            conds.append("gate_pass = FALSE")
    elif str(gate_pass).lower() in ("true", "false"):
        conds.append(f"gate_pass = {str(gate_pass).upper()}")
    if filters.get("active"):
        conds.append("active = TRUE")
    return " WHERE " + " AND ".join(conds) if conds else ""


def _attendance_where(filters: dict, sec_id) -> tuple[str, list]:
    """Extra WHERE for the attendance list, shared by load_list() and _build_list_sql()."""
    sql, params = "", []
    if sec_id:
        # sec_id is a security_staff.id: pin the role, or an accountant whose users.id has the same number matches too
        sql = " AND g.entity_id=%s AND g.role='SEC'"
        params.append(sec_id)
    for key, cond in (
        ("shift_time_in_to", "g.time_in < %s"),
        ("shift_time_out_from", "g.time_out >= %s"),
        ("shift_time_out_to", "g.time_out < %s"),
    ):
        if filters.get(key):
            sql += f" AND {cond}"
            params.append(filters[key])
    return sql, params


# A bought ticket that still counts: neither it, its booking nor its receipt is cancelled.
# Shared by the ticket lists and the Tickets Bought card (aliases eti, et).
LIVE_TICKET_SQL = (
    " AND eti.status <> 'cancelled' AND et.status <> 'cancelled'"
    " AND NOT EXISTS (SELECT 1 FROM receipts r WHERE r.id = et.receipt_id AND r.status = 'cancelled')"
)


# Who sees an event, by events.open_to. Roles not listed (admin, master) see every event.
_STAFF_ROLES = ("staff", "supervisor", "accountant", "auditor", "ca", "adviser", "security")
_EVENT_AUDIENCE = {
    "apartment": ["all", "resident_only", "resident_and_staff"],
    **{r: ["all", "resident_and_staff"] for r in _STAFF_ROLES},
    "vendor": ["all"],
}


def event_visible(open_to, role) -> bool:
    return role not in _EVENT_AUDIENCE or (open_to or "all") in _EVENT_AUDIENCE[role]


def events_list_sql(select: str, sid, search, role) -> tuple[str, list]:
    """fn_events_list() narrowed to what `role` may see. Shared by the list, its count and the inspector."""
    sql, params = f"SELECT {select} FROM fn_events_list(%s,%s)", [sid, search]
    if role in _EVENT_AUDIENCE:
        sql += " WHERE COALESCE(open_to,'all') = ANY(%s)"
        params.append(_EVENT_AUDIENCE[role])
    return sql, params


def _open_poll_sql(status) -> str:
    """The "active" list holds what is still open for voting, like the Active Polls card: a poll past ends_at but not
    yet declared by the scheduler is not open. ends_at is IST wall-clock time."""
    return " AND (ends_at IS NULL OR ends_at > (NOW() AT TIME ZONE 'Asia/Kolkata'))" if status == "active" else ""


def _build_list_sql(entity: str, filters: dict, page: int = 1,
                    page_size: int = PAGE_SIZE) -> tuple[str, tuple]:
    """
    Single source of truth for the (paginated) data SELECT used by load_list().

    Returns (sql_string, params_tuple) for the row query so the List Inspector
    can surface an editable, copy-pasteable query and re-execute it directly.
    Mirrors the branch logic in load_list() exactly.
    """
    sid    = _sid(filters)
    apt_id = _apt_id(filters)
    ven_id = _ven_id(filters)
    sec_id = _sec_id(filters)
    eid    = _eid(filters)
    offset = (page - 1) * page_size
    s      = (filters.get("search") or None)

    # ── APARTMENTS ──────────────────────────────────────────────────────
    if entity == "apartments":
        pdues_filter = filters.get("pending_dues", None)
        if pdues_filter is None:
            p_has_dues_sql = "NULL"
        elif isinstance(pdues_filter, dict):
            if "gt" in pdues_filter:
                p_has_dues_sql = "TRUE"
            elif "eq" in pdues_filter:
                p_has_dues_sql = "FALSE" if pdues_filter.get("eq", 0.0) == 0.0 else "TRUE"
            else:
                p_has_dues_sql = "NULL"
        else:
            p_has_dues_sql = "TRUE" if pdues_filter else "NULL"
        if apt_id:
            return ("SELECT * FROM fn_apartments_list(%s,%s," + p_has_dues_sql + ") WHERE id=%s",
                    (sid, s, apt_id))
        return ("SELECT * FROM fn_apartments_list(%s,%s," + p_has_dues_sql + ") LIMIT %s OFFSET %s",
                (sid, s, page_size, offset))

    if entity == "apartment_users":
        if apt_id:
            return ("SELECT * FROM vw_apartment_users WHERE society_id=%s AND apartment_id=%s LIMIT %s OFFSET %s",
                    (sid, apt_id, page_size, offset))
        return ("SELECT * FROM vw_apartment_users WHERE society_id=%s LIMIT %s OFFSET %s",
                (sid, page_size, offset))

    # ── VENDORS ─────────────────────────────────────────────────────────
    if entity == "vendors":
        app_filter = filters.get("active_passes", None)
        if app_filter is None:
            p_has_passes_sql = "NULL"
        elif isinstance(app_filter, dict):
            p_has_passes_sql = "TRUE" if "gt" in app_filter else "NULL"
        else:
            p_has_passes_sql = "TRUE" if app_filter else "NULL"
        if ven_id:
            return ("SELECT * FROM fn_vendors_list(%s,%s," + p_has_passes_sql + ") WHERE id=%s",
                    (sid, s, ven_id))
        return ("SELECT * FROM fn_vendors_list(%s,%s," + p_has_passes_sql + ") LIMIT %s OFFSET %s",
                (sid, s, page_size, offset))

    # ── SECURITY ────────────────────────────────────────────────────────
    if entity == "security":
        if sec_id:
            return ("SELECT * FROM fn_security_list(%s,%s) WHERE id=%s",
                    (sid, s, sec_id))
        return ("SELECT * FROM fn_security_list(%s,%s)" + _security_where(filters) + " LIMIT %s OFFSET %s",
                (sid, s, page_size, offset))

    # ── EVENTS ──────────────────────────────────────────────────────────
    if entity == "events":
        sql, params = events_list_sql("*", sid, s, filters.get("portal_role"))
        return (sql + " LIMIT %s OFFSET %s", (*params, page_size, offset))

    # ── POLLS ──────────────────────────────────────────────────────
    if entity == "polls":
        from app.security.audit_context import get_current_user_id as _uid
        return ("SELECT l.* FROM fn_polls_list(%s,%s,%s) l WHERE fn_poll_visible_to(l.id, %s)"
                + _open_poll_sql(filters.get("status")) + " LIMIT %s OFFSET %s",
                (sid, s, filters.get("status"), _uid(), page_size, offset))

    # ── CONCERNS ────────────────────────────────────────────────────────
    if entity == "concerns":
        extra, params = "", [sid]
        # kpi_concerns_total is deliberately society-wide on every portal
        # (per the Concerns workflow spec) — skip all owner/vendor/security
        # scoping below when set, so it isn't narrowed to "my own" rows.
        society_wide = filters.get("society_wide")
        creator_id = None if society_wide else filters.get("concern_creator_id")
        assigned_vnd_id = None if society_wide else filters.get("assigned_vnd_id")
        assigned_sec_id = None if society_wide else filters.get("assigned_sec_id")
        # assigned_status: filter concerns_assigns.status for the
        # currently-scoped vendor/security row (e.g. 'assigned' for the
        # vendor's "kpi_concerns_assigned" drilldown). Only meaningful
        # alongside assigned_vnd_id / assigned_sec_id.
        assigned_status = filters.get("assigned_status")
        if creator_id:
            extra += " AND c.created_by=%s"
            params.append(creator_id)
        elif assigned_vnd_id:
            extra += " AND EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id AND ca.role='VND' AND ca.entity_id=%s"
            params.append(assigned_vnd_id)
            if assigned_status:
                extra += " AND ca.status=%s"
                params.append(assigned_status)
            extra += ")"
        elif assigned_sec_id:
            extra += " AND EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id AND ca.role='SEC' AND ca.entity_id=%s"
            params.append(assigned_sec_id)
            if assigned_status:
                extra += " AND ca.status=%s"
                params.append(assigned_status)
            extra += ")"
        elif apt_id and not society_wide:
            extra += " AND c.apartment_id=%s"
            params.append(apt_id)
        if s:
            extra += " AND (a.flat_number ILIKE %s OR c.concern_type ILIKE %s)"
            params += [f"%{s}%", f"%{s}%"]
        # Top-level concerns.status filter (e.g. {"status": "open"} for the
        # kpi_concerns_open drilldown). Defaults to "everything not closed"
        # so plain browsing still hides closed concerns. status="all" (used
        # by kpi_concerns_total) is an explicit sentinel to show literally
        # every concern, including closed ones.
        status_filter = filters.get("status")
        if status_filter == "all":
            pass
        elif status_filter:
            extra += " AND c.status=%s"
            params.append(status_filter)
        else:
            extra += " AND c.status != 'closed'"
        adm_assignee_id = filters.get("adm_assignee_id")
        if adm_assignee_id:
            extra += " AND EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id AND ca.role='ADM' AND ca.entity_id=%s"
            params.append(adm_assignee_id)
            if assigned_status:
                extra += " AND ca.status=%s"
                params.append(assigned_status)
            extra += ")"
        # Vendor portal: show every concern this vendor has any row for
        # (invited, bid_submitted, assigned, or resolved), at any lifecycle
        # stage — concerns_assigns is now the single source (concerns_invite
        # retired 2026-07). If a KPI drilldown passed `assigned_status`
        # (e.g. "kpi_concerns_assigned" -> "Assigned To Me"), narrow to that
        # specific concerns_assigns.status instead of "anything not closed".
        # Fixed 2026-08 — this branch is the one _apply_portal_filters
        # actually always populates per-portal (vnd_assignee_id), so
        # assigned_status needs to be read HERE, not only in the separate
        # assigned_vnd_id branch above which nothing ever sets. See
        # Concerns_Workflow_Review.md §3.2.
        vnd_assignee_id = None if society_wide else filters.get("vnd_assignee_id")
        if vnd_assignee_id:
            extra += " AND EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id AND ca.role='VND' AND ca.entity_id=%s"
            params.append(vnd_assignee_id)
            if assigned_status:
                extra += " AND ca.status=%s"
                params.append(assigned_status)
            else:
                extra += " AND ca.status != 'closed'"
            extra += ")"

        # Security portal: same, for security staff.
        sec_assignee_id = None if society_wide else filters.get("sec_assignee_id")
        if sec_assignee_id:
            extra += " AND EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id AND ca.role='SEC' AND ca.entity_id=%s"
            params.append(sec_assignee_id)
            if assigned_status:
                extra += " AND ca.status=%s"
                params.append(assigned_status)
            else:
                extra += " AND ca.status != 'closed'"
            extra += ")"
        t_extra, t_params = ("", []) if society_wide else _team_assignee_sql(filters, assigned_status)
        extra += t_extra
        params += t_params
        sc_extra, sc_params = _session_team_scope()
        extra += sc_extra
        params += sc_params
        triage = bool(filters.get("triage")) and not society_wide
        if triage:
            extra += TRIAGE_WHERE
        return (
            "SELECT c.*, a.flat_number FROM concerns c "
            "LEFT JOIN apartments a ON a.id = c.apartment_id AND a.society_id = c.society_id "
            "WHERE c.society_id=%s" + extra +
            " ORDER BY " + (TRIAGE_ORDER if triage else "c.created_at DESC") + " LIMIT %s OFFSET %s",
            tuple(params) + (page_size, offset),
        )

    # ── PATROL LOCATIONS ────────────────────────────────────────────────
    if entity == "patrol_locations":
        if s:
            return (
                "SELECT * FROM patrol_locations WHERE society_id=%s AND location_name ILIKE %s ORDER BY location_name LIMIT %s OFFSET %s",
                (sid, f"%{s}%", page_size, offset)
            )
        return (
            "SELECT * FROM patrol_locations WHERE society_id=%s ORDER BY location_name LIMIT %s OFFSET %s",
            (sid, page_size, offset)
        )

    # ── PATROL SCANS ──────────────────────────────────────────────────────
    if entity == "patrol_scans":
        # Filters: date_from, date_to, security_user_id (for per-guard view)
        sec_uid = filters.get("security_user_id") or filters.get("user_id")
        date_from = filters.get("date_from")
        date_to   = filters.get("date_to")
        status    = filters.get("status")  # not used, kept for API consistency

        where, params = "", [sid]
        if sec_uid:
            where += " AND ps.security_user_id = %s"
            params.append(sec_uid)
        if date_from:
            where += " AND ps.scanned_at >= %s"
            params.append(date_from)
        if date_to:
            where += " AND ps.scanned_at <= %s"
            params.append(date_to)
        if s:
            where += " AND pl.location_name ILIKE %s"
            params.append(f"%{s}%")

        sql = f"""
            SELECT ps.id, ps.scanned_at, pl.location_name, u.name AS guard_name,
                   u.id AS guard_code, ps.notes
            FROM patrol_scans ps
            JOIN patrol_locations pl ON ps.location_id = pl.id
            JOIN users u ON ps.security_user_id = u.id
            WHERE ps.society_id = %s {where}
            ORDER BY ps.scanned_at DESC
            LIMIT %s OFFSET %s
        """
        count_sql = f"""
            SELECT COUNT(*) AS n FROM patrol_scans ps
            JOIN patrol_locations pl ON ps.location_id = pl.id
            JOIN users u ON ps.security_user_id = u.id
            WHERE ps.society_id = %s {where}
        """
        params.extend([page_size, offset])
        return (sql, tuple(params)), (count_sql, tuple(params[:-2]))

    # ── PATROL TASKS ──────────────────────────────────────────────────────
    if entity == "patrol_tasks":
        # Filters: date_from, date_to, security_user_id (for per-guard view), status
        sec_uid = filters.get("security_user_id") or filters.get("user_id")
        date_from = filters.get("date_from")
        date_to   = filters.get("date_to")
        status    = filters.get("status")

        where, params = "", [sid]
        if sec_uid:
            where += " AND pt.security_user_id = %s"
            params.append(sec_uid)
        if date_from:
            where += " AND pt.assigned_at >= %s"
            params.append(date_from)
        if date_to:
            where += " AND pt.assigned_at <= %s"
            params.append(date_to)
        if status:
            where += " AND pt.status = %s"
            params.append(status)
        if s:
            where += " AND pl.location_name ILIKE %s"
            params.append(f"%{s}%")

        sql = f"""
            SELECT pt.id, pt.assigned_at, pt.expires_at, pt.status,
                   pl.location_name, u.name AS guard_name, u.id AS guard_code,
                   ps.scanned_at AS completed_at
            FROM patrol_tasks pt
            JOIN patrol_locations pl ON pt.location_id = pl.id
            JOIN users u ON pt.security_user_id = u.id
            LEFT JOIN patrol_scans ps
              ON ps.security_user_id = pt.security_user_id
              AND ps.location_id = pt.location_id
              AND ps.scanned_at BETWEEN pt.assigned_at AND pt.expires_at
            WHERE pt.society_id = %s {where}
            ORDER BY pt.assigned_at DESC
            LIMIT %s OFFSET %s
        """
        count_sql = f"""
            SELECT COUNT(*) AS n FROM patrol_tasks pt
            JOIN patrol_locations pl ON pt.location_id = pl.id
            JOIN users u ON pt.security_user_id = u.id
            WHERE pt.society_id = %s {where}
        """
        params.extend([page_size, offset])
        return (sql, tuple(params)), (count_sql, tuple(params[:-2]))

    # ── GATE LOGS ───────────────────────────────────────────────────────
    if entity == "gate_logs":
        return ("SELECT * FROM fn_gate_logs_named(%s,%s,CURRENT_DATE) LIMIT %s OFFSET %s",
                (sid, s, page_size, offset))

    # ── RECEIPTS ────────────────────────────────────────────────────────
    if entity == "receipts":
        if filters.get("portal_role") in ("apartment", "vendor", "security"):
            eid = None   # own-scope: an entity_id held in the browser must not widen what this portal sees
        p_eid   = eid or apt_id or ven_id or sec_id
        p_etype = (
            "apartment" if apt_id else "vendor" if ven_id else "security" if sec_id else None
        ) if not eid else filters.get("entity_role")
        sec_uid = filters.get("user_id") if filters.get("security_id") else None
        date_from = filters.get("date_from")
        date_to   = filters.get("date_to")
        month     = filters.get("month")
        year      = filters.get("year")
        status    = filters.get("status")

        date_where = ""
        date_params: list = []
        if date_from:
            date_where += " AND receipt_date >= %s"
            date_params.append(date_from)
        if date_to:
            date_where += " AND receipt_date <= %s"
            date_params.append(date_to)
        if month:
            date_where += " AND DATE_TRUNC('month', receipt_date) = %s::DATE"
            date_params.append(f"{month}-01")
        if year:
            date_where += " AND EXTRACT(YEAR FROM receipt_date) = %s"
            date_params.append(int(year))
        status_where = ""
        if status:
            status_where = " AND status = %s"
            date_params.append(status)
        if filters.get("unreconciled"):
            status_where += " AND reconciled_at IS NULL"

        base_params = [sid, s, p_eid, p_etype]
        if sec_uid and not eid:
            where = "WHERE user_id = %s" + date_where + status_where
            return (
                (f"SELECT * FROM fn_receipts_list(%s,%s,NULL,NULL) {where} "
                f"ORDER BY receipt_date DESC LIMIT %s OFFSET %s"),
                tuple([sid, s, sec_uid] + date_params + [page_size, offset]),
            )
        return (
            "SELECT * FROM fn_receipts_list(%s,%s,%s,%s) "
            "WHERE 1=1" + date_where + status_where + " "
            "ORDER BY receipt_date DESC LIMIT %s OFFSET %s",
            tuple(base_params + date_params + [page_size, offset]),
        )

    # ── EXPENSES ────────────────────────────────────────────────────────
    if entity == "expenses":
        p_eid   = eid or ven_id or sec_id or apt_id
        p_etype = (
            "vendor" if ven_id else "security" if sec_id else "apartment" if apt_id else None
        ) if not eid else filters.get("entity_role")
        return ("SELECT * FROM fn_expenses_list(%s,%s,%s,%s) LIMIT %s OFFSET %s",
                (sid, s, p_eid, p_etype, page_size, offset))

    # ── CASHBOOK ────────────────────────────────────────────────────────
    if entity == "cashbook":
        p_eid   = eid or apt_id or ven_id or sec_id
        p_etype = (
            "apartment" if apt_id else "vendor" if ven_id else "security" if sec_id else None
        ) if not eid else filters.get("entity_role")
        fy = filters.get("financial_year", _current_fy())
        fy_start, fy_end = _fy_date_range(fy)
        # Fixed (2026-08): this called fn_cashbook_paired_v2, which no
        # longer exists in the schema (superseded by v3 — see SECTION 12
        # in estatehub.sql) — every "Cashbook" list view in every portal
        # was throwing a "function does not exist" DB error. v3 takes the
        # same (society_id, entity_id, entity_role, search, start, end)
        # positional args v2 did, so this is a drop-in rename.
        #
        # Month Selector (2026-08): when filters["month"] is set (Financials
        # > KPI Cashbook card), route through fn_cashbook_month_page instead
        # — it resolves month_opening_balance/month_closing_balance chained
        # across the FY (not just this month's own transactions, which is
        # what a plain date-range filter on v3 would give you) and paginates
        # internally, so page/page_size go straight into the function call
        # rather than an outer LIMIT/OFFSET. Search isn't supported in this
        # mode yet — fn_cashbook_month_page has no p_search param — so it's
        # dropped rather than silently ignored-but-still-shown in the UI;
        # renderers.py disables the search box whenever a month is selected.
        month = filters.get("month")
        if month:
            return ("SELECT * FROM fn_cashbook_month_page(%s,%s,%s,%s,%s,%s,%s)",
                    (sid, fy, month, p_eid, p_etype, page, page_size))
        return ("SELECT * FROM fn_cashbook_paired_v3(%s,%s,%s,%s,%s,%s) LIMIT %s OFFSET %s",
                (sid, p_eid, p_etype, s, fy_start, fy_end, page_size, offset))

    # ── RECEIVABLES ─────────────────────────────────────────────────────
    if entity == "receivables":
        p_status = filters.get("status")
        p_eid    = eid or apt_id or ven_id or sec_id
        p_etype  = (
            "apartment" if apt_id else "vendor" if ven_id else "security" if sec_id else None
        ) if not eid else filters.get("entity_role")
        date_from = filters.get("date_from")
        date_to   = filters.get("date_to")
        base_params = [sid, s, p_status, p_eid, p_etype]
        if date_from:
            base_params.append(date_from)
        else:
            base_params.append(None)
        if date_to:
            base_params.append(date_to)
        else:
            base_params.append(None)
        return ("SELECT * FROM fn_receivables_named(%s,%s,%s,%s,%s,%s,%s) LIMIT %s OFFSET %s",
                tuple(base_params + [page_size, offset]))

    # ── PAYABLES ────────────────────────────────────────────────────────
    if entity == "payables":
        p_status = filters.get("status")
        p_eid   = ven_id or sec_id
        p_etype = filters.get("role") or (
            "vendor" if ven_id else "security" if sec_id else None
        )
        shift_date_from = filters.get("shift_date_from")
        shift_date_to   = filters.get("shift_date_to")
        base_params = [sid, s, p_status, p_etype, p_eid]
        if shift_date_from:
            base_params.append(shift_date_from)
        else:
            base_params.append(None)
        if shift_date_to:
            base_params.append(shift_date_to)
        else:
            base_params.append(None)
        # Defense-in-depth: if no entity scoping is present (e.g. apartment
        # role somehow reached payables), return empty result rather than
        # leaking all society payables.
        if not p_eid and not p_etype:
            return "SELECT 1 WHERE FALSE", ()
        return ("SELECT * FROM fn_payables_named(%s,%s,%s,%s,%s,%s,%s) LIMIT %s OFFSET %s",
                tuple(base_params + [page_size, offset]))

    # ── ASSETS ──────────────────────────────────────────────────────────
    if entity in ("assets", "active_assets"):
        disposed = filters.get("disposed", False)
        return ("SELECT * FROM fn_asset_list(%s,%s,%s) LIMIT %s OFFSET %s",
                (sid, s, disposed, page_size, offset))

    # ── ACCOUNTS ────────────────────────────────────────────────────────
    if entity == "accounts":
        # Fixed (2026-08): fn_accounts_list's own ORDER BY was
        # `tab_name NULLS LAST, id` — alphabetical, not hierarchical, so a
        # child account could sort anywhere relative to its parent.
        # fn_accounts_hierarchy walks the tree depth-first instead (see
        # that function's header in estatehub.sql) — every child
        # immediately follows its parent, which is what the Accounts
        # TreeView (render_accounts_tree_card) needs to build correctly.
        # No LIMIT/OFFSET here: the TreeView renders the whole chart of
        # accounts at once (a few dozen rows, typically) rather than
        # paginating a tree row-by-row, which doesn't nest sensibly across
        # a page boundary.
        return ("SELECT * FROM fn_accounts_hierarchy(%s, %s)", (sid, s))

    # ── LEDGER ─────────────────────────────────────────────────────────
    if entity == "ledger":
        p_account_id = filters.get("account_id")
        if not p_account_id:
            raise ValueError("ledger requires account_id")
        fy = filters.get("financial_year", _current_fy())
        return (
            "SELECT * FROM fn_account_ledger_fy(%s,%s,%s) ORDER BY row_date, particulars",
            (sid, p_account_id, fy),
        )

    # ── LEDGER INDEX ────────────────────────────────────────────────────
    if entity == "ledger_index":
        fy = filters.get("financial_year", _current_fy())
        return (
            "SELECT * FROM fn_fy_closing_report(%s,%s) ORDER BY sort_path",
            (sid, fy),
        )

    # ── SOCIETIES ───────────────────────────────────────────────────────
    if entity == "societies":
        sid = _sid(filters)
        if sid:
            return ("SELECT * FROM fn_societies_list(%s, NULL, NULL, %s) LIMIT %s OFFSET %s",
                    (s, sid, page_size, offset))
        return ("SELECT * FROM fn_societies_list(%s) LIMIT %s OFFSET %s",
                (s, page_size, offset))

    # ── MASTER SOCIETIES ────────────────────────────────────────────────
    if entity == "master_societies":
        sid = _sid(filters)
        where_clauses = []
        params = []
        if sid:
            where_clauses.append("s.id=%s")
            params.append(sid)
        # Apply filters from KPI clicks
        plan_filter = filters.get("plan")
        if plan_filter:
            where_clauses.append("s.plan=%s")
            params.append(plan_filter)
        status_filter = filters.get("status")
        if status_filter == "expired":
            where_clauses.append("s.plan_validity < CURRENT_DATE")
        elif status_filter == "expiring_soon":
            where_clauses.append("s.plan_validity >= CURRENT_DATE AND s.plan_validity <= CURRENT_DATE + INTERVAL '30 days'")
        base_query = """
            SELECT 
                s.id, s.name, s.address, s.PAN_number, s.registration_number, 
                s.plan, s.plan_validity, 
                COUNT(a.id) AS apartment_count
            FROM societies s
            LEFT JOIN apartments a ON a.society_id = s.id
        """
        if where_clauses:
            base_query += " WHERE " + " AND ".join(where_clauses)
        base_query += " GROUP BY s.id"
        # Flat-count bands, counted as the KPI cards count them (active flats only).
        band = {"1-50": (1, 50), "51-100": (51, 100), "101-150": (101, 150), "150+": (151, 2147483647)}.get(filters.get("size"))
        if band:
            base_query += " HAVING COUNT(a.id) FILTER (WHERE a.active) BETWEEN %s AND %s"
            params.extend(band)
        base_query += " ORDER BY s.id DESC LIMIT %s OFFSET %s"
        params.extend([page_size, offset])
        return (base_query, tuple(params))

    # ── APT_CHARGES ─────────────────────────────────────────────────────
    if entity == "apt_charges":
        return ("SELECT * FROM fn_apt_charges_list(%s,%s) LIMIT %s OFFSET %s",
                (sid, apt_id, page_size, offset))

    # ── VEN_CHARGES ─────────────────────────────────────────────────────
    if entity == "ven_charges":
        return ("SELECT * FROM fn_ven_charges_list(%s,%s) LIMIT %s OFFSET %s",
                (sid, ven_id, page_size, offset))

    # ── ATTENDANCE ──────────────────────────────────────────────────────
    if entity == "attendance":
        extra_sql, extra_params = _attendance_where(filters, sec_id)
        return (
            "SELECT g.*, COALESCE(s.name, u.name, '') AS staff_name "
            "FROM gate_access g "
            "LEFT JOIN security_staff s ON s.id=g.entity_id AND g.role='SEC' "
            "LEFT JOIN users u ON u.id=g.entity_id AND g.role IN ('ACC','SPV','STF') "
            "WHERE g.society_id=%s AND g.role IN ('SEC','ACC','SPV','STF')" + extra_sql +
            " ORDER BY g.time_in DESC LIMIT %s OFFSET %s",
            tuple([sid] + extra_params + [page_size, offset]),
        )

    # ── SECURITY ROSTER ─────────────────────────────────────────────────
    if entity == "security_roster":
        extra_sql, extra_params = "", []
        if sec_id:
            extra_sql = " AND sr.security_id=%s"
            extra_params.append(sec_id)
        return (
            "SELECT sr.*, "
            "COALESCE(ss.name,'Unknown') AS security_name, "
            "COALESCE(au.email,'') AS assigned_by_name "
            "FROM security_roster sr "
            "JOIN security_staff ss ON ss.id=sr.security_id "
            "LEFT JOIN users au ON au.id=sr.assigned_by "
            "WHERE sr.society_id=%s" + extra_sql +
            " ORDER BY sr.roster_date DESC, sr.id DESC LIMIT %s OFFSET %s",
            tuple([sid] + extra_params + [page_size, offset]),
        )

    # ── APARTMENT USERS ───────────────────────────────────────────────────
    if entity == "apartment_users":
        extra_sql, extra_params = "", []
        if apt_id:
            extra_sql = " AND linked_id=%s"
            extra_params.append(apt_id)
        if s:
            return (
                "SELECT * FROM vw_apartment_users WHERE society_id=%s" + extra_sql +
                " AND (name ILIKE %s OR email ILIKE %s)"
                " ORDER BY created_at DESC LIMIT %s OFFSET %s",
                tuple([sid] + extra_params + [f"%{s}%", f"%{s}%", page_size, offset]),
            )
        return (
            "SELECT * FROM vw_apartment_users WHERE society_id=%s" + extra_sql +
            " ORDER BY created_at DESC LIMIT %s OFFSET %s",
            tuple([sid] + extra_params + [page_size, offset]),
        )

    return ("SELECT 1 WHERE FALSE", ())


def load_list(
    entity: str,
    filters: dict,
    page: int = 1,
    search: str = "",
    page_size: int = PAGE_SIZE,
) -> tuple[list, int]:
    sid    = _sid(filters)
    apt_id = _apt_id(filters)
    ven_id = _ven_id(filters)
    sec_id = _sec_id(filters)
    eid    = _eid(filters)
    offset = (page - 1) * page_size
    s      = search or None

    try:
        # ── NOCS ────────────────────────────────────────────────────────────
        if entity == "nocs":
            base_sql = """
                SELECT n.id, n.certificate_no, a.flat_number, a.owner_name,
                       n.issued_date, n.valid_until, n.revoked_at, n.status
                FROM nocs n
                LEFT JOIN apartments a ON a.id = n.apartment_id
                WHERE n.society_id=%s
            """
            count_sql = "SELECT COUNT(*) AS n FROM nocs n LEFT JOIN apartments a ON a.id = n.apartment_id WHERE n.society_id=%s"
            
            if s:
                search_cond = " AND (n.certificate_no ILIKE %s OR a.flat_number ILIKE %s)"
                rows = db._execute(
                    base_sql + search_cond + " ORDER BY n.created_at DESC LIMIT %s OFFSET %s",
                    (sid, f"%{s}%", f"%{s}%", page_size, offset), fetch_all=True
                ) or []
                cnt = db._execute(count_sql + search_cond, (sid, f"%{s}%", f"%{s}%"), fetch_one=True)
            else:
                rows = db._execute(
                    base_sql + " ORDER BY n.created_at DESC LIMIT %s OFFSET %s",
                    (sid, page_size, offset), fetch_all=True
                ) or []
                cnt = db._execute(count_sql, (sid,), fetch_one=True)
            
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── APARTMENTS ──────────────────────────────────────────────────────
        if entity == "apartments":
            # Portal scoping: apartment portal sees only their own flat
            pdues_filter = filters.get("pending_dues", None)   # None = key absent = no dues filter
            if pdues_filter is None:
                # kpi_apartments_total (and any other card with no dues filter):
                # pass NULL to fn_apartments_list so it returns ALL apartments.
                p_has_dues_sql = "NULL"
            elif isinstance(pdues_filter, dict):
                if "gt" in pdues_filter:
                    p_has_dues_sql = "TRUE"   # has dues
                elif "eq" in pdues_filter:
                    # {"eq": 0.0} → no dues; {"eq": nonzero} → has dues
                    p_has_dues_sql = "FALSE" if pdues_filter.get("eq", 0.0) == 0.0 else "TRUE"
                else:
                    p_has_dues_sql = "NULL"   # unrecognised dict key → no filter
            else:
                p_has_dues_sql = "TRUE" if pdues_filter else "NULL"
            p_apt_id = _apt_id(filters)
            if p_apt_id:
                rows = db._execute(
                    "SELECT * FROM fn_apartments_list(%s,%s," + p_has_dues_sql + ") WHERE id=%s",
                    (sid, s, p_apt_id), fetch_all=True,
                ) or []
                return rows, len(rows)
            rows = db._execute(
                "SELECT * FROM fn_apartments_list(%s,%s," + p_has_dues_sql + ") LIMIT %s OFFSET %s",
                (sid, s, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM fn_apartments_list(%s,%s," + p_has_dues_sql + ")", (sid, s), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── VENDORS ─────────────────────────────────────────────────────────
        if entity == "vendors":
            app_filter = filters.get("active_passes", None)  # None = key absent = no pass filter
            if app_filter is None:
                p_has_passes_sql = "NULL"   # kpi_vendors_total → all vendors
            elif isinstance(app_filter, dict):
                p_has_passes_sql = "TRUE" if "gt" in app_filter else "NULL"
            else:
                p_has_passes_sql = "TRUE" if app_filter else "NULL"
            p_ven_id = _ven_id(filters)
            if p_ven_id:
                rows = db._execute(
                    "SELECT * FROM fn_vendors_list(%s,%s," + p_has_passes_sql + ") WHERE id=%s",
                    (sid, s, p_ven_id), fetch_all=True,
                ) or []
                return rows, len(rows)
            rows = db._execute(
                "SELECT * FROM fn_vendors_list(%s,%s," + p_has_passes_sql + ") LIMIT %s OFFSET %s",
                (sid, s, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM fn_vendors_list(%s,%s," + p_has_passes_sql + ")", (sid, s), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── SECURITY ────────────────────────────────────────────────────────
        if entity == "security":
            p_sec_id = _sec_id(filters)
            if p_sec_id:
                rows = db._execute(
                    "SELECT * FROM fn_security_list(%s,%s) WHERE id=%s",
                    (sid, s, p_sec_id), fetch_all=True,
                ) or []
                return rows, len(rows)

            extra = _security_where(filters)

            rows = db._execute(
                "SELECT * FROM fn_security_list(%s,%s)" + extra + " LIMIT %s OFFSET %s",
                (sid, s, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM fn_security_list(%s,%s)" + extra, (sid, s), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── EVENTS ──────────────────────────────────────────────────────────
        if entity == "events":
            role = filters.get("portal_role")   # server-set by _apply_portal_filters
            sql, params = events_list_sql("*", sid, s, role)
            rows = db._execute(sql + " LIMIT %s OFFSET %s", (*params, page_size, offset), fetch_all=True) or []
            sql, params = events_list_sql("COUNT(*) AS n", sid, s, role)
            cnt = db._execute(sql, tuple(params), fetch_one=True)
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── EVENT TICKET ITEMS (the owner's bought tickets) ────────────────
        # Apartment-scoped via filters.owner_user_id (added by
        # _apply_portal_filters for the Owner portal → event_tickets.user_id).
        # Admin/owner-less lists are society-wide.
        if entity == "event_ticket_items":
            owner_uid = filters.get("owner_user_id")
            extra, params = "", [sid]
            if owner_uid:
                extra += " AND et.user_id=%s"
                params.append(owner_uid)
            if s:
                extra += " AND (e.title ILIKE %s OR eti.ticket_type ILIKE %s)"
                params += [f"%{s}%", f"%{s}%"]
            rows = db._execute(
                "SELECT eti.id AS id, eti.id AS ticket_item_id, et.id AS event_ticket_id, "
                "  eti.ticket_type, eti.status, eti.qr_payload, eti.scanned_at, "
                "  et.event_id, et.booking_reference, et.amount AS booking_amount, "
                "  e.title AS event_title, e.event_date, e.venue, "
                "  e.ticket_price, e.ticket_price2, "
                "  CASE WHEN eti.ticket_type = 'ADULT' THEN e.ticket_price ELSE e.ticket_price2 END AS price, "
                "  u.name AS owner_name "
                "FROM event_ticket_items eti "
                "JOIN event_tickets et ON et.id = eti.event_ticket_id "
                "JOIN events e ON e.id = et.event_id "
                "LEFT JOIN users u ON u.id = et.user_id "
                "WHERE eti.society_id=%s " + extra +
                " AND e.event_date>=fn_today_ist()" + LIVE_TICKET_SQL +
                " ORDER BY e.event_date ASC, eti.id DESC"
                " LIMIT %s OFFSET %s",
                params + [page_size, offset], fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM event_ticket_items eti "
                "JOIN event_tickets et ON et.id = eti.event_ticket_id "
                "JOIN events e ON e.id = et.event_id "
                "WHERE eti.society_id=%s " + extra + " AND e.event_date>=fn_today_ist()" + LIVE_TICKET_SQL,
                params, fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── VISITORS (gate QR scan register) ────────────────────────────
        # Was previously unhandled here (fell through to the `return [],0`
        # below), so list_visitors always rendered empty regardless of
        # filters. Backs kpi_presumed_visitor (Security portal "Presumed
        # Visitors" -> list_visitors -> profile_visitor). Joins the host
        # apartment + owner the same way load_profile's "visitor" branch
        # does, for consistent flat number / owner name display.
        if entity == "visitors":
            status_filter = filters.get("status")
            visit_date    = filters.get("visit_date")  # 'today' scoping, see _compute_dynamic_filter
            extra, params = "", [sid]
            if status_filter:
                extra += " AND v.status=%s"
                params.append(status_filter)
            if visit_date:
                extra += " AND v.visit_date=%s"
                params.append(visit_date)
            if s:
                extra += " AND (v.name ILIKE %s OR v.mobile ILIKE %s)"
                params += [f"%{s}%", f"%{s}%"]
            rows = db._execute(
                "SELECT v.*, "
                "  COALESCE(a.flat_number,'') AS flat_number, "
                "  COALESCE(u.name,'') AS owner_name "
                "FROM visitors v "
                "LEFT JOIN apartments a ON a.id=v.apartment_id "
                "LEFT JOIN users u ON u.linked_id=a.id AND u.role='apartment' "
                "  AND COALESCE(u.user_type,'owner')='owner' "
                "WHERE v.society_id=%s " + extra +
                " ORDER BY v.visit_date DESC, v.id DESC"
                " LIMIT %s OFFSET %s",
                params + [page_size, offset], fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM visitors v WHERE v.society_id=%s" + extra,
                params, fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── POLLS ──────────────────────────────────────────────────────
        if entity == "polls":
            # Poll expiration and reminders are now handled securely by the background scheduler
            # initialized in app/__init__.py (app/services/scheduler.py).
            p_status = filters.get("status")
            from app.security.audit_context import get_current_user_id as _uid
            rows = db._execute(
                "SELECT l.* FROM fn_polls_list(%s,%s,%s) l WHERE fn_poll_visible_to(l.id, %s)"
                + _open_poll_sql(p_status) + " LIMIT %s OFFSET %s",
                (sid, s, p_status, _uid(), page_size, offset), fetch_all=True,
            ) or []
            cnt_query = "SELECT COUNT(*) AS n FROM polls WHERE society_id=%s AND fn_poll_visible_to(id, %s)"
            cnt_params = [sid, _uid()]
            if p_status:
                cnt_query += " AND status=%s" + _open_poll_sql(p_status)
                cnt_params.append(p_status)
            cnt = db._execute(cnt_query, tuple(cnt_params), fetch_one=True)
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── CONCERNS ────────────────────────────────────────────────────────
        if entity == "concerns":
            extra, params = "", [sid]
            # Total Concerns is society-wide on every portal that shows it; same rule as _build_list_sql().
            society_wide = filters.get("society_wide")
            creator_id = None if society_wide else filters.get("concern_creator_id")
            assigned_vnd_id = None if society_wide else filters.get("assigned_vnd_id")
            assigned_sec_id = None if society_wide else filters.get("assigned_sec_id")
            assigned_status = filters.get("assigned_status")
            if creator_id:
                extra += " AND c.created_by=%s"
                params.append(creator_id)
            elif assigned_vnd_id:
                extra += " AND EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id AND ca.role='VND' AND ca.entity_id=%s"
                params.append(assigned_vnd_id)
                if assigned_status:
                    extra += " AND ca.status=%s"
                    params.append(assigned_status)
                extra += ")"
            elif assigned_sec_id:
                extra += " AND EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id AND ca.role='SEC' AND ca.entity_id=%s"
                params.append(assigned_sec_id)
                if assigned_status:
                    extra += " AND ca.status=%s"
                    params.append(assigned_status)
                extra += ")"
            elif apt_id and not society_wide:
                extra += " AND c.apartment_id=%s"
                params.append(apt_id)
            if s:
                extra += " AND (a.flat_number ILIKE %s OR c.concern_type ILIKE %s)"
                params += [f"%{s}%", f"%{s}%"]
            status_filter = filters.get("status")
            if status_filter == "all":
                pass   # closed concerns included
            elif status_filter:
                extra += " AND c.status=%s"
                params.append(status_filter)
            else:
                extra += " AND c.status != 'closed'"
            # NOTE (fixed 2026-08): _apply_portal_filters() (drilldown_callbacks.py)
            # is the thing that actually always populates vnd_assignee_id /
            # sec_assignee_id for vendor/security sessions — the
            # assigned_vnd_id / assigned_sec_id branch above is dead code,
            # nothing ever sets those keys. Without this block, load_list()
            # (which drives both the KPI count AND the drilldown rows) fell
            # through with NO vendor/security scoping at all: every vendor
            # and security guard saw every non-closed concern in the whole
            # society, and the list count didn't match the (correctly
            # scoped) KPI badge above it. _build_list_sql already had this
            # fix — load_list (the actual live path) did not. See
            # Concerns_Workflow_Review.md §3.2.
            
            adm_assignee_id = filters.get("adm_assignee_id")
            assigned_status = filters.get("assigned_status")
            if adm_assignee_id:
                extra += " AND EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id AND ca.role='ADM' AND ca.entity_id=%s"
                params.append(adm_assignee_id)
                # Apply assigned_status filter if requested, otherwise just check they are assigned
                if assigned_status:
                    extra += " AND ca.status=%s"
                    params.append(assigned_status)
                extra += ")"

            vnd_assignee_id = filters.get("vnd_assignee_id")
            if vnd_assignee_id:
                extra += " AND EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id AND ca.role='VND' AND ca.entity_id=%s"
                params.append(vnd_assignee_id)
                if assigned_status:
                    extra += " AND ca.status=%s"
                    params.append(assigned_status)
                else:
                    extra += " AND ca.status != 'closed'"
                extra += ")"
            sec_assignee_id = filters.get("sec_assignee_id")
            if sec_assignee_id:
                extra += " AND EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id AND ca.role='SEC' AND ca.entity_id=%s"
                params.append(sec_assignee_id)
                if assigned_status:
                    extra += " AND ca.status=%s"
                    params.append(assigned_status)
                else:
                    extra += " AND ca.status != 'closed'"
                extra += ")"
            # Supervisor / staff "Assigned To Me" (SPV / STF rows, entity_id = users.id) and the supervisor's
            # Needs Triage queue. Same helpers as _build_list_sql so the KPI badge, the rows and the count agree.
            t_extra, t_params = ("", []) if filters.get("society_wide") else _team_assignee_sql(filters, filters.get("assigned_status"))
            extra += t_extra
            params += t_params
            sc_extra, sc_params = _session_team_scope()
            extra += sc_extra
            params += sc_params
            triage = bool(filters.get("triage")) and not filters.get("society_wide")
            if triage:
                extra += TRIAGE_WHERE
            rows = db._execute(
                "SELECT c.*, a.flat_number FROM concerns c "
                "LEFT JOIN apartments a ON a.id = c.apartment_id AND a.society_id = c.society_id "
                "WHERE c.society_id=%s" + extra +
                " ORDER BY " + (TRIAGE_ORDER if triage else "c.created_at DESC") + " LIMIT %s OFFSET %s",
                params + [page_size, offset], fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM concerns c "
                "LEFT JOIN apartments a ON a.id = c.apartment_id AND a.society_id = c.society_id "
                "WHERE c.society_id=%s" + extra, params, fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── GATE LOGS ───────────────────────────────────────────────────────
        if entity == "gate_logs":
            rows = db._execute(
                "SELECT * FROM fn_gate_logs_named(%s,%s,CURRENT_DATE) LIMIT %s OFFSET %s",
                (sid, s, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM fn_gate_logs_named(%s,%s,CURRENT_DATE)", (sid, s), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── RECEIPTS ────────────────────────────────────────────────────────
        if entity == "receipts":
            if filters.get("portal_role") in ("apartment", "vendor", "security"):
                eid = None   # own-scope: an entity_id held in the browser must not widen what this portal sees
            p_eid   = eid or apt_id or ven_id or sec_id
            p_etype = (
                "apartment" if apt_id else "vendor" if ven_id else "security" if sec_id else None
            ) if not eid else None

            # Security user_id filter: receipts are tied to users.id (created_by),
            # not security_staff.id. When portal adds `user_id`, query directly.
            sec_uid = filters.get("user_id") if filters.get("security_id") else None

            # Dynamic date filters from caller (e.g., customize_kpi_callbacks, dashboard)
            date_from = filters.get("date_from")
            date_to   = filters.get("date_to")
            month     = filters.get("month")     # 'YYYY-MM'
            year      = filters.get("year")      # 'YYYY' or int
            status    = filters.get("status")    # optional status override

            # Build WHERE clause for date filtering on receipt_date
            date_where = ""
            date_params = []
            if date_from:
                date_where += " AND receipt_date >= %s"
                date_params.append(date_from)
            if date_to:
                date_where += " AND receipt_date <= %s"
                date_params.append(date_to)
            if month:
                # month format: 'YYYY-MM'
                date_where += " AND DATE_TRUNC('month', receipt_date) = %s::DATE"
                date_params.append(f"{month}-01")
            if year:
                date_where += " AND EXTRACT(YEAR FROM receipt_date) = %s"
                date_params.append(int(year))

            # Status filter
            status_where = ""
            if status:
                status_where = " AND status = %s"
                date_params.append(status)
            if filters.get("unreconciled"):
                status_where += " AND reconciled_at IS NULL"

            # Base params for fn_receipts_list
            base_params = [sid, s, p_eid, p_etype]

            if sec_uid and not eid:
                # Security portal: filter by user_id (created_by)
                where = "WHERE user_id = %s" + date_where + status_where
                params = [sec_uid] + date_params

                rows = db._execute(
                    f"SELECT * FROM fn_receipts_list(%s,%s,NULL,NULL) {where} "
                    f"ORDER BY receipt_date DESC LIMIT %s OFFSET %s",
                    [sid, s] + params + [page_size, offset], fetch_all=True,
                ) or []

                cnt = db._execute(
                    f"SELECT COUNT(*) AS n FROM receipts "
                    f"WHERE society_id = %s AND user_id = %s {date_where} {status_where}",
                    [sid, sec_uid] + date_params, fetch_one=True,
                )
                return rows, int((cnt or {}).get("n", len(rows)))

            # Standard path: use fn_receipts_list with entity/type filters
            rows = db._execute(
                f"SELECT * FROM fn_receipts_list(%s,%s,%s,%s) "
                f"WHERE 1=1 {date_where} {status_where} "
                f"ORDER BY receipt_date DESC LIMIT %s OFFSET %s",
                base_params + date_params + [page_size, offset], fetch_all=True,
            ) or []

            cnt = db._execute(
                f"SELECT COUNT(*) AS n FROM fn_receipts_list(%s,NULL,%s,%s) "
                f"WHERE 1=1 {date_where} {status_where}",
                [sid, p_eid, p_etype] + date_params, fetch_one=True,
            )

            # Fallback portal scoping: security users see only their own receipts
            if sec_uid:
                rows = [r for r in rows if r.get("user_id") == sec_uid]
                cnt = {"n": len(rows)}

            return rows, int((cnt or {}).get("n", len(rows)))

        # ── EXPENSES ────────────────────────────────────────────────────────
        if entity == "expenses":
            p_eid   = eid or ven_id or sec_id or apt_id
            p_etype = (
                "vendor" if ven_id else "security" if sec_id else "apartment" if apt_id else None
            ) if not eid else filters.get("entity_role")
            rows = db._execute(
                "SELECT * FROM fn_expenses_list(%s,%s,%s,%s) LIMIT %s OFFSET %s",
                (sid, s, p_eid, p_etype, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM fn_expenses_list(%s,NULL,%s,%s)",
                (sid, p_eid, p_etype), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── CASHBOOK ────────────────────────────────────────────────────────
        if entity == "cashbook":
            p_eid   = eid or apt_id or ven_id or sec_id
            p_etype = (
                "apartment" if apt_id else "vendor" if ven_id else "security" if sec_id else None
            ) if not eid else filters.get("entity_role")
            fy = filters.get("financial_year", _current_fy())
            fy_start, fy_end = _fy_date_range(fy)

            # Month Selector (2026-08): fn_cashbook_month_page returns
            # month_opening_balance / month_closing_balance / total_row_count
            # / is_first_page / is_last_page on every row (see that
            # function's header comment in estatehub.sql), which
            # _shape_cashbook_month_rows() turns into synthetic 'CiH'/'B/F'
            # and 'CiH'/'C/F' row_type rows — same row_type convention
            # render_list_card already uses for the ledger's bf/closing
            # highlighting — bracketing the real transaction rows so B/F and
            # C/F stay visible on whichever page is currently in view.
            # Pagination is internal to the function (page/page_size are
            # real arguments, not an outer LIMIT/OFFSET), and total_row_count
            # from the function is the authoritative count — no separate
            # COUNT(*) query needed here.
            month = filters.get("month")
            if month:
                raw_rows = db._execute(
                    "SELECT * FROM fn_cashbook_month_page(%s,%s,%s,%s,%s,%s,%s)",
                    (sid, fy, month, p_eid, p_etype, page, page_size), fetch_all=True,
                ) or []
                shaped, total = _shape_cashbook_month_rows(raw_rows)
                return shaped, total

            # Fixed (2026-08): this called fn_cashbook_paired_v2, which no
            # longer exists in the schema (superseded by v3 — see SECTION 12
            # in estatehub.sql) — every "Cashbook" list view in every portal
            # was throwing a "function does not exist" DB error. v3 takes the
            # same (society_id, entity_id, entity_role, search, start, end)
            # positional args v2 did, so this is a drop-in rename.
            #
            # v3's own output now brackets the real transaction rows with a
            # synthetic 'CiH'/'B/F' row first and a 'CiH'/'C/F' row last (see
            # that function's header comment) — CiH is the one account whose
            # B/F belongs in the Cashbook itself rather than its own Ledger
            # sheet. Since those synthetic rows sort strictly first/last,
            # this plain external LIMIT/OFFSET naturally shows B/F only on
            # page 1 and C/F only on the last page with no changes needed
            # here — same page-1/last-page placement
            # _shape_cashbook_month_rows() achieves for the Month Selector
            # view below, just achieved inside the SQL function instead.
            rows = db._execute(
                "SELECT * FROM fn_cashbook_paired_v3(%s,%s,%s,%s,%s,%s) LIMIT %s OFFSET %s",
                (sid, p_eid, p_etype, s, fy_start, fy_end, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM fn_cashbook_paired_v3(%s,%s,%s,%s,%s,%s)",
                (sid, p_eid, p_etype, s, fy_start, fy_end), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── RECEIVABLES (read-only, all portals) ─────────────────────────
        if entity == "receivables":
            p_status = filters.get("status")
            # Portal scoping: apartment portal sees only own receivables
            p_eid    = eid or apt_id or ven_id or sec_id
            p_etype  = (
                "apartment" if apt_id else "vendor" if ven_id else "security" if sec_id else None
            ) if not eid else filters.get("entity_role")
            date_from = filters.get("date_from")
            date_to   = filters.get("date_to")
            rows = db._execute(
                "SELECT * FROM fn_receivables_named(%s,%s,%s,%s,%s,%s,%s) LIMIT %s OFFSET %s",
                (sid, s, p_status, p_eid, p_etype, date_from, date_to, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM fn_receivables_named(%s,%s,%s,%s,%s,%s,%s)",
                (sid, s, p_status, p_eid, p_etype, date_from, date_to), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── payables (read-only, all portals) ────────────────────────────
        if entity == "payables":
            p_status = filters.get("status")
            # Portal scoping: without this, a vendor-portal view of
            # "payables" would fall through to p_etype=None below, which
            # (per fn_payables_named) returns ALL society payables
            # unfiltered — including security payroll rows a vendor has no
            # business seeing. Added when vendor was granted a view-only
            # "payables" permission in _PORTAL_PERMS.
            #
            # fn_payables_named now takes a p_entity_id param (matching
            # fn_receivables_named's signature) so this scoping happens at
            # the DB level, before LIMIT/OFFSET — a Python post-filter here
            # would apply AFTER pagination already ran, silently breaking
            # both the page contents and the displayed total count for any
            # security guard or vendor with more than one page of payables.
            p_eid   = ven_id or sec_id
            p_etype = filters.get("role") or (
                "vendor" if ven_id else "security" if sec_id else None
            )
            shift_date_from = filters.get("shift_date_from")
            shift_date_to   = filters.get("shift_date_to")
            rows = db._execute(
                "SELECT * FROM fn_payables_named(%s,%s,%s,%s,%s,%s,%s) LIMIT %s OFFSET %s",
                (sid, s, p_status, p_etype, p_eid, shift_date_from, shift_date_to, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM fn_payables_named(%s,NULL,%s,%s,%s,%s,%s)",
                (sid, p_status, p_etype, p_eid, shift_date_from, shift_date_to), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── ASSETS (admin CRUD + view elsewhere) ─────────────────────────
        if entity in ("assets", "active_assets"):
            disposed = filters.get("disposed", False)
            rows = db._execute(
                "SELECT * FROM fn_asset_list(%s,%s,%s) LIMIT %s OFFSET %s",
                (sid, s, disposed, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM fn_asset_list(%s,%s,%s)", (sid, s, disposed), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── ACCOUNTS ────────────────────────────────────────────────────────
        if entity == "accounts":
            # Same fn_accounts_list -> fn_accounts_hierarchy switch as
            # _build_list_sql above, same reasoning — see that branch's
            # comment. No LIMIT/OFFSET/search here either: the TreeView
            # always renders every account so the hierarchy is complete,
            # with `s` (the search box) applied client-side by the tree
            # renderer instead of narrowing the SQL result, since a
            # SQL-side search would silently drop a matched child's
            # ancestor chain and break the nesting.
            rows = db._execute(
                "SELECT * FROM fn_accounts_hierarchy(%s, NULL)",
                (sid,), fetch_all=True,
            ) or []
            return rows, len(rows)

        # ── LEDGER ─────────────────────────────────────────────────────────
        if entity == "ledger":
            p_account_id = filters.get("account_id")
            if not p_account_id:
                raise ValueError("ledger requires account_id")
            fy = filters.get("financial_year", _current_fy())
            rows = db._execute(
                "SELECT * FROM fn_account_ledger_fy(%s,%s,%s) ORDER BY row_date, particulars",
                (sid, p_account_id, fy),
                fetch_all=True,
            ) or []
            return rows, len(rows)

        # ── LEDGER INDEX ────────────────────────────────────────────────────
        if entity == "ledger_index":
            fy = filters.get("financial_year", _current_fy())
            rows = db._execute(
                "SELECT * FROM fn_fy_closing_report(%s,%s) ORDER BY sort_path",
                (sid, fy),
                fetch_all=True,
            ) or []
            return rows, len(rows)

        # ── SOCIETIES ───────────────────────────────────────────────────────
        if entity == "societies":
            sid = _sid(filters)
            if sid:
                # Non-master (admin): scoped to the caller's own society only.
                rows = db._execute(
                    "SELECT * FROM fn_societies_list(%s) WHERE id=%s LIMIT %s OFFSET %s",
                    (s, sid, page_size, offset), fetch_all=True,
                ) or []
                cnt = db._execute(
                    "SELECT COUNT(*) AS n FROM societies WHERE id=%s", (sid,), fetch_one=True
                )
                return rows, int((cnt or {}).get("n", len(rows)))
            rows = db._execute(
                "SELECT * FROM fn_societies_list(%s) LIMIT %s OFFSET %s",
                (s, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute("SELECT COUNT(*) AS n FROM societies", (), fetch_one=True)
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── MASTER SOCIETIES ────────────────────────────────────────────────
        if entity == "master_societies":
            sid = _sid(filters)
            base_query = """
                SELECT 
                    s.id, s.name, s.address, s.PAN_number, s.registration_number, 
                    s.plan, s.plan_validity, 
                    COUNT(a.id) AS apartment_count
                FROM societies s
                LEFT JOIN apartments a ON a.society_id = s.id
            """
            if sid:
                rows = db._execute(
                    base_query + " WHERE s.id=%s GROUP BY s.id LIMIT %s OFFSET %s",
                    (sid, page_size, offset), fetch_all=True,
                ) or []
                cnt = db._execute("SELECT COUNT(*) AS n FROM societies WHERE id=%s", (sid,), fetch_one=True)
                return rows, int((cnt or {}).get("n", len(rows)))
            
            rows = db._execute(
                base_query + " GROUP BY s.id ORDER BY s.id DESC LIMIT %s OFFSET %s",
                (page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute("SELECT COUNT(*) AS n FROM societies", (), fetch_one=True)
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── APT_CHARGES ─────────────────────────────────────────────────────
        if entity == "apt_charges":
            rows = db._execute(
                "SELECT * FROM fn_apt_charges_list(%s,%s) LIMIT %s OFFSET %s",
                (sid, apt_id, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM apt_charges_fines_basis WHERE society_id=%s AND apt_status=TRUE",
                (sid,), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── VEN_CHARGES ─────────────────────────────────────────────────────
        if entity == "ven_charges":
            rows = db._execute(
                "SELECT * FROM fn_ven_charges_list(%s,%s) LIMIT %s OFFSET %s",
                (sid, ven_id, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM ven_charges_fines_basis WHERE society_id=%s AND ven_status=TRUE",
                (sid,), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))
         # ── receipts alias ─────────────────────────────────────────
        if entity == "receipts":
            entity = "receipts"   # redirect to existing branch below
            # fall through — Python won't re-evaluate elif, so call directly:
            p_eid   = eid or apt_id or ven_id or sec_id
            p_etype = (
                "apartment" if apt_id else "vendor" if ven_id else "security" if sec_id else None
            ) if not eid else None
            p_status = filters.get("status")
            if p_status:
                # fn_receipts_list has no status parameter — filter/paginate
                # here (e.g. kpi_receipts_pending → status='pending').
                all_rows = db._execute(
                    "SELECT * FROM fn_receipts_list(%s,%s,%s,%s)",
                    (sid, s, p_eid, p_etype), fetch_all=True,
                ) or []
                status_rows = [r for r in all_rows if r.get("status") == p_status]
                total = len(status_rows)
                return status_rows[offset: offset + page_size], total

            rows = db._execute(
                "SELECT * FROM fn_receipts_list(%s,%s,%s,%s) LIMIT %s OFFSET %s",
                (sid, s, p_eid, p_etype, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM fn_receipts_list(%s,NULL,%s,%s)",
                (sid, p_eid, p_etype), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))
 
        # ── expenses alias ─────────────────────────────────────────
        if entity == "expenses":
            p_eid   = eid or ven_id or sec_id or apt_id
            p_etype = (
                "vendor"   if ven_id and not eid else
                "security" if sec_id and not eid else
                "apartment" if apt_id and not eid else None
            )
            rows = db._execute(
                "SELECT * FROM fn_expenses_list(%s,%s,%s,%s) LIMIT %s OFFSET %s",
                (sid, s, p_eid, p_etype, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM fn_expenses_list(%s,NULL,%s,%s)",
                (sid, p_eid, p_etype), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))
 
        # ── ATTENDANCE ─────────────────────────────────────────────────
        if entity == "attendance":
            extra_sql, extra_params = _attendance_where(filters, sec_id)

            rows = db._execute(
                "SELECT g.*, COALESCE(s.name, u.name, '') AS entity_name "
                "FROM gate_access g "
                "LEFT JOIN security_staff s ON s.id=g.entity_id AND g.role='SEC' "
                "LEFT JOIN users u ON u.id=g.entity_id AND g.role IN ('ACC','SPV','STF') "
                "WHERE g.society_id=%s AND g.role IN ('SEC','ACC','SPV','STF')" + extra_sql +
                " ORDER BY g.time_in DESC LIMIT %s OFFSET %s",
                [sid] + extra_params + [page_size, offset], fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM gate_access g "
                "WHERE g.society_id=%s AND g.role IN ('SEC','ACC','SPV','STF')" + extra_sql,
                [sid] + extra_params, fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── SECURITY ROSTER (duty/shift assignment) ─────────────────────
        if entity == "security_roster":
            extra_sql, extra_params = "", []
            if sec_id:
                extra_sql = " AND sr.security_id=%s"
                extra_params.append(sec_id)
            rows = db._execute(
                "SELECT sr.*, "
                "COALESCE(ss.name,'Unknown') AS security_name, "
                "COALESCE(au.email,'') AS assigned_by_name "
                "FROM security_roster sr "
                "JOIN security_staff ss ON ss.id=sr.security_id "
                "LEFT JOIN users au ON au.id=sr.assigned_by "
                "WHERE sr.society_id=%s" + extra_sql +
                " ORDER BY sr.roster_date DESC, sr.id DESC LIMIT %s OFFSET %s",
                [sid] + extra_params + [page_size, offset], fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM security_roster sr "
                "WHERE sr.society_id=%s" + extra_sql,
                [sid] + extra_params, fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── TEAM LOGINS / COMMITTEE BEARERS / REGISTERS (see curated.py) ────
        if entity in _cur.TEAM_ENTITIES:
            return _cur.list_team(_cur.TEAM_ENTITIES[entity][0], sid, s, page_size, offset)
        if entity == "committee_bearers":
            return _cur.list_bearers(sid, s, page_size, offset)
        if entity in _cur.REGISTERS:
            return _cur.list_register(entity, sid, s, page_size, offset)
        if entity == "todo_tasks":
            # per signed-in user, resolved from the server session (never from a filter held in the browser)
            from app.security.audit_context import get_current_user_id as _uid
            return _cur.list_todo_tasks(sid, _uid(), s, page_size, offset)

        # ── CHANNELS (School Bus / Taxi / Visitor alert channels) ───────
        # Was previously unhandled here (fell through to `return [],0`
        # below) despite being fully declared in the drilldown registry
        # (PK_MAP/ENTITY_MAP + 5 KPI mappings), so every Channels KPI card
        # (Total/Active/Pending/Pending Bus/Pending Taxi) silently drilled
        # into an empty list. Same bug class as the previously-fixed
        # kpi_presumed_visitor.
        #
        # "state": "pending" here means "has a live pending alert_events
        # row" (matches the kpi_channels_pending* SQL), not a column on
        # alert_channels itself — resolved via EXISTS rather than a JOIN
        # so a channel with >1 pending event doesn't get listed twice.
        if entity == "channels":
            p_active = filters.get("active")
            p_state  = filters.get("state")
            p_ctype  = filters.get("channel_type")

            where, params = ["ac.society_id=%s"], [sid]

            if p_active is True:
                where.append("ac.active = TRUE")

            if p_state == "pending":
                where.append(
                    "EXISTS (SELECT 1 FROM alert_events pe WHERE pe.channel_id=ac.id "
                    "AND pe.state IN ('pending','calling') AND (pe.expires_at IS NULL OR pe.expires_at > NOW()))"
                )
                if p_ctype:
                    where.append("ac.channel_type = %s")
                    params.append(p_ctype)

            if s:
                where.append("(ac.name ILIKE %s OR ac.identifier ILIKE %s)")
                params += [f"%{s}%", f"%{s}%"]

            where_sql = " AND ".join(where)
            rows = db._execute(
                "SELECT ac.*, "
                "  COALESCE(apt.flat_number,'') AS flat_number, "
                "  COALESCE(apt.owner_name,'') AS owner_name, "
                "  COALESCE(apt.mobile,'') AS owner_mobile, "
                "  (SELECT COUNT(*) FROM alert_subscriptions sub WHERE sub.channel_id=ac.id) AS subscriber_count, "
                "  (SELECT COUNT(*) FROM alert_events pe2 WHERE pe2.channel_id=ac.id AND pe2.state IN ('pending','calling') "
                "     AND (pe2.expires_at IS NULL OR pe2.expires_at > NOW())) AS pending_count "
                "FROM alert_channels ac "
                "LEFT JOIN apartments apt ON apt.id = ac.apartment_id "
                "WHERE " + where_sql +
                " ORDER BY ac.active DESC, ac.created_at DESC LIMIT %s OFFSET %s",
                params + [page_size, offset], fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM alert_channels ac WHERE " + where_sql,
                params, fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── COMPLIANCE SETTINGS (1 per society) ─────────────────────────
        if entity == "compliance_settings":
            rows = db._execute(
                "SELECT * FROM society_compliance_settings WHERE society_id=%s LIMIT %s OFFSET %s",
                (sid, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM society_compliance_settings WHERE society_id=%s",
                (sid,), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── TDS RATES ──────────────────────────────────────────────────────────
        if entity == "tds_rates":
            rows = db._execute(
                "SELECT * FROM tds_section_rates WHERE society_id=%s ORDER BY section LIMIT %s OFFSET %s",
                (sid, page_size, offset), fetch_all=True,
            ) or []
            cnt = db._execute(
                "SELECT COUNT(*) AS n FROM tds_section_rates WHERE society_id=%s",
                (sid,), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── PATROL LOCATIONS ────────────────────────────────────────────────
        if entity == "patrol_locations":
            if s:
                rows = db._execute(
                    "SELECT * FROM patrol_locations WHERE society_id=%s AND location_name ILIKE %s ORDER BY location_name LIMIT %s OFFSET %s",
                    (sid, f"%{s}%", page_size, offset), fetch_all=True,
                ) or []
                cnt = db._execute(
                    "SELECT COUNT(*) AS n FROM patrol_locations WHERE society_id=%s AND location_name ILIKE %s",
                    (sid, f"%{s}%"), fetch_one=True,
                )
            else:
                rows = db._execute(
                    "SELECT * FROM patrol_locations WHERE society_id=%s ORDER BY location_name LIMIT %s OFFSET %s",
                    (sid, page_size, offset), fetch_all=True,
                ) or []
                cnt = db._execute(
                    "SELECT COUNT(*) AS n FROM patrol_locations WHERE society_id=%s",
                    (sid,), fetch_one=True,
                )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── PATROL SCANS ──────────────────────────────────────────────────────
        if entity == "patrol_scans":
            sec_uid = filters.get("security_user_id") or filters.get("user_id")
            date_from = filters.get("date_from")
            date_to   = filters.get("date_to")
            status    = filters.get("status")

            where, params = "", [sid]
            if sec_uid:
                where += " AND ps.security_user_id = %s"
                params.append(sec_uid)
            if date_from:
                where += " AND ps.scanned_at >= %s"
                params.append(date_from)
            if date_to:
                where += " AND ps.scanned_at <= %s"
                params.append(date_to)
            if s:
                where += " AND pl.location_name ILIKE %s"
                params.append(f"%{s}%")

            rows = db._execute(
                f"""SELECT ps.id, ps.scanned_at, pl.location_name, u.name AS guard_name,
                          u.id AS guard_code, ps.notes
                     FROM patrol_scans ps
                     JOIN patrol_locations pl ON ps.location_id = pl.id
                     JOIN users u ON ps.security_user_id = u.id
                     WHERE ps.society_id = %s {where}
                     ORDER BY ps.scanned_at DESC LIMIT %s OFFSET %s""",
                tuple(params + [page_size, offset]), fetch_all=True,
            ) or []
            cnt = db._execute(
                f"""SELECT COUNT(*) AS n FROM patrol_scans ps
                   JOIN patrol_locations pl ON ps.location_id = pl.id
                   JOIN users u ON ps.security_user_id = u.id
                   WHERE ps.society_id = %s {where}""",
                tuple(params), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── PATROL TASKS ──────────────────────────────────────────────────────
        if entity == "patrol_tasks":
            sec_uid = filters.get("security_user_id") or filters.get("user_id")
            date_from = filters.get("date_from")
            date_to   = filters.get("date_to")
            status    = filters.get("status")

            where, params = "", [sid]
            if sec_uid:
                where += " AND pt.security_user_id = %s"
                params.append(sec_uid)
            if date_from:
                where += " AND pt.assigned_at >= %s"
                params.append(date_from)
            if date_to:
                where += " AND pt.assigned_at <= %s"
                params.append(date_to)
            if status:
                where += " AND pt.status = %s"
                params.append(status)
            if s:
                where += " AND pl.location_name ILIKE %s"
                params.append(f"%{s}%")

            rows = db._execute(
                f"""SELECT pt.id, pt.assigned_at, pt.expires_at, pt.status,
                          pl.location_name, u.name AS guard_name, u.id AS guard_code,
                          ps.scanned_at AS completed_at
                     FROM patrol_tasks pt
                     JOIN patrol_locations pl ON pt.location_id = pl.id
                     JOIN users u ON pt.security_user_id = u.id
                     LEFT JOIN patrol_scans ps
                       ON ps.security_user_id = pt.security_user_id
                       AND ps.location_id = pt.location_id
                       AND ps.scanned_at BETWEEN pt.assigned_at AND pt.expires_at
                     WHERE pt.society_id = %s {where}
                     ORDER BY pt.assigned_at DESC LIMIT %s OFFSET %s""",
                tuple(params + [page_size, offset]), fetch_all=True,
            ) or []
            cnt = db._execute(
                f"""SELECT COUNT(*) AS n FROM patrol_tasks pt
                   JOIN patrol_locations pl ON pt.location_id = pl.id
                   JOIN users u ON pt.security_user_id = u.id
                   WHERE pt.society_id = %s {where}""",
                tuple(params), fetch_one=True,
            )
            return rows, int((cnt or {}).get("n", len(rows)))

        # ── APARTMENT USERS ───────────────────────────────────────────────────
        if entity == "apartment_users":
            extra_sql, extra_params = "", []
            if apt_id:
                extra_sql = " AND apartment_id=%s"
                extra_params.append(apt_id)
            if s:
                rows = db._execute(
                    "SELECT * FROM vw_apartment_users WHERE society_id=%s" + extra_sql +
                    " AND (name ILIKE %s OR email ILIKE %s)"
                    " ORDER BY created_at DESC LIMIT %s OFFSET %s",
                    tuple([sid] + extra_params + [f"%{s}%", f"%{s}%", page_size, offset]), fetch_all=True,
                ) or []
                cnt = db._execute(
                    "SELECT COUNT(*) AS n FROM vw_apartment_users WHERE society_id=%s" + extra_sql +
                    " AND (name ILIKE %s OR email ILIKE %s)",
                    tuple([sid] + extra_params + [f"%{s}%", f"%{s}%"]), fetch_one=True,
                )
            else:
                rows = db._execute(
                    "SELECT * FROM vw_apartment_users WHERE society_id=%s" + extra_sql +
                    " ORDER BY created_at DESC LIMIT %s OFFSET %s",
                    tuple([sid] + extra_params + [page_size, offset]), fetch_all=True,
                ) or []
                cnt = db._execute(
                    "SELECT COUNT(*) AS n FROM vw_apartment_users WHERE society_id=%s" + extra_sql,
                    tuple([sid] + extra_params), fetch_one=True,
                )
            return rows, int((cnt or {}).get("n", len(rows)))

        return [], 0

    except Exception as e:  # noqa: BLE001
        print(f"❌ load_list({entity}): {e}")
        return [], 0


# ════════════════════════════════════════════════════════════════════════════
# LOAD PROFILE
# ════════════════════════════════════════════════════════════════════════════

def _current_uid():
    from app.security.audit_context import get_current_user_id
    return get_current_user_id()


def load_profile(entity_singular: str, pk, society_id=None, user_id=None) -> dict | None:
    try:
        # ── APARTMENT ───────────────────────────────────────────────────
        if entity_singular == "apartment":
            try:
                r = db._execute(
                    "SELECT a.*, u.email, d.pending_dues, d.overdue_dues, d.gate_pass, d.noc_eligible "
                    "FROM apartments a "
                    "JOIN v_apartment_dues d ON d.apartment_id=a.id "
                    "LEFT JOIN users u ON u.linked_id=a.id AND u.role='apartment' "
                    "WHERE a.id=%s AND a.society_id=%s",
                    (pk, society_id), fetch_one=True,
                )
            except Exception:  # noqa: BLE001
                r = db._execute(
                    "SELECT a.*, u.email, 0 AS pending_dues, 0 AS overdue_dues, "
                    "FALSE AS gate_pass, FALSE AS noc_eligible "
                    "FROM apartments a "
                    "LEFT JOIN users u ON u.linked_id=a.id AND u.role='apartment' "
                    "WHERE a.id=%s AND a.society_id=%s",
                    (pk, society_id), fetch_one=True,
                )
            return dict(r) if r else None
 
        # ── VENDOR ─────────────────────────────────────────────────────
        # pk here is vendors.id (matches fn_vendors_list.id, receivables/
        # payables/receipts/expenses.entity_id for role='vendor'). The
        # linked login's users.id is exposed separately as `user_id` for
        # the handful of places that need the login identity specifically
        # (QR encoding, vendor_passes.user_id).
        if entity_singular == "vendor":
            try:
                r = db._execute(
                    "SELECT v.id, u.id AS user_id, u.email, v.society_id, "
                    "  v.id AS vendor_id, v.name, v.service_type, v.mobile, "
                    "  v.active, v.logo, v.license, v.photo, v.service_description, v.created_at, "
                    "  v.pan_number, v.gstin, "
                    "  vp.pass_expiry, vp.gate_pass "
                    "FROM vendors v "
                    "LEFT JOIN users u ON u.linked_id=v.id AND u.role='vendor' "
                    "LEFT JOIN v_vendor_pass_status vp ON vp.user_id=u.id "
                    "WHERE v.id=%s AND v.society_id=%s",
                    (pk, society_id), fetch_one=True,
                )
            except Exception:  # noqa: BLE001
                r = db._execute(
                    "SELECT v.id, u.id AS user_id, u.email, v.society_id, "
                    "  v.id AS vendor_id, v.name, v.service_type, v.mobile, "
                    "  v.active, v.logo, v.license, v.photo, v.created_at, "
                    "  v.pan_number, v.gstin, "
                    "  NULL AS pass_expiry, FALSE AS gate_pass "
                    "FROM vendors v "
                    "LEFT JOIN users u ON u.linked_id=v.id AND u.role='vendor' "
                    "WHERE v.id=%s AND v.society_id=%s",
                    (pk, society_id), fetch_one=True,
                )
            return dict(r) if r else None
 
        # ── SECURITY ───────────────────────────────────────────────────
        # pk here is security_staff.id, same reasoning as vendor above.
        if entity_singular == "security":
            try:
                r = db._execute(
                    "SELECT s.id, u.id AS user_id, u.email, s.society_id, "
                    "  s.id AS staff_id, s.name, s.mobile, s.shift, "
                    "  s.active, s.joining_date, s.salary_per_shift, "
                    "  s.photo, s.id_proof, s.created_at, "
                    "  vs.shift_count, vs.gate_pass "
                    "FROM security_staff s "
                    "LEFT JOIN users u ON u.linked_id=s.id AND u.role='security' "
                    "LEFT JOIN v_security_status vs ON vs.user_id=u.id "
                    "WHERE s.id=%s AND s.society_id=%s",
                    (pk, society_id), fetch_one=True,
                )
            except Exception:  # noqa: BLE001
                r = db._execute(
                    "SELECT s.id, u.id AS user_id, u.email, s.society_id, "
                    "  s.id AS staff_id, s.name, s.mobile, s.shift, "
                    "  s.active, s.joining_date, s.salary_per_shift, "
                    "  s.photo, s.id_proof, s.created_at, "
                    "  0 AS shift_count, FALSE AS gate_pass "
                    "FROM security_staff s "
                    "LEFT JOIN users u ON u.linked_id=s.id AND u.role='security' "
                    "WHERE s.id=%s AND s.society_id=%s",
                    (pk, society_id), fetch_one=True,
                )
            return dict(r) if r else None

        # ── EVENT ─────────────────────────────────────────────────────────────
        if entity_singular == "event":
            r = db._execute("SELECT * FROM fn_event_profile(%s)", (pk,), fetch_one=True)
            return dict(r) if r else None

        # ── POLL ───────────────────────────────────────────────────────────────
        if entity_singular == "poll":
            # NOTE (fixed 2026-08): fn_get_poll_detail previously took no
            # p_society_id, so any pk could be loaded regardless of
            # society (same IDOR class as fn_concern_profile, fixed
            # separately). It also used to be called with `user_id or
            # society_id` collapsed into one positional slot, so a falsy
            # user_id silently substituted society_id as the "user" whose
            # vote to check.
            r = db._execute(
                "SELECT * FROM fn_get_poll_detail(%s, %s, %s) d WHERE fn_poll_visible_to(d.id, %s)",
                (pk, user_id, society_id, user_id or _current_uid()), fetch_one=True
            )
            return dict(r) if r else None

        # ── CONCERN ──────────────────────────────────────────────────────────
        if entity_singular == "concern":
            # NOTE (fixed 2026-08): fn_concern_profile previously took only
            # p_concern_id with no tenant check — any pk could be loaded
            # regardless of society.
            r = db._execute(
                "SELECT * FROM fn_concern_profile(%s, %s)", (pk, society_id), fetch_one=True
            )
            profile = dict(r) if r else None
            if profile and pk:
                sc_extra, sc_params = _session_team_scope()
                if sc_extra and not db._execute(
                    "SELECT 1 FROM concerns c WHERE c.id=%s AND c.society_id=%s" + sc_extra,
                    tuple([pk, society_id] + sc_params), fetch_one=True,
                ):
                    return None          # not theirs: indistinguishable from a missing concern
                assigns = db._execute(
                    "SELECT * FROM fn_concern_assignments(%s)", (pk,), fetch_all=True
                ) or []
                profile["_assignments"] = assigns
                try:
                    from app.services.concern_resolution import list_notes
                    profile["_resolution_notes"] = list_notes(int(pk), society_id)
                except Exception:  # noqa: BLE001 - table absent before the upgrade script has run
                    profile["_resolution_notes"] = []
            return profile

        # ── SOCIETY / MASTER SOCIETY ─────────────────────────────────────────
        if entity_singular in ("society", "master_society"):
            r = db._execute("SELECT * FROM fn_society_profile(%s)", (pk,), fetch_one=True)
            return dict(r) if r else None

        # ── COMPLIANCE SETTING ─────────────────────────────────────────────
        if entity_singular == "compliance_setting":
            r = db._execute(
                "SELECT * FROM society_compliance_settings WHERE id=%s AND society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            return dict(r) if r else None

        # ── ACCOUNT ──────────────────────────────────────────────────────────
        if entity_singular == "account":
            # NOTE (fixed 2026-08): fn_account_profile previously took only
            # p_account_id with no tenant check — any pk could be loaded
            # regardless of society, same IDOR class as fn_concern_profile /
            # fn_get_poll_detail.
            r = db._execute(
                "SELECT * FROM fn_account_profile(%s, %s)", (pk, society_id), fetch_one=True
            )
            return dict(r) if r else None

        # ── GATE LOG ─────────────────────────────────────────────────────────
        if entity_singular == "gate_log":
            r = db._execute(
                "SELECT * FROM fn_gate_logs_named(%s,NULL,NULL) WHERE id=%s",
                (society_id, pk), fetch_one=True,
            )
            if not r:
                r = db._execute(
                    "SELECT * FROM gate_access WHERE id=%s AND society_id=%s",
                    (pk, society_id), fetch_one=True,
                )
            return dict(r) if r else None

        # ── RECEIPT ──────────────────────────────────────────────────────────
        if entity_singular == "receipt":
            r = db._execute(
                "SELECT r.*, COALESCE(a.name,'') AS account_name, "
                "  COALESCE(a.tab_name,'') AS account_group, "
                "  CASE WHEN r.role='apartment' "
                "    THEN ap.flat_number||' — '||COALESCE(ap.owner_name,'') "
                "    WHEN r.role='vendor' THEN v.name "
                "    WHEN r.role='security' THEN s.name "
                "    ELSE 'Other' END AS entity_name "
                "FROM receipts r "
                "LEFT JOIN accounts a ON a.id=r.acc_id AND a.society_id=r.society_id "
                "LEFT JOIN apartments ap ON ap.id=r.entity_id AND r.role='apartment' "
                "LEFT JOIN vendors v ON v.id=r.entity_id AND r.role='vendor' "
                "LEFT JOIN security_staff s ON s.id=r.entity_id AND r.role='security' "
                "WHERE r.id=%s AND r.society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            return dict(r) if r else None

        # ── EXPENSE ──────────────────────────────────────────────────────────
        if entity_singular == "expense":
            r = db._execute(
                "SELECT e.*, COALESCE(a.name,'') AS account_name, "
                "  COALESCE(a.tab_name,'') AS account_group, "
                "  CASE WHEN e.role='vendor' THEN v.name "
                "    WHEN e.role='security' THEN s.name "
                "    WHEN e.role='assets' "
                "      THEN COALESCE(ar.asset_name,'Asset #'||e.entity_id::TEXT) "
                "    ELSE 'Other' END AS entity_name "
                "FROM expenses e "
                "LEFT JOIN accounts a ON a.id=e.acc_id AND a.society_id=e.society_id "
                "LEFT JOIN vendors v ON v.id=e.entity_id AND e.role='vendor' "
                "LEFT JOIN security_staff s ON s.id=e.entity_id AND e.role='security' "
                "LEFT JOIN assets ar ON ar.id=e.entity_id AND e.role='assets' "
                "WHERE e.id=%s AND e.society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            return dict(r) if r else None

        # ── RECEIVABLE (read-only profile) ───────────────────────────────────
        if entity_singular == "receivable":
            r = db._execute(
                "SELECT * FROM fn_receivables_named(%s,NULL,NULL,NULL,NULL,NULL,NULL) WHERE id=%s",
                (society_id, pk), fetch_one=True,
            )
            if not r:
                r = db._execute(
                    "SELECT r.*, COALESCE(a.name,'') AS account_name "
                    "FROM receivables r LEFT JOIN accounts a ON a.id=r.acc_id AND a.society_id=r.society_id "
                    "WHERE r.id=%s AND r.society_id=%s",
                    (pk, society_id), fetch_one=True,
                )
            return dict(r) if r else None

        # ── PAYMENT (read-only profile) ──────────────────────────────────────
        if entity_singular == "payment":
            r = db._execute(
                "SELECT * FROM fn_payables_named(%s,NULL,NULL,NULL,NULL,NULL,NULL) WHERE id=%s",
                (society_id, pk), fetch_one=True,
            )
            if not r:
                r = db._execute(
                    "SELECT p.*, COALESCE(a.name,'') AS account_name "
                    "FROM payables p LEFT JOIN accounts a ON a.id=p.acc_id AND a.society_id=p.society_id "
                    "WHERE p.id=%s AND p.society_id=%s",
                    (pk, society_id), fetch_one=True,
                )
            return dict(r) if r else None

        # ── VENDOR PASS (profile opened after Sell/Buy Pass) ────────────────
        if entity_singular == "vendor_pass":
            r = db._execute(
                "SELECT vp.*, u.linked_id AS vendor_id "
                "FROM vendor_passes vp "
                "JOIN users u ON u.id = vp.user_id "
                "WHERE vp.id=%s AND vp.society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            return dict(r) if r else None

        # ── EVENT TICKET (profile opened after Sell/Buy Event) ───────────────
        # pk = event_tickets.id for Sell/Buy flow; falls through to the
        # event_ticket_items lookup below when the pk belongs to the items
        # table (list→profile click / gate QR scan).
        if entity_singular == "event_ticket":
            r = db._execute(
                "SELECT et.*, e.title AS event_title, e.event_date, e.event_time, e.venue "
                "FROM event_tickets et "
                "JOIN events e ON e.id = et.event_id "
                "WHERE et.id=%s AND et.society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            if r:
                return dict(r)

        # ── ASSET (admin CRUD + view) ─────────────────────────────────────────
        if entity_singular == "asset":
            r = db._execute(
                "SELECT ar.*, COALESCE(a.name,'') AS account_name, "
                "  COALESCE(a.tab_name,'') AS account_group, "
                "  COALESCE(a.depreciation_percent, ar.depreciation_rate, 100) AS dep_rate, "
                "  GREATEST(ar.purchase_value - COALESCE(ar.accumulated_depreciation, 0), 0) "
                "    AS book_value "
                "FROM assets ar "
                "LEFT JOIN accounts a ON a.id=ar.acc_id AND a.society_id=ar.society_id "
                "WHERE ar.id=%s AND ar.society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            return dict(r) if r else None

        # ── APT CHARGE ────────────────────────────────────────────────────────
        if entity_singular == "apt_charge":
            r = db._execute(
                "SELECT * FROM fn_apt_charges_list(%s, NULL) WHERE id=%s",
                (society_id, pk), fetch_one=True,
            )
            if not r:
                r = db._execute(
                    "SELECT acf.*, COALESCE(a.flat_number,'ALL') AS flat_number "
                    "FROM apt_charges_fines_basis acf "
                    "LEFT JOIN apartments a ON a.id=acf.apt_id "
                    "WHERE acf.id=%s AND acf.society_id=%s",
                    (pk, society_id), fetch_one=True,
                )
            return dict(r) if r else None

        # ── VEN CHARGE ────────────────────────────────────────────────────────
        if entity_singular == "ven_charge":
            r = db._execute(
                "SELECT * FROM fn_ven_charges_list(%s, NULL) WHERE id=%s",
                (society_id, pk), fetch_one=True,
            )
            if not r:
                r = db._execute(
                    "SELECT vcf.*, COALESCE(v.name,'ALL') AS vendor_name "
                    "FROM ven_charges_fines_basis vcf "
                    "LEFT JOIN vendors v ON v.id=vcf.ven_id "
                    "WHERE vcf.id=%s AND vcf.society_id=%s",
                    (pk, society_id), fetch_one=True,
                )
            return dict(r) if r else None

        # ── SECURITY ROSTER ──────────────────────────────────────────────
        if entity_singular == "security_roster":
            r = db._execute(
                "SELECT sr.*, "
                "COALESCE(ss.name,'Unknown') AS security_name, "
                "COALESCE(au.email,'') AS assigned_by_name "
                "FROM security_roster sr "
                "JOIN security_staff ss ON ss.id=sr.security_id "
                "LEFT JOIN users au ON au.id=sr.assigned_by "
                "WHERE sr.id=%s AND sr.society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            return dict(r) if r else None

        # ── VISITOR ─────────────────────────────────────────────────────
        # pk = visitors.id (matches the -VST-<id> QR payload). Joins the
        # host apartment + owning user so the profile shows flat number,
        # owner name and phone — the same columns the gate alert cards use.
        if entity_singular == "visitor":
            r = db._execute(
                "SELECT v.*, "
                "  COALESCE(a.flat_number,'') AS flat_number, "
                "  COALESCE(u.name,'') AS owner_name, "
                "  COALESCE(a.mobile,'') AS owner_phone "
                "FROM visitors v "
                "LEFT JOIN apartments a ON a.id=v.apartment_id "
                "LEFT JOIN users u ON u.linked_id=a.id AND u.role='apartment' "
                "  AND COALESCE(u.user_type,'owner')='owner' "
                "WHERE v.id=%s AND v.society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            return dict(r) if r else None

        # ── EVENT TICKET ITEM ───────────────────────────────────────────
        # pk = event_ticket_items.id (list rows and the -EVT-<id> QR). The booking is "event_ticket"
        # (event_tickets.id): the two id sequences overlap, so they are separate entities.
        # user_id is the buyer; _owner_may_see_profile() checks it for own-scope portals.
        if entity_singular == "event_ticket_item":
            r = db._execute(
                "SELECT eti.*, et.user_id, "
                "  e.title AS event_title, e.event_date, e.event_time, e.venue, "
                "  et.booking_reference, et.quantity_adult, et.quantity_child, et.amount AS booking_amount "
                "FROM event_ticket_items eti "
                "JOIN event_tickets et ON et.id=eti.event_ticket_id "
                "JOIN events e ON e.id=et.event_id "
                "WHERE eti.id=%s AND eti.society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            return dict(r) if r else None

        # ── PATROL LOCATION ─────────────────────────────────────────────
        # pk = patrol_locations.id (matches the -PTL-<id> QR payload).
        # Recent scan history is fetched via fn_patrol_scan_history if present,
        # otherwise the raw row is returned.
        if entity_singular == "patrol_location":
            r = db._execute(
                "SELECT * FROM patrol_locations WHERE id=%s AND society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            return dict(r) if r else None

        # ── CHANNEL ────────────────────────────────────────────────────
        # pk = alert_channels.id. Companion to the "channels" load_list
        # branch above — same reasoning (registered in the drilldown
        # registry, never wired up here).
        if entity_singular == "channel":
            apartment_id = None
            if user_id:
                user_row = db._execute(
                    "SELECT linked_id FROM users WHERE id=%s AND role='apartment'",
                    (user_id,), fetch_one=True,
                )
                apartment_id = user_row.get("linked_id") if user_row else None

            r = db._execute(
                "SELECT ac.*, "
                "  COALESCE(apt.flat_number,'') AS flat_number, "
                "  COALESCE(apt.owner_name,'') AS owner_name, "
                "  COALESCE(apt.mobile,'') AS owner_mobile, "
                "  (SELECT COUNT(*) FROM alert_subscriptions sub WHERE sub.channel_id=ac.id) AS subscriber_count, "
                "  (SELECT COUNT(*) FROM alert_events pe WHERE pe.channel_id=ac.id AND pe.state IN ('pending','calling') "
                "     AND (pe.expires_at IS NULL OR pe.expires_at > NOW())) AS pending_count, "
                "  (CASE WHEN sub_me.id IS NOT NULL THEN TRUE ELSE FALSE END) AS is_subscribed "
                "FROM alert_channels ac "
                "LEFT JOIN apartments apt ON apt.id = ac.apartment_id "
                "LEFT JOIN alert_subscriptions sub_me ON sub_me.channel_id = ac.id AND sub_me.apartment_id = %s "
                "WHERE ac.id=%s AND ac.society_id=%s",
                (apartment_id, pk, society_id), fetch_one=True,
            )
            profile = dict(r) if r else None
            if profile and pk:
                subscribers = db._execute(
                    "SELECT sub.*, COALESCE(apt.flat_number,'') AS flat_number, "
                    "  COALESCE(apt.owner_name,'') AS owner_name "
                    "FROM alert_subscriptions sub "
                    "LEFT JOIN apartments apt ON apt.id = sub.apartment_id "
                    "WHERE sub.channel_id=%s "
                    "ORDER BY apt.flat_number",
                    (pk,), fetch_all=True,
                ) or []
                profile["_subscribers"] = subscribers
                alert_events = db._execute(
                    "SELECT ae.*, COALESCE(v.name,'') AS visitor_name "
                    "FROM alert_events ae "
                    "LEFT JOIN visitors v ON v.id = ae.visitor_id "
                    "WHERE ae.channel_id=%s AND ae.society_id=%s "
                    "ORDER BY ae.triggered_at DESC LIMIT 20",
                    (pk, society_id), fetch_all=True,
                ) or []
                profile["_alert_events"] = alert_events
            return profile

        # ── TDS RATE ───────────────────────────────────────────────────────────
        if entity_singular == "tds_rate":
            r = db._execute(
                "SELECT * FROM tds_section_rates WHERE id=%s AND society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            return dict(r) if r else None

        # ── APARTMENT USER ─────────────────────────────────────────────────────
        if entity_singular == "apartment_user":
            r = db._execute(
                "SELECT * FROM vw_apartment_users WHERE id=%s AND society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            return dict(r) if r else None

        # ── TEAM LOGIN / COMMITTEE BEARER / REGISTER (curated.py) ─────────
        if entity_singular in _cur.TEAM_ROLE_CODES:
            r = _cur.get_team_member(entity_singular, pk, society_id)
            return dict(r) if r else None
        if entity_singular == "committee_bearer":
            r = _cur.get_bearer(pk, society_id)
            return dict(r) if r else None
        if entity_singular == "todo_task":
            from app.security.audit_context import get_current_user_id as _uid
            r = _cur.get_todo_task(pk, society_id, _uid())
            return dict(r) if r else None
        if entity_singular in _cur.REGISTER_SINGULAR:
            r = _cur.get_register_row(_cur.REGISTER_SINGULAR[entity_singular], pk, society_id)
            return dict(r) if r else None

        return None

    except Exception as e:  # noqa: BLE001
        print(f"❌ load_profile({entity_singular}, {pk}): {e}")
        return None


# ════════════════════════════════════════════════════════════════════════════
# GATE PASS EVALUATION  (replaces old v_apartment_dues / view-based check)
# ════════════════════════════════════════════════════════════════════════════

def evaluate_gate_pass(role: str, entity_id: int) -> dict:
    """
    Call fn_evaluate_gate_pass and return {passed, reason, amount_due}.
    role: 'apartment' | 'vendor' | 'security'
    entity_id:
      apartment → apartments.id
      vendor    → vendors.id  (resolved to users.id via linked_id inside fn_evaluate_gate_pass)
      security  → security_staff.id  (checked directly against gate_access.entity_id)
    """
    try:
        r = db._execute(
            "SELECT * FROM fn_evaluate_gate_pass(%s, %s)",
            (role, entity_id), fetch_one=True,
        )
        return dict(r) if r else {"passed": False, "reason": "Evaluation error", "amount_due": 0}
    except Exception as e:  # noqa: BLE001
        return {"passed": False, "reason": str(e), "amount_due": 0}


# ════════════════════════════════════════════════════════════════════════════
# NOC ELIGIBILITY
# ════════════════════════════════════════════════════════════════════════════

def check_noc_eligibility(apartment_id: int) -> dict:
    """Return {eligible, reason, outstanding} from fn_check_noc_eligibility."""
    try:
        r = db._execute(
            "SELECT * FROM fn_check_noc_eligibility(%s)", (apartment_id,), fetch_one=True,
        )
        return dict(r) if r else {"eligible": False, "reason": "Error", "outstanding": 0}
    except Exception as e:  # noqa: BLE001
        return {"eligible": False, "reason": str(e), "outstanding": 0}


# ════════════════════════════════════════════════════════════════════════════
# DELETE ENTITY
# ════════════════════════════════════════════════════════════════════════════

def _mcs_reversal_gate(entity_plural, pk, society_id, actor_id, reason, signed=False):
    """loaders -> maker_checker_service.reversal_gate, passing 'owner' when the session is in the Owner portal.
    A reversal needs a reason typed by the maker (form_reverse_entry); a checker who already signed in To Do
    (`signed`) reuses the request's stored reason."""
    from app.security.audit_context import get_current_user_role
    from app.services import maker_checker_service as _mcs
    reason = (reason or "").strip()
    if signed and not reason:
        r = _mcs._row("SELECT reason FROM mc_reversal_requests WHERE society_id=%s AND resource_type=%s AND resource_id=%s "
                      "ORDER BY id DESC LIMIT 1", (society_id, entity_plural, int(pk)))
        reason = ((r or {}).get("reason") or "").strip()
    if len(reason) < 10:
        return False, "Give a reason of at least 10 characters for the reversal"
    return _mcs.reversal_gate(entity_plural, pk, society_id, actor_id, reason, signed=signed,
                              acting_as="owner" if get_current_user_role() == "apartment" else None)


def delete_entity(entity_plural: str, pk, society_id=None, reason: str | None = None, signed: bool = False) -> tuple[bool, str]:
    # NOTE (2026-09 bugfix, unrelated to the admin-only created_by/updated_by
    # removal elsewhere in this codebase): apartments, receipts, expenses,
    # receivables, payables, and societies have never had an updated_by
    # column — the branches below previously set it anyway, which would
    # throw "column does not exist" on every delete/cancel/reject action
    # for those six entity types. Only vendors/security_staff/concerns
    # actually have updated_by, so only those branches keep it.
    try:
        from app.security.audit_context import get_current_user_id
        _upd_by = get_current_user_id()
        if entity_plural in _cur.TEAM_ENTITIES or entity_plural == "committee_bearers":
            return False, ("A login is disabled (Edit, Login Enabled = false) and a committee seat is ended "
                           "(Edit, give a reason) - neither is deleted, so the history stays.")
        if entity_plural == "todo_tasks":
            return False, "A task goes away when the thing it asks for is done."
        if entity_plural in _cur.REGISTERS:
            return False, "This is a read-only register; it is maintained by its own workflow."
        if entity_plural == "apartments":
            # Trigger will block if outstanding dues > 0
            db._execute(
                "UPDATE apartments SET active=FALSE WHERE id=%s AND society_id=%s",
                (pk, society_id),
            )
            return True, "Apartment deactivated"

        if entity_plural == "vendors":
            # pk is now vendors.id directly — no join needed.
            db._execute(
                "UPDATE vendors SET active=FALSE, updated_by=%s WHERE id=%s AND society_id=%s",
                (_upd_by, pk, society_id),
            )
            return True, "Vendor deactivated"

        if entity_plural == "security":
            # pk is now security_staff.id directly — no join needed.
            db._execute(
                "UPDATE security_staff SET active=FALSE, updated_by=%s WHERE id=%s AND society_id=%s",
                (_upd_by, pk, society_id),
            )
            return True, "Security staff deactivated"

        if entity_plural == "events":
            # Block deletion if any tickets were sold for this event; cascade
            # would orphan sale receipts and destroy audit history.
            has_tickets = db._execute(
                "SELECT COUNT(*) AS n FROM event_tickets WHERE event_id=%s AND society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            if (has_tickets or {}).get("n", 0) > 0:
                return False, "This event has sold tickets, so it cannot be deleted. Use Cancel Event."
            db._execute("DELETE FROM events WHERE id=%s AND society_id=%s", (pk, society_id))
            return True, "Event deleted"

        if entity_plural == "polls":
            # Votes are a society record. trg_polls_keep_voted enforces this too; here it gets a readable refusal.
            voted = db._execute(
                "SELECT 1 AS v FROM polls p WHERE p.id=%s AND p.society_id=%s AND ("
                "EXISTS (SELECT 1 FROM poll_participation x WHERE x.poll_id=p.id) OR "
                "EXISTS (SELECT 1 FROM poll_ballots b WHERE b.poll_id=p.id))",
                (pk, society_id), fetch_one=True,
            )
            if voted:
                return False, "This poll has votes and is kept as a society record. It cannot be deleted."
            db._execute("DELETE FROM polls WHERE id=%s AND society_id=%s", (pk, society_id))
            return True, "Poll deleted"

        if entity_plural == "concerns":
            # one door for closing a concern, so the maker/checker step cannot be skipped from the list screen
            return close_concern(int(pk), society_id, closed_by=_upd_by)

        if entity_plural == "receipts":
            if society_id is None:
                return False, "No society in the current session"
            rec = db._execute(
                "SELECT id, status, amount, receipt_date, reconciled_at FROM receipts "
                "WHERE id=%s AND society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            if not rec:
                return False, "Receipt not found"
            if rec["status"] == "cancelled":
                return False, "This receipt is already cancelled"
            if rec["status"] not in ("pending", "confirmed"):
                return False, f"A {rec['status']} receipt cannot be cancelled"
            if rec.get("reconciled_at"):
                return False, ("This receipt has been matched to a bank statement line. "
                               "Undo the bank reconciliation before cancelling it.")
            if rec["status"] == "confirmed":
                # A confirmed receipt is cancelled by a reversal journal dated today, so today's
                # period must be open. Say so plainly instead of surfacing the trigger's error.
                lock = db._execute("SELECT fn_check_fy_lock(%s, CURRENT_DATE) AS m", (society_id,), fetch_one=True)
                if lock and lock.get("m"):
                    return False, lock["m"]
            # Maker / checker: a reversal is a REQUEST a checker approves (database: fn_mc_reversal_gate; the cancel
            # below is refused by trigger unless it is approved). Once approved the checker's click runs it.
            proceed, gate_msg = _mcs_reversal_gate("receipts", pk, society_id, _upd_by, reason, signed)
            if not proceed:
                return False, gate_msg
            db._execute(
                "UPDATE receipts SET status='cancelled' "
                "WHERE id=%s AND society_id=%s AND status IN ('pending','confirmed')",
                (pk, society_id),
            )
            try:
                from app.security.service_guard import audit_event as _audit_event
                _audit_event(
                    "receipt.cancel", "receipt", pk,
                    before={"status": rec["status"], "amount": str(rec["amount"])},
                    after={"status": "cancelled"}, reason=reason, society_id=society_id,
                )
            except Exception:  # noqa: BLE001
                import logging
                logging.getLogger(__name__).exception("audit write failed for receipt.cancel %s", pk)
            return True, "Receipt cancelled" + (" (reversal posted)" if rec["status"] == "confirmed" else "")

        if entity_plural == "expenses":
            # EXP-L5: same guards as a receipt. This used to be a bare UPDATE: any status (a cancelled row was
            # "cancelled" again), no check that the reversal's period is open (the user saw a database error), no
            # bank-reconciliation check and no audit event.
            if society_id is None:
                return False, "No society in the current session"
            exp = db._execute(
                "SELECT id, status, amount, expense_date, reconciled_at FROM expenses "
                "WHERE id=%s AND society_id=%s",
                (pk, society_id), fetch_one=True,
            )
            if not exp:
                return False, "Expense not found"
            if exp["status"] == "cancelled":
                return False, "This expense is already cancelled"
            if exp["status"] not in ("pending", "confirmed"):
                return False, f"A {exp['status']} expense cannot be cancelled"
            if exp.get("reconciled_at"):
                return False, ("This expense has been matched to a bank statement line. "
                               "Undo the bank reconciliation before cancelling it.")
            if exp["status"] == "confirmed":
                # A confirmed expense is cancelled by a reversal journal dated today, so today's period must be open.
                lock = db._execute("SELECT fn_check_fy_lock(%s, CURRENT_DATE) AS m", (society_id,), fetch_one=True)
                if lock and lock.get("m"):
                    return False, lock["m"]
            # Maker / checker: a reversal is a REQUEST a checker approves (database: fn_mc_reversal_gate; the cancel
            # below is refused by trigger unless it is approved). Once approved the checker's click runs it.
            proceed, gate_msg = _mcs_reversal_gate("expenses", pk, society_id, _upd_by, reason, signed)
            if not proceed:
                return False, gate_msg
            db._execute(
                "UPDATE expenses SET status='cancelled' "
                "WHERE id=%s AND society_id=%s AND status IN ('pending','confirmed')",
                (pk, society_id),
            )
            try:
                from app.security.service_guard import audit_event as _audit_event
                _audit_event(
                    "expense.cancel", "expense", pk,
                    before={"status": exp["status"], "amount": str(exp["amount"])},
                    after={"status": "cancelled"}, reason=reason, society_id=society_id,
                )
            except Exception:  # noqa: BLE001
                import logging
                logging.getLogger(__name__).exception("audit write failed for expense.cancel %s", pk)
            return True, "Expense cancelled" + (" (reversal posted)" if exp["status"] == "confirmed" else "")

        if entity_plural == "receivables":
            db._execute(
                "UPDATE receivables SET status='cancelled' WHERE id=%s AND society_id=%s",
                (pk, society_id),
            )
            return True, "Receivable cancelled"

        if entity_plural == "payables":
            # Only pending payables can be cancelled; verified ones are locked in transactions
            db._execute(
                "UPDATE payables SET status='cancelled' "
                "WHERE id=%s AND society_id=%s AND status='pending'",
                (pk, society_id),
            )
            return True, "Payment cancelled (if it was still pending)"

        if entity_plural in ("assets", "active_assets"):
            # Only an asset with nothing in the books may be removed. A purchase posts its ledger lines under
            # source_table='assets' (fn_buy_asset); a posted asset leaves the register by Sell / Dispose.
            row = db._execute(
                "DELETE FROM assets a WHERE a.id=%s AND a.society_id=%s AND a.disposed=FALSE "
                "AND NOT EXISTS (SELECT 1 FROM transactions t WHERE t.society_id=a.society_id "
                "AND t.source_table='assets' AND t.source_id=a.id) "
                "AND NOT EXISTS (SELECT 1 FROM expenses e WHERE e.society_id=a.society_id "
                "AND e.role='assets' AND e.entity_id=a.id) RETURNING a.id",
                (pk, society_id), fetch_one=True,
            )
            if not row:
                return False, "This asset is in the books (or already disposed), so it cannot be deleted. Use Sell / Dispose."
            return True, "Asset deleted"

        if entity_plural == "cashbook":
            return False, "Transactions are immutable — cashbook is read-only"

        if entity_plural == "accounts":
            db._execute(
                "DELETE FROM accounts WHERE id=%s AND society_id=%s", (pk, society_id)
            )
            return True, "Account deleted"

        if entity_plural == "societies":
            db._execute(
                "UPDATE societies SET plan_validity=CURRENT_DATE-1 WHERE id=%s",
                (pk,)
            )
            return True, "Society plan expired"

        return False, f"No delete handler for '{entity_plural}'"

    except Exception as e:  # noqa: BLE001
        # psycopg2 appends CONTEXT / DETAIL / HINT blocks after a newline.
        # Strip them so only the human-readable RAISE message reaches the toast.
        msg = str(e).split("\nCONTEXT:")[0].split("\nDETAIL:")[0].strip()
        return False, msg


# ════════════════════════════════════════════════════════════════════════════
# VERIFY RECEIVABLE / PAYMENT  (admin-only action buttons)
# ════════════════════════════════════════════════════════════════════════════

def verify_receivable(receivable_id: int, confirmed_by: int, mode: str = "cash",
                       amount: float | None = None) -> tuple[bool, str]:
    try:
        r = db._execute(
            "SELECT fn_verify_receivable(%s,%s,%s,%s) AS msg",
            (receivable_id, confirmed_by, mode, amount), fetch_one=True,
        )
        msg = (r or {}).get("msg", "Done")
        return not str(msg).lower().startswith("error"), msg
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def verify_receivable_bill_group(bill_group_id: str, confirmed_by: int, mode: str = "cash", amount: float | None = None) -> tuple[bool, str, int | None]:
    try:
        r = db._execute(
            "SELECT * FROM fn_verify_receivable_by_bill_group(%s, %s, %s, %s)",
            (bill_group_id, confirmed_by, mode, amount), fetch_one=True,
        )
        msg = (r or {}).get("msg", "Done")
        receipt_id = (r or {}).get("receipt_id")
        return not str(msg).lower().startswith("error"), msg, receipt_id
    except Exception as e:  # noqa: BLE001
        return False, str(e), None


def reject_receivable_bill_group(bill_group_id: str, confirmed_by: int, penalty_amount: float = 0) -> tuple[bool, str]:
    try:
        r = db._execute(
            "SELECT fn_reject_apartment_self_payment(%s, %s, %s, %s) AS msg",
            ("bill_group", bill_group_id, confirmed_by, penalty_amount), fetch_one=True,
        )
        msg = (r or {}).get("msg", "Done")
        return not str(msg).lower().startswith("error"), msg
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def verify_payment(payment_id: int, confirmed_by: int, mode: str = "cash",
                   tds_pct: float | int | str = 0) -> tuple[bool, str, int | None]:
    """Verify a payable. The TDS rate is always passed to fn_verify_payment explicitly (0 = no TDS) so the outcome
    never depends on a database-side default."""
    try:
        rate = D(tds_pct) if tds_pct not in (None, "") else D(0)
    except (ValueError, TypeError, ArithmeticError):
        return False, "Invalid TDS %", None
    if rate < 0 or rate > 100:
        return False, "TDS % must be between 0 and 100", None
    try:
        r = db._execute(
            "SELECT * FROM fn_verify_payment(%s,%s,%s,%s)",
            (payment_id, confirmed_by, mode, rate), fetch_one=True,
        )
        msg = (r or {}).get("msg", "Done")
        expense_id = (r or {}).get("expense_id")
        return not str(msg).lower().startswith("error"), msg, expense_id
    except Exception as e:  # noqa: BLE001
        return False, str(e), None


# ════════════════════════════════════════════════════════════════════════════
# TOGGLE SECURITY DUTY (manual clock in/out from profile_security)
# ════════════════════════════════════════════════════════════════════════════

def toggle_security_duty(security_id: int, society_id: int) -> tuple[bool, str]:
    """
    Admin-only on/off-duty toggle for a security guard, from the
    profile_security "Toggle Duty" action button (roles: ["admin"]).

    `security_id` is security_staff.id — the single ID gate_access.entity_id
    stores for role='SEC' rows, matching fn_evaluate_gate_pass('security', ...)
    (see database/estatehub.sql) and the fn_security_list / attendance-list
    joins in this module, which all key off security_staff.id directly. No
    resolution through users.id is needed anywhere in this path.

    Clock IN  → opens a gate_access row (time_out NULL). While this row is
                open, fn_evaluate_gate_pass() treats the guard as on duty
                and gate scans for them will pass.
    Clock OUT → stamps time_out=NOW() on the open row. Shift/payroll
                counting (fn_security_list's shift_count) is driven
                separately by the security_roster + payables system, not
                by this row directly.
    """
    try:
        from app.security.audit_context import get_current_user_id
        _upd_by = get_current_user_id()
        open_row = db._execute(
            "SELECT id FROM gate_access "
            "WHERE entity_id=%s AND role='SEC' AND time_out IS NULL AND society_id=%s "
            "ORDER BY time_in DESC LIMIT 1",
            (security_id, society_id), fetch_one=True,
        )
        if open_row:
            db._execute(
                "UPDATE gate_access SET time_out=NOW(), updated_by=%s WHERE id=%s",
                (_upd_by, open_row["id"],),
            )
            return True, "Shift ended — marked OFF duty"
        else:
            db._execute(
                "INSERT INTO gate_access(society_id, entity_id, role, time_in, created_by) "
                "VALUES(%s,%s,'SEC',NOW(),%s)",
                (society_id, security_id, _upd_by),
            )
            return True, "Marked ON duty — shift started"
    except Exception as e:  # noqa: BLE001
        return False, f"Could not toggle duty status: {e}"


# ════════════════════════════════════════════════════════════════════════════
# FIFO PAYMENT (Pay Dues button from apartment profile)
# ════════════════════════════════════════════════════════════════════════════

def pay_apartment_dues_fifo(
    apartment_id: int,
    amount: float,
    mode: str = "cash",
    confirmed_by: int | None = None,
    particulars: str | None = None,
) -> tuple[bool, str, dict]:
    """
    Returns (ok, message, {transaction_id, allocated, unallocated}).
    unallocated > 0 means an advance-credit row was created.
    """
    try:
        r = db._execute(
            "SELECT * FROM fn_pay_apartment_dues_fifo(%s,%s,%s,%s,%s)",
            (apartment_id, amount, mode, confirmed_by, particulars),
            fetch_one=True,
        )
        if not r:
            return False, "No result from payment function", {}
        result = dict(r)
        if result.get("transaction_id") is None and result.get("receipt_id"):
            return True, ("Raised for verification by the treasurer, secretary or joint secretary "
                          "(a payment for your own flat is not posted until one of them verifies it)"), result
        unalloc = D(result.get("unallocated") or 0)
        msg = f"Rs.{D(result.get('allocated',0)):,.2f} applied"
        if unalloc > 0:
            msg += f"; Rs.{unalloc:,.2f} credited as advance"
        return True, msg, result
    except Exception as e:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception(
            "fn_pay_apartment_dues_fifo failed (apartment_id=%s, mode=%s)", apartment_id, mode)
        return False, str(e), {}

# ════════════════════════════════════════════════════════════════════════════
# LOAD VENDOR PASS RATES
# ════════════════════════════════════════════════════════════════════════════
def load_vendor_pass_rates(vendor_user_id: int, society_id: int) -> dict:
    """Return {"1day": rate, "7day": rate, "1mth": rate, "free_1mth": 0.0} from ven_charges_fines_basis."""
    try:
        # Get vendors.id from users.linked_id
        u = db._execute(
            "SELECT linked_id FROM users WHERE id=%s AND society_id=%s",
            (vendor_user_id, society_id), fetch_one=True,
        )
        vendor_id = (u or {}).get("linked_id")

        row = db._execute(
            "SELECT vendor_1day, vendor_7day, vendor_1mth FROM ven_charges_fines_basis "
            "WHERE society_id=%s AND ven_status=TRUE "
            "AND (ven_id=%s OR ven_id IS NULL) "
            "ORDER BY ven_id NULLS LAST, start_date DESC LIMIT 1",
            (society_id, vendor_id), fetch_one=True,
        ) or {}
        return {
            "1day": D(row.get("vendor_1day") or 0),
            "7day": D(row.get("vendor_7day") or 0),
            "1mth": D(row.get("vendor_1mth") or 0),
            "free_1mth": 0.0,
        }
    except Exception as e:  # noqa: BLE001
        print(f"❌ load_vendor_pass_rates: {e}")
        return {"1day": 0, "7day": 0, "1mth": 0, "free_1mth": 0.0}

# ════════════════════════════════════════════════════════════════════════════
# VERIFY RECEIPT
# ════════════════════════════════════════════════════════════════════════════

def verify_receipt(receipt_id: int, confirmed_by: int, mode: str | None = None,
                   society_id: int | None = None) -> tuple[bool, str]:
    """Admin verifies a pending receipt (created by security) → posts to transactions.

    The receipt must belong to the caller's society. ``society_id`` defaults to the society of the
    server-side session, never to anything the browser sent, so no caller can verify another
    society's receipt (the database function enforces the same rule).

    Self-reported apartment FIFO due payments (from fn_report_apartment_payment_fifo)
    are also stored as pending `receipts` rows, but they must be confirmed via
    fn_confirm_apartment_self_payment instead of the generic fn_verify_receipt:
    that's the function that actually runs the FIFO allocation against
    receivables and posts transactions — fn_verify_receipt only posts a lump
    sum against acc_id and never touches receivables. Such rows are
    recognizable by role='apartment' with acc_id left NULL at report time
    (see fn_report_apartment_payment_fifo).
    """
    try:
        if society_id is None:
            from app.security.audit_context import get_current_society_id
            society_id = get_current_society_id()
        if society_id is None:
            return False, "Error: no society in the current session"
        marker = db._execute(
            "SELECT role, acc_id, source_reference FROM receipts "
            "WHERE id = %s AND society_id = %s AND status = 'pending'",
            (receipt_id, society_id), fetch_one=True,
        )
        if marker and marker.get("role") == "apartment" and marker.get("acc_id") is None:
            if marker.get("source_reference") and marker["source_reference"].startswith("SELECTIVE:"):
                r = db._execute(
                    "SELECT fn_confirm_apartment_self_payment_selective(%s,%s,%s) as msg",
                    (receipt_id, confirmed_by, mode), fetch_one=True,
                )
            else:
                r = db._execute(
                    "SELECT fn_confirm_apartment_self_payment(%s,%s,%s) as msg",
                    (receipt_id, confirmed_by, mode), fetch_one=True,
                )
            msg = (r or {}).get("msg", "Done")
            ok = not str(msg).lower().startswith("error")
            if ok:
                msg = f"{msg} [[receipt:{receipt_id}]]"
            return ok, msg

        r = db._execute(
            "SELECT * FROM fn_verify_receipt(%s,%s,%s,%s)",
            (receipt_id, confirmed_by, mode, society_id),
            fetch_one=True,
        )
        msg = (r or {}).get("msg", "Done")
        receipt_number = (r or {}).get("receipt_number")
        if receipt_number:
            msg = f"{msg} (SHA256: {receipt_number[:16]}...)"
        if str(msg).lower().startswith("error"):
            return False, msg
        msg = f"{msg} [[receipt:{receipt_id}]]"
        return True, msg
    except Exception as e:  # noqa: BLE001
        return False, str(e).split("\nCONTEXT:")[0].strip()

# ════════════════════════════════════════════════════════════════════════════════
# VERIFY EXPENSE
# ════════════════════════════════════════════════════════════════════════════════

def verify_expense(expense_id: int, confirmed_by: int, mode: str | None = None, emergency: bool = False,
                   society_id: int | None = None) -> tuple[bool, str]:
    """Admin verifies a pending expense → posts to transactions. Above the society's approval threshold the
    committee's signatures and resolution reference are required first (expense_approval).

    `society_id` is the caller's society and is REQUIRED: the expense, the approval gate and fn_verify_expense are all
    scoped to it, so an id belonging to another society looks like a missing expense (EXP-H1; it used to verify and
    post another society's expense). fn_verify_expense also refuses the creator as verifier (maker-checker)."""
    try:
        if society_id is None:
            return False, "Error: no society in the current session"
        from app.services import expense_approval
        allowed, why = (True, "") if emergency else expense_approval.gate(int(expense_id), society_id=society_id)
        if not allowed:
            return False, why
        r = db._execute(
            "SELECT * FROM fn_verify_expense(%s,%s,%s,%s)",
            (expense_id, confirmed_by, mode, society_id),
            fetch_one=True,
        )
        msg = (r or {}).get("msg", "Done")
        receipt_number = (r or {}).get("receipt_number")
        if receipt_number:
            msg = f"{msg} (SHA256: {receipt_number[:16]}...)"
        if str(msg).lower().startswith("error"):
            return False, msg
        return True, f"{msg} [[expense:{expense_id}]]"
    except Exception as e:  # noqa: BLE001
        return False, str(e).split("\nCONTEXT:")[0].strip()

# ════════════════════════════════════════════════════════════════════════════
# VERIFY EVENT TICKET
# ════════════════════════════════════════════════════════════════════════════

def cancel_event(event_id: int, society_id: int, user_id: int) -> tuple[bool, str]:
    """Cancel an event and its unused tickets, then tell the buyers. Receipts are left for the admin to reverse."""
    try:
        r = db._execute("SELECT * FROM fn_cancel_event(%s,%s,%s)", (event_id, society_id, user_id), fetch_one=True) or {}
    except Exception as e:  # noqa: BLE001
        print(f"❌ cancel_event({event_id}): {e}")
        return False, "Could not cancel this event."
    if not r.get("ok"):
        return False, r.get("msg") or "Could not cancel this event."
    if r.get("buyer_ids"):
        from app.services.push_service import send_bulk_push
        row = db._execute("SELECT title FROM events WHERE id=%s", (event_id,), fetch_one=True) or {}
        send_bulk_push(r["buyer_ids"], "Event cancelled", f"{row.get('title', 'An event')} has been cancelled.",
                       url="/dashboard/events", society_id=society_id)
    return True, r["msg"]


def verify_event_ticket(event_ticket_id: int, confirmed_by: int, mode: str | None = None) -> tuple[bool, str]:
    """Admin verifies a pending event ticket purchase → verifies receipt and activates tickets."""
    try:
        r = db._execute(
            "SELECT * FROM fn_verify_event_ticket(%s,%s,%s)",
            (event_ticket_id, confirmed_by, mode),
            fetch_one=True,
        )
        msg = (r or {}).get("msg", "Done")
        return not str(msg).lower().startswith("error"), msg
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def verify_event_ticket_item(item_id: int, confirmed_by: int, society_id: int) -> tuple[bool, str]:
    """Verify from one ticket of a booking. Payment is one receipt per booking, so the whole booking is confirmed:
    activating a single ticket would leave its money unverified, and the gate would still refuse it."""
    row = db._execute(
        "SELECT event_ticket_id FROM event_ticket_items WHERE id=%s AND society_id=%s AND status='pending'",
        (item_id, society_id), fetch_one=True,
    )
    if not row:
        return False, "Event ticket item not found or not pending"
    return verify_event_ticket(row["event_ticket_id"], confirmed_by)

# ════════════════════════════════════════════════════════════════════════════
# ACCOUNT DROPDOWN OPTIONS
# ════════════════════════════════════════════════════════════════════════════

def load_entity_options(role: str, society_id: int) -> list[dict]:
    """
    Return [{label, value}] for dropdowns in New/Edit forms.
    role: 'apartments' | 'vendors' | 'security' |
          'accounts_cr' | 'accounts_dr' | 'accounts_all'
    """
    try:
        if role == "apartments":
            rows = db._execute(
                "SELECT id, flat_number, owner_name FROM apartments "
                "WHERE society_id=%s AND apartments.active=TRUE ORDER BY flat_number",
                (society_id,), fetch_all=True,
            ) or []
            return [
                {"label": f"{r['flat_number']} — {r.get('owner_name','')}", "value": r["id"]}
                for r in rows
            ]

        if role == "vendors":
            rows = db._execute(
                "SELECT v.id, v.name, v.service_type FROM vendors v "
                "WHERE v.society_id=%s AND v.active=TRUE ORDER BY v.name",
                (society_id,), fetch_all=True,
            ) or []
            return [
                {"label": f"{r['name']} ({r.get('service_type','')}) — id:{r['id']}", "value": r["id"]}
                for r in rows
            ]

        if role == "security":
            rows = db._execute(
                "SELECT s.id, s.name, s.shift FROM security_staff s "
                "WHERE s.society_id=%s AND s.active=TRUE ORDER BY s.name",
                (society_id,), fetch_all=True,
            ) or []
            return [
                {"label": f"{r['name']} ({r.get('shift','')}) — id:{r['id']}", "value": r["id"]}
                for r in rows
            ]

        # Receipt accounts: Cr + NULL/empty (assets, bank, investments)
        if role == "accounts_cr":
            rows = db._execute(
                "SELECT id, tab_name, name, drcr_account FROM accounts "
                "WHERE society_id=%s AND drcr_account='Cr' "
                "ORDER BY CASE WHEN drcr_account='Cr' THEN 1 ELSE 2 END, tab_name, name",
                (society_id,), fetch_all=True,
            ) or []
            return [
                {"label": f"{r['id']} — {r.get('tab_name','')} — {r['name']}", "value": r["id"]}
                for r in rows
            ]

        # Expense accounts: Dr + NULL/empty (assets, bank, investments)
        if role == "accounts_dr":
            rows = db._execute(
                "SELECT id, tab_name, name, drcr_account FROM accounts "
                "WHERE society_id=%s AND drcr_account='Dr' "
                "ORDER BY CASE WHEN drcr_account='Dr' THEN 1 ELSE 2 END, tab_name, name",
                (society_id,), fetch_all=True,
            ) or []
            return [
                {"label": f"{r['id']} — {r.get('tab_name','')} — {r['name']}", "value": r["id"]}
                for r in rows
            ]

        # All asset-class accounts (NULL/empty drcr) for asset register
        if role == "accounts_asset":
            rows = db._execute(
                "SELECT id, tab_name, name FROM accounts "
                "WHERE society_id=%s AND drcr_account IN ('Dr','Cr') "
                "ORDER BY tab_name, name",
                (society_id,), fetch_all=True,
            ) or []
            return [
                {"label": f"{r['id']} — {r.get('tab_name','')} — {r['name']}", "value": r["id"]}
                for r in rows
            ]

        # All accounts
        if role == "accounts_all":
            rows = db._execute(
                "SELECT id, tab_name, name, drcr_account FROM accounts "
                "WHERE society_id=%s ORDER BY tab_name, name",
                (society_id,), fetch_all=True,
            ) or []
            return [
                {
                    "label": f"{r['id']} — {r.get('tab_name','')} — {r['name']} "
                             f"[{r.get('drcr_account') or 'Asset'}]",
                    "value": r["id"],
                }
                for r in rows
            ]

        return []
    except Exception as e:  # noqa: BLE001
        print(f"❌ load_entity_options({role}): {e}")
        return []


# ════════════════════════════════════════════════════════════════════════════
# FINANCIAL STATEMENTS LOADERS (6 Statements: Dep, InExp, CapAc, Bal)
# ════════════════════════════════════════════════════════════════════════════

def get_depreciation_account(society_id: int, fy: int) -> list[dict]:
    """Load Depreciation Account data for a given FY."""
    try:
        rows = db._execute(
            "SELECT * FROM fn_fixed_asset_register_fy(%s,%s)",
            (society_id, fy), fetch_all=True,
        ) or []
        if not rows:
            # Fallback for a society whose fixed-asset register is empty.
            # The predicate used to read `depreciation_charge > 0 OR
            # is_depreciable = TRUE`, but fn_fy_closing_report has no
            # `is_depreciable` column (its 19 outputs are account_id,
            # account_name, tab_name, parent_account_id, drcr_account, has_bf,
            # own_bf, own_movement, depreciation_charge, own_closing,
            # total_closing, display_side, display_amount, depth, sort_path and
            # the four statutory_* columns), so the whole statement failed with
            # `column "is_depreciable" does not exist` and the caller got an
            # empty list plus a logged DB error rather than a clean zero-row
            # result. The surviving column carries the part of the intent that
            # this function can express.
            rows = db._execute(
                "SELECT * FROM fn_fy_closing_report(%s,%s) WHERE depreciation_charge > 0",
                (society_id, fy), fetch_all=True,
            ) or []
        return rows
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_depreciation_account: {e}")
        return []


def get_receipts_payments(society_id: int, fy: int) -> list[dict]:
    """Load Receipts & Payments Account data for a given FY."""
    try:
        return db._execute(
            "SELECT * FROM fn_receipts_payments_fy(%s,%s)",
            (society_id, fy), fetch_all=True,
        ) or []
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_receipts_payments: {e}")
        return []


def get_income_expenditure(society_id: int, fy: int) -> list[dict]:
    """Load Income & Expenditure Account data for a given FY."""
    try:
        return db._execute(
            "SELECT * FROM fn_income_expenditure_fy(%s,%s)",
            (society_id, fy), fetch_all=True,
        ) or []
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_income_expenditure: {e}")
        return []


def get_capital_account(society_id: int, fy: int) -> list[dict]:
    """Load Capital Account data for a given FY."""
    try:
        rows = db._execute(
            "SELECT * FROM fn_fy_closing_report(%s,%s)",
            (society_id, fy), fetch_all=True,
        ) or []
        cap_ac = next((r for r in rows if r.get("tab_name") == "CapAc"), None)
        if cap_ac:
            sp = cap_ac.get("sort_path") or ""
            return [r for r in rows if r.get("sort_path") == sp or (sp and r.get("sort_path", "").startswith(sp + "."))]
        return [r for r in rows if r.get("drcr_account") == "Cr" and "capital" in (r.get("account_name") or "").lower()]
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_capital_account: {e}")
        return []


def get_balance_sheet(society_id: int, fy: int) -> list[dict]:
    """Load Balance Sheet data with parent_account_id hierarchy for a given FY."""
    try:
        # Returns fn_fy_closing_report rows ordered by sort_path for full parent_account_id hierarchy
        return db._execute(
            "SELECT * FROM fn_fy_closing_report(%s,%s) ORDER BY sort_path",
            (society_id, fy), fetch_all=True,
        ) or []
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_balance_sheet: {e}")
        return []


def get_depreciation_account_fy(society_id: int, fy: int) -> tuple[list[dict], str | None]:
    rows = get_depreciation_account(society_id, fy)
    return rows, None if rows else f"No depreciation data for FY {fy}"

def get_receipts_payments_fy(society_id: int, fy: int) -> tuple[list[dict], str | None]:  # noqa: F811
    rows = get_receipts_payments(society_id, fy)
    return rows, None if rows else f"No R&P data for FY {fy}"

def get_income_expenditure_fy(society_id: int, fy: int) -> tuple[list[dict], str | None]:  # noqa: F811
    rows = get_income_expenditure(society_id, fy)
    return rows, None if rows else f"No I&E data for FY {fy}"

def get_capital_account_fy(society_id: int, fy: int) -> tuple[list[dict], str | None]:
    rows = get_capital_account(society_id, fy)
    return rows, None if rows else f"No Capital Account data for FY {fy}"

def get_balance_sheet_fy(society_id: int, fy: int) -> tuple[list[dict], str | None]:  # noqa: F811
    rows = get_balance_sheet(society_id, fy)
    return rows, None if rows else f"No Balance Sheet data for FY {fy}"



# ════════════════════════════════════════════════════════════════════════════
# FUND MANAGEMENT LOADERS
# ════════════════════════════════════════════════════════════════════════════

def get_fund_balances(society_id: int) -> list[dict]:
    """
    Get current balances for every statutory fund/equity account (Capital
    Account, Reserves & Funds, Sinking Fund Reserve, Repair & Maintenance
    Fund Reserve, Corpus Fund, and any other Cr-natured account under the
    same group — Earmarked Gifts Fund, Provisions, etc).

    Resolved dynamically as any account descending from whichever account
    is named ILIKE '%Equity%' ("Equity / Reserves & Funds" in the seeded
    chart of accounts) — NOT a hardcoded id list. The previous version used
    fixed ids (3000=Capital, 3200=Reserve, ...) that didn't even match the
    real seeded chart (3000 is the "Equity / Reserves & Funds" rollup
    header itself, not Capital Account — the real Capital Account is 3100),
    AND selected a. account_code, a column that doesn't exist on `accounts`
    at all — every call raised, was swallowed by the except below, and
    silently returned [] every single time, which is why "Select Fund" was
    always empty regardless of which society/jurisdiction was logged in.
    Name-based lookup also means this keeps working if a different
    jurisdiction's chart of accounts (see legal_regime_profiles) numbers
    these accounts differently.

    Returns list of dicts with {acc_id, name, tab_name, account_code, balance}.
    (account_code here is an alias for tab_name — the short per-account code
    the UI already expects, e.g. 'CapAc'/'SinkFund' — accounts has no
    separate account_code column.)
    """
    try:
        query = """
            WITH RECURSIVE equity_root AS (
                SELECT id FROM accounts
                WHERE society_id = %s AND name ILIKE %s
            ),
            fund_tree AS (
                SELECT a.id, a.name, a.tab_name, COALESCE(a.statutory_lock_pct, 0) AS statutory_lock_pct
                FROM accounts a
                JOIN equity_root er ON a.parent_account_id = er.id
                WHERE a.society_id = %s AND a.drcr_account = 'Cr'
                UNION ALL
                SELECT a.id, a.name, a.tab_name, COALESCE(a.statutory_lock_pct, 0)
                FROM accounts a
                JOIN fund_tree ft ON a.parent_account_id = ft.id
                WHERE a.society_id = %s AND a.drcr_account = 'Cr'
            )
            -- statutory_lock_pct / locked_amount / available_amount mirror what
            -- fn_process_fund_utilization will actually enforce, so the card
            -- can grey out a locked fund's balance before the admin types an
            -- amount, instead of only rejecting it afterwards. Kept as plain
            -- arithmetic here rather than by calling the function because this
            -- runs for every fund row on every card load.
            SELECT ft.id AS acc_id, ft.name, ft.tab_name, ft.tab_name AS account_code,
                   COALESCE(SUM(
                       CASE WHEN t.entry_side = 'Cr' THEN t.amount ELSE -t.amount END
                   ), 0) AS balance,
                   ft.statutory_lock_pct,
                   ROUND(COALESCE(SUM(
                       CASE WHEN t.entry_side = 'Cr' THEN t.amount ELSE -t.amount END
                   ), 0) * ft.statutory_lock_pct / 100, 2) AS locked_amount,
                   GREATEST(COALESCE(SUM(
                       CASE WHEN t.entry_side = 'Cr' THEN t.amount ELSE -t.amount END
                   ), 0) * (100 - ft.statutory_lock_pct) / 100, 0) AS available_amount
            FROM fund_tree ft
            LEFT JOIN transactions t ON t.acc_id = ft.id AND t.society_id = %s
            GROUP BY ft.id, ft.name, ft.tab_name, ft.statutory_lock_pct
            ORDER BY ft.id
        """
        params = (society_id, "%Equity%", society_id, society_id, society_id)
        return db._execute(query, params, fetch_all=True) or []
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_fund_balances: {e}")
        return []


def get_expense_bank_accounts(society_id: int) -> list[dict]:
    """
    Get Dr-normal bank accounts suitable for the fund-utilization
    expense/bank leg — any account whose parent is named ILIKE
    '%Bank Accounts%' (e.g. "SBI A/c - Society", "ICICI A/c - Society"
    under the "Bank Accounts" group), resolved dynamically instead of a
    hardcoded id/tab_name list for the same jurisdiction-robustness reason
    as get_fund_balances above.

    The previous version filtered tab_name IN ('Bank','Expenses',
    'Creditors','Assets','Other') and selected a nonexistent account_code
    column — tab_name here is always a short per-account code (e.g. 'SBI',
    'RentPaid'), never one of those group labels (the real group tab_names
    are 'BkAc'/'Exp'/'SCr'/'As'), so that filter matched nothing even before
    the account_code error was reached; the dropdown was always empty.
    """
    try:
        return db._execute(
            """
            SELECT a.id, a.name, a.tab_name, a.tab_name AS account_code
            FROM accounts a
            JOIN accounts p ON p.id = a.parent_account_id AND p.society_id = a.society_id
            WHERE a.society_id = %s
              AND p.name ILIKE %s
              AND a.drcr_account = 'Dr'
            ORDER BY a.tab_name, a.name
            """,
            (society_id, "%Bank Accounts%"), fetch_all=True,
        ) or []
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_expense_bank_accounts: {e}")
        return []


def get_fund_utilization_log(society_id: int, limit: int = 20) -> list[dict]:
    """
    Get recent fund utilization records, with the fund account's real name
    joined in directly (fund_name) so callers don't need a separate
    id-keyed lookup table to label each row.
    """
    try:
        return db._execute(
            """
            SELECT fu.*, u.name as created_by_name, fa.name as fund_name
            FROM fund_utilizations fu
            LEFT JOIN users u ON u.id = fu.user_id
            LEFT JOIN accounts fa ON fa.id = fu.fund_acc_id AND fa.society_id = fu.society_id
            WHERE fu.society_id = %s
            ORDER BY fu.created_at DESC
            LIMIT %s
            """,
            (society_id, limit), fetch_all=True,
        ) or []
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_fund_utilization_log: {e}")
        return []


def get_income_accounts_for_appropriation(society_id: int) -> list[dict]:
    """
    Cr-natured INCOME accounts (the source side of an appropriation, e.g.
    "Corpus Fund interest → Repair & Maintenance Fund Reserve"), each with
    the unappropriated balance still available to draw from.

    The balance is summed over the account's whole SUBTREE, not the account
    row alone, and that is not cosmetic: "Interest Income" (4110) is a
    rollup whose children 4111/4112/4113 carry the actual postings, so an
    account-only sum reports ₹0 forever and the dropdown would look empty
    for a society that has in fact earned interest. Mirrors the recursive
    balance check inside fn_appropriate_income_to_fund exactly, so the
    figure shown is the figure the function will enforce.

    Accounts with nothing available are still returned, but flagged, so the
    admin can see the account exists rather than wondering where the income
    went — the same reasoning as the locked funds in the utilization
    dropdown (see fund_management_callbacks.build_fund_options).
    """
    try:
        return db._execute(
            """
            WITH RECURSIVE income_root AS (
                SELECT id FROM accounts
                WHERE society_id = %s AND name ILIKE %s
            ),
            income_tree AS (
                SELECT a.id, a.name, a.tab_name, a.parent_account_id
                FROM accounts a
                JOIN income_root ir ON a.parent_account_id = ir.id
                WHERE a.society_id = %s AND a.drcr_account = 'Cr'
                UNION ALL
                SELECT c.id, c.name, c.tab_name, c.parent_account_id
                FROM accounts c
                JOIN income_tree it ON c.parent_account_id = it.id
                WHERE c.society_id = %s AND c.drcr_account = 'Cr'
            ),
            -- ancestor_id -> node_id over the WHOLE income tree, so a header's
            -- available figure is every descendant's balance, at any depth
            -- (Income -> Interest Income -> Bank Interest is three levels,
            -- and a direct-children-only rollup would stop one short of
            -- exactly the numbers this screen is for).
            descendants AS (
                SELECT id AS ancestor_id, id AS node_id FROM income_tree
                UNION ALL
                SELECT d.ancestor_id, it.id
                FROM descendants d
                JOIN income_tree it ON it.parent_account_id = d.node_id
            ),
            balances AS (
                SELECT t.acc_id,
                       SUM(CASE WHEN t.entry_side = 'Cr' THEN t.amount
                                WHEN t.entry_side = 'Dr' THEN -t.amount
                                ELSE 0 END) AS amt
                FROM transactions t
                WHERE t.society_id = %s
                  AND t.acc_id IN (SELECT id FROM income_tree)
                GROUP BY t.acc_id
            )
            SELECT it.id, it.name, it.tab_name, it.tab_name AS account_code,
                   COALESCE((
                       SELECT SUM(COALESCE(b.amt, 0))
                       FROM descendants d
                       LEFT JOIN balances b ON b.acc_id = d.node_id
                       WHERE d.ancestor_id = it.id
                   ), 0) AS balance
            FROM income_tree it
            ORDER BY (COALESCE((
                       SELECT SUM(COALESCE(b.amt, 0))
                       FROM descendants d
                       LEFT JOIN balances b ON b.acc_id = d.node_id
                       WHERE d.ancestor_id = it.id
                   ), 0) > 0) DESC, it.name
            """,
            (society_id, "%Income%", society_id, society_id, society_id),
            fetch_all=True,
        ) or []
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_income_accounts_for_appropriation: {e}")
        return []


def get_fund_bank_mappings(society_id: int) -> list[dict]:
    """
    Every fund in the Equity subtree, paired with the bank account its
    contributions are routed to (fund_bank_account_map). Funds with no
    mapping are returned with bank_acc_id NULL rather than omitted, so the
    mapping editor can render one row per fund and show "Primary bank
    account" as the effective destination instead of leaving the admin to
    infer absence from a missing row.
    """
    try:
        return db._execute(
            """
            WITH RECURSIVE equity_root AS (
                SELECT id FROM accounts
                WHERE society_id = %s AND name ILIKE %s
            ),
            fund_tree AS (
                SELECT a.id, a.name, a.tab_name
                FROM accounts a
                JOIN equity_root er ON a.parent_account_id = er.id
                WHERE a.society_id = %s AND a.drcr_account = 'Cr'
                UNION ALL
                SELECT c.id, c.name, c.tab_name
                FROM accounts c
                JOIN fund_tree ft ON c.parent_account_id = ft.id
                WHERE c.society_id = %s AND c.drcr_account = 'Cr'
            )
            SELECT ft.id AS fund_acc_id, ft.name AS fund_name, ft.tab_name,
                   m.bank_acc_id, ba.name AS bank_name
            FROM fund_tree ft
            LEFT JOIN fund_bank_account_map m
                   ON m.society_id = %s AND m.fund_acc_id = ft.id
            LEFT JOIN accounts ba
                   ON ba.id = m.bank_acc_id AND ba.society_id = %s
            ORDER BY ft.id
            """,
            (society_id, "%Equity%", society_id, society_id, society_id, society_id),
            fetch_all=True,
        ) or []
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_fund_bank_mappings: {e}")
        return []


def get_fund_appropriation_log(society_id: int, limit: int = 20) -> list[dict]:
    """
    Recent income→fund appropriations, with both account names joined in
    (from_name / to_name) so the card can label each row without an
    id-keyed lookup, and with a pending flag the confirm/cancel buttons
    key off.
    """
    try:
        return db._execute(
            """
            SELECT fa.*,
                   ia.name AS from_name,
                   ta.name AS to_name,
                   cu.name AS created_by_name,
                   conf.name AS confirmed_by_name,
                   (fa.status = 'pending') AS is_pending
            FROM fund_appropriations fa
            LEFT JOIN accounts ia
                   ON ia.id = fa.from_income_acc_id AND ia.society_id = fa.society_id
            LEFT JOIN accounts ta
                   ON ta.id = fa.to_fund_acc_id AND ta.society_id = fa.society_id
            LEFT JOIN users cu ON cu.id = fa.user_id
            LEFT JOIN users conf ON conf.id = fa.confirmed_by
            WHERE fa.society_id = %s
            ORDER BY fa.created_at DESC, fa.id DESC
            LIMIT %s
            """,
            (society_id, limit), fetch_all=True,
        ) or []
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_fund_appropriation_log: {e}")
        return []


def get_funds_account(society_id: int, fy: int) -> list[dict]:
    """
    Load the "Funds Account" schedule (Opening B/F, Additions, Deductions,
    Closing C/F) for the new 1st Financial Statement — every statutory
    fund/equity account, via fn_funds_account_fy (same dynamic ILIKE
    '%Equity%' subtree resolution as get_fund_balances, at the database
    layer since the export/report path calls the SQL function directly
    rather than going through this loader in every caller).
    """
    try:
        return db._execute(
            "SELECT * FROM fn_funds_account_fy(%s,%s)",
            (society_id, fy), fetch_all=True,
        ) or []
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_funds_account: {e}")
        return []


def get_funds_account_fy(society_id: int, fy: int) -> tuple[list[dict], str | None]:
    rows = get_funds_account(society_id, fy)
    return rows, None if rows else f"No Funds Account data for FY {fy}"


def get_asset_holdings(society_id: int, fy: int | None = None) -> list[dict]:
    """
    "ALL Holdings" statement — the full tangible fixed-asset register
    (active + disposed) with per-asset STCG/LTCG, via fn_asset_holdings_fy.
    """
    try:
        return db._execute(
            "SELECT * FROM fn_asset_holdings_fy(%s,%s)",
            (society_id, fy), fetch_all=True,
        ) or []
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_asset_holdings: {e}")
        return []


def get_asset_holdings_fy(society_id: int, fy: int | None = None) -> tuple[list[dict], str | None]:
    rows = get_asset_holdings(society_id, fy)
    return rows, None if rows else "No asset holdings recorded yet"


def get_deposit_holdings(society_id: int, fy: int | None = None) -> list[dict]:
    """
    "ALL Deposits" statement — the intangible investment register (FDs,
    bonds, mutual fund units) with per-deposit STCG/LTCG, via
    fn_deposit_holdings_fy. Returns [] until deposits are actually entered
    — there is no admin create/dispose UI for the `deposits` table yet.
    """
    try:
        return db._execute(
            "SELECT * FROM fn_deposit_holdings_fy(%s,%s)",
            (society_id, fy), fetch_all=True,
        ) or []
    except Exception as e:  # noqa: BLE001
        print(f"❌ get_deposit_holdings: {e}")
        return []


def get_deposit_holdings_fy(society_id: int, fy: int | None = None) -> tuple[list[dict], str | None]:
    rows = get_deposit_holdings(society_id, fy)
    return rows, None if rows else "No deposits recorded yet"




# ════════════════════════════════════════════════════════════════════════════
# EXPORT XLSX
# ════════════════════════════════════════════════════════════════════════════

def export_xlsx(entity: str, filters: dict) -> bytes:
    rows, _ = load_list(entity, filters, page=1, page_size=10_000)
    if not rows:
        return b""
    import io

    import pandas as pd
    df = pd.DataFrame(rows)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine='openpyxl') as writer:
        df.to_excel(writer, index=False)
    return buf.getvalue()
