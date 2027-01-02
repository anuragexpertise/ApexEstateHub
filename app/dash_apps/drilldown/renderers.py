# app/dash_apps/drilldown/renderers.py
"""
COMPLETE RENDERERS - All Card Types for All 5 Portals
======================================================
Portal-aware CRUD buttons:
  admin     → New, View, Edit, Delete on every list
  apartment → View only (own records filtered by apartment_id)
  vendor    → View only (own records filtered by vendor_id / user_id)
  security  → View on most lists + Create Receipt on cashbook/receipts
  master    → View, Edit, Delete on societies list
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from decimal import Decimal

import dash_bootstrap_components as dbc
from dash import dcc, html

from app.dash_apps.drilldown.profile_actions import PROFILE_ACTIONS
from app.dash_apps.drilldown.registry import PK_MAP, to_singular
from database.db_manager import db
from database.money import (  # noqa: F401  (Plan v4 C.9: rupee amounts are Decimal)
    D,
    money,
    rupee,
)

# ════════════════════════════════════════════════════════════════════════════
# COLORS & STYLES
# ════════════════════════════════════════════════════════════════════════════

COLORS = {
    "primary":  "#1d74d8",
    "success":  "#17976e",
    "warning":  "#e59620",
    "danger":   "#de5c52",
    "info":     "#0ea5a8",
    "muted":    "#7d8ea3",
}

# ════════════════════════════════════════════════════════════════════════════
# ENTITY BANNERS
# Universal descriptions shown on all forms and profiles for contextual clarity.
# ════════════════════════════════════════════════════════════════════════════

_ENTITY_BANNERS = {
    "society": "Manage top-level society details, plan validity, and default settings.",
    "societies": "Manage top-level society details, plan validity, and default settings.",
    "apartment": "Manage apartment details including owner information, flat size, and occupancy status.",
    "apartments": "Manage apartment details including owner information, flat size, and occupancy status.",
    "vendor": "Manage vendor profiles, daily pass validity, and account balances.",
    "vendors": "Manage vendor profiles, daily pass validity, and account balances.",
    "security": "Manage security staff profiles, shift assignments, and gate access.",
    "security_staff": "Manage security staff profiles, shift assignments, and gate access.",
    "event": "Manage society events, event dates, and ticketing capacities.",
    "events": "Manage society events, event dates, and ticketing capacities.",
    "concern": "Track and manage resident issues, maintenance requests, and their resolution status.",
    "concerns": "Track and manage resident issues, maintenance requests, and their resolution status.",
    "account": "Manage financial chart of accounts, opening balances, and categorization.",
    "accounts": "Manage financial chart of accounts, opening balances, and categorization.",
    "asset": "Track physical assets of the society, their purchase value, and lifecycle status.",
    "assets": "Track physical assets of the society, their purchase value, and lifecycle status.",
    "receipt": "Record and track incoming payments against receivables or direct income.",
    "receipts": "Record and track incoming payments against receivables or direct income.",
    "expense": "Record and track outgoing payments against vendor payables or direct expenses.",
    "expenses": "Record and track outgoing payments against vendor payables or direct expenses.",
    "poll": "Create and manage society-wide polls and track voting results.",
    "polls": "Create and manage society-wide polls and track voting results.",
    "channel": "Manage communication channels, subscriptions, and automated alert rules.",
    "channels": "Manage communication channels, subscriptions, and automated alert rules.",
    "compliance_setting": "Manage tax, regulatory, and fund compliance parameters for the society.",
    "compliance_settings": "Manage tax, regulatory, and fund compliance parameters for the society.",
    "apt_charge": "This profile defines the recurring maintenance and fine structures applicable to apartments. Fields display the billing frequency, rate per square foot, flat amounts, and late fee percentages.",
    "apt_charges": "This profile defines the recurring maintenance and fine structures applicable to apartments. Fields display the billing frequency, rate per square foot, flat amounts, and late fee percentages.",
    "ven_charge": "This profile defines the recurring charges and fee structures applicable to vendors. Fields display the billing frequency, standard rates, flat amounts, and any relevant deductions.",
    "ven_charges": "This profile defines the recurring charges and fee structures applicable to vendors. Fields display the billing frequency, standard rates, flat amounts, and any relevant deductions.",
    "patrol_location": "Manage NFC/QR checkpoints for security guard patrol tracking.",
    "patrol_locations": "Manage NFC/QR checkpoints for security guard patrol tracking.",
    "event_ticket": "View details of this purchased event ticket.",
    "event_ticket_item": "View details of this purchased event ticket.",
    "event_ticket_items": "View details of this purchased event ticket.",
}

# ════════════════════════════════════════════════════════════════════════════
# PORTAL PERMISSION MATRIX
# key = (role, entity)  →  set of allowed actions
# ════════════════════════════════════════════════════════════════════════════

_PORTAL_PERMS: dict[tuple[str, str], set[str]] = {
    # ── ADMIN: full CRUD on everything ───────────────────────────────────────
    ("admin", "*"):            {"view", "edit", "delete", "new"},
    # Societies are platform-level records: an admin may VIEW their own society
    # (scoped server-side to society_id) and EDIT its properties, but must NOT
    # create a new society or delete/expire the row they belong to. Master
    # retains full control via ("master","societies") below.
    ("admin", "societies"):    {"view", "edit"},
    # Patrol evidence: nobody adds, edits or deletes it from a screen.
    ("admin", "patrol_scans"):    {"view"},
    ("admin", "patrol_tasks"):    {"view"},
    ("security", "patrol_scans"): {"view"},
    ("security", "patrol_tasks"): {"view"},
    # To Do Tasks: everybody sees their own list (the database function returns only what they can act on)
    ("apartment", "todo_tasks"): {"view"},
    ("security", "todo_tasks"):  {"view"},
    ("accountant", "todo_tasks"): {"view"},
    ("supervisor", "todo_tasks"): {"view"},
    ("admin", "receivables"):  {"view"},
    ("admin", "payables"):     {"view", "edit"},   # edit = Shift Fraction only (see _save_payable_shift_fraction)
    ("admin","gate_logs"):     {"view"},
    ("admin", "security_roster"): {"view"},
    ("admin", "ledger"):       {"view"},
    # FY Closing Report (fn_fy_closing_report) — read-only for every role
    # that can reach it; there's nothing to create/edit/delete here, it's
    # a derived report. Custom-rendered (not the generic schema-driven
    # list/profile pipeline), so this entry is mostly documentation / a
    # safety net if it's ever routed through that pipeline later.
    ("admin", "financials"):   {"view"},
    # Cashbook rows are derived/paired display of `transactions`, which
    # loaders.delete_entity() already refuses to touch ("Transactions are
    # immutable — cashbook is read-only"). Without this explicit entry,
    # admin fell through to ("admin","*") = full CRUD, which showed
    # Edit/Delete buttons that would only ever fail. "new" is kept — it's
    # the "+ New" shortcut into the receipt form, a deliberate convenience.
    ("admin", "cashbook"):     {"view", "new"},
    # Bought tickets are written by sell / cancel event only; there is no edit, delete or new form for them.
    ("admin", "event_ticket_items"): {"view"},
    ("admin", "event_tickets"):      {"view"},
    # Receipts: a posted receipt is frozen by trg_source_doc_guard, and the save handler has no
    # edit path (it used to insert a SECOND receipt on "Edit"). Admin may record, view and cancel
    # (delete = cancel, see loaders.delete_entity); a wrong receipt is cancelled and re-entered.
    ("admin", "receipts"):     {"view", "new", "delete"},
    # Expenses: same rule. fn_save_expense only INSERTs, so "Edit" used to create a SECOND expense; a wrong expense is
    # cancelled (delete = cancel, see loaders.delete_entity) and re-entered.
    ("admin", "expenses"):     {"view", "new", "delete"},
    ("admin", "accounts"):     {"view", "edit", "delete", "new"},
    # Channels: admin creates; subscribe/trigger/approve-deny go through
    # profile actions with server-side guards (alert_service.py).
    ("admin", "channels"):     {"view", "new"},
    ("admin", "visitors"):     {"view"},
    ("admin", "tds_rates"):    {"view"},
    # Team logins + committee seats: create/edit through team_service / committee_service. Never deleted from a
    # list: a login is disabled (active=false) and a seat is ended with a reason, so history stays intact.
    ("admin", "accountants"):  {"view", "new", "edit"},
    ("admin", "supervisors"):  {"view", "new", "edit"},
    ("admin", "staff"):        {"view", "new", "edit"},
    ("admin", "auditors"):     {"view", "new", "edit"},   # like the other team logins: never delete (falls to ("admin","*") otherwise)
    ("admin", "committee_bearers"): {"view", "new", "edit"},
    # Registers written by their own workflows: the admin looks, nothing here edits.
    ("admin", "tenants"):                    {"view"},
    ("admin", "owner_loans"):                {"view"},
    ("admin", "apartment_transfers"):        {"view"},
    ("admin", "owner_admissions"):           {"view"},
    ("admin", "borrowing_approvals"):        {"view"},
    ("admin", "compliance_flags"):           {"view"},
    ("admin", "aoa_statutory_filings"):      {"view"},
    ("admin", "service_cutoff_proceedings"): {"view"},
    ("admin", "tds_section_rates"): {"view"},
    
    # ── MASTER: societies only (view + edit + new), no delete ─────────────
    ("master", "tds_rates"):   {"view", "edit", "new", "delete"},
    ("master", "tds_section_rates"): {"view", "edit", "new", "delete"},
    ("master", "societies"):   {"view", "edit", "new"},
    # master_societies (Master dashboard's plan-breakdown lists) rows open
    # the same profile_society/form_society_edit as "societies" above —
    # keep the same permission set so both lists behave identically.
    ("master", "master_societies"): {"view", "edit", "new"},
    ("master", "receivables"): {"view"},
    ("master", "payables"):    {"view"},
    ("master", "security_roster"): {"view"},
    ("master", "ledger"):      set(),
    ("master", "*"):           {"view"},

    # ── APARTMENT: view own data only, can raise concern / pay ────────────
    # "edit" here is self-service profile editing (e.g. mobile number via
    # Settings) — FIELD_VISIBILITY still restricts *which* columns a form
    # exposes to this role, this only grants the action itself.
    ("apartment", "apartments"):  {"view", "edit"},
    ("apartment", "concerns"):    {"view", "new", "edit"},
    ("apartment", "events"):      {"view"},
    ("apartment", "gate_logs"):   {"view"},
    ("apartment", "receipts"):{"view", "new", "delete"},   # delete = ask for a reversal of their OWN receipt (server-checked)
    ("apartment", "cashbook"):    {"view"},
    ("apartment", "receivables"): {"view"},
    ("apartment", "payables"):    {"view"},
    ("apartment", "ledger"):      set(),
    ("apartment", "financials"):  {"view"},
    # Apartments view channels and subscribe from the profile; create/approve/deny
    # are profile actions with server-side guards.
    ("apartment", "channels"):    {"view", "new"},
    ("apartment", "apartment_users"): {"view", "new", "edit", "delete"},
    ("apartment", "*"):           set(),

    # ── VENDOR: view own data + can see events/concerns ───────────────────
    # "edit" here is self-service profile editing, same rationale as above.
    # Vendors can view concerns, invite/bid on them (server-side actions),
    # and resolve their own assignments — the _PORTAL_PERMS "view" entry
    # controls which UI actions appear; the actual server-side action
    # guards are in the callback handlers.
    ("vendor", "vendors"):        {"view", "edit"},
    ("vendor", "events"):         {"view"},
    # VIEW ONLY — a vendor cannot raise a concern. Concerns are resident
    # issues, filed against a flat: apartment_id is ADMIN_ONLY-editable and
    # the whole lifecycle downstream (owner invites, owner closes, the
    # owner-facing pushes) keys off that flat. The "new" that used to sit
    # here rendered a "New" button on the vendor's concerns list leading to
    # form_concern_new, where apartment_id is read-only and empty for a
    # vendor — so the only thing it could produce was an orphan concern with
    # apartment_id NULL that no owner could ever see, invite for, or close.
    # _save_concern refuses such a write server-side too, so a forged
    # callback post can't get around this either.
    ("vendor", "concerns"):       {"view"},
    ("vendor", "gate_logs"):      {"view"},
    ("vendor", "receipts"):   {"view", "new"},
    ("vendor", "cashbook"):       {"view"},
    ("vendor", "receivables"):    {"view"},
    ("vendor", "payables"):       {"view"},
    ("vendor", "ledger"):         set(),
    ("vendor", "financials"):     {"view"},
    # Vendors can also buy event tickets (see buy_event_ticket in
    # profile_actions.py) — missing this entry meant _perms_for fell
    # through to ("vendor","*")=set(), so row_actions_allowed was empty
    # and the list rendered with no View/eye button at all.
    ("vendor", "event_ticket_items"): {"view"},
    ("vendor", "event_tickets"):      {"view"},
    ("vendor", "*"):              set(),

    # ── SECURITY: view most lists + can create receipts ───────────────────
    ("security", "apartments"):   {"view"},
    ("security", "vendors"):      {"view"},
    # "edit" here is self-service profile editing, same rationale as above.
    ("security", "security"):     {"view", "edit"},
    ("security", "events"):       {"view"},
    ("security", "concerns"):     {"view"},
    ("security", "gate_logs"):    {"view"},
    # Visitable via gate QR scan / subscriber alert cards (read-only context).
    ("security", "visitors"):           {"view"},
    ("security", "patrol_locations"):   {"view"},
    ("security", "event_ticket_items"): {"view"},
    ("security", "event_tickets"):      {"view"},
    ("security", "receipts"): {"view", "new", "delete"},   # only receipts they raised (server-checked)
    ("security", "channels"):     {"view"},
    # Owner portal: bought event tickets are visible (list + profile) so the
    # owner can see/verify what they bought; admin covered by ("admin","*").
    ("apartment", "event_ticket_items"): {"view"},
    ("apartment", "event_tickets"):      {"view"},
    ("security", "cashbook"):     {"view"},
    ("security", "ledger"):       set(),
    # ("security", "financials") removed (2026-08) along with the tab —
    # see card_catalogue.py / portal_pages.py / app_shell.py.
    ("security", "*"):            set(),
    ("apartment", "polls"):       {"view"},

    # ── ACCOUNTANT (the MAKER): prepares receipts and expenses, reads the rest of the books ─────────────
    # Cannot verify/reject receivables or payables, apply payments or close a year: those stay admin/treasurer
    # (verify_receivable_amt etc. are in _SPECIAL_ENTITY_ROLES as admin-only), so maker and checker stay apart.
    ("accountant", "receipts"):    {"view", "new", "delete"},
    ("accountant", "expenses"):    {"view", "new", "delete"},
    ("accountant", "cashbook"):    {"view", "new"},
    ("accountant", "receivables"): {"view"},
    ("accountant", "payables"):    {"view"},
    ("accountant", "financials"):  {"view"},
    ("accountant", "ledger"):      {"view"},
    ("accountant", "accounts"):    {"view"},
    ("accountant", "apartments"):  {"view"},
    ("accountant", "vendors"):     {"view"},
    ("accountant", "security"):    {"view"},
    # TDS rates: the CA's login edits them. The edit right is decided per request by tax_rate_service (capability
    # finance.taxrates.manage), so it is added in _perms_for below, not listed here.
    ("accountant", "tds_rates"):   {"view"},
    ("accountant", "tds_section_rates"): {"view"},
    ("accountant", "*"):           set(),

    # ── SUPERVISOR: runs the gate / security staff and watches concerns, events and channels ───────────
    # Roster is the one thing a supervisor writes. Everything else is read-only, and no finance entity is listed.
    ("supervisor", "security_roster"): {"view", "new", "edit"},
    ("supervisor", "security"):    {"view"},
    ("supervisor", "apartments"):  {"view"},
    ("supervisor", "vendors"):     {"view"},
    ("supervisor", "gate_logs"):   {"view"},
    ("supervisor", "visitors"):    {"view"},
    ("supervisor", "patrol_locations"): {"view"},
    ("supervisor", "concerns"):    {"view"},
    ("supervisor", "events"):      {"view"},
    ("supervisor", "event_ticket_items"): {"view"},
    ("supervisor", "event_tickets"):      {"view"},
    ("supervisor", "channels"):    {"view"},
    ("supervisor", "*"):           set(),

    # ── STAFF: read-only look at day-to-day operations; no finance, no member data ─────────────────────
    ("staff", "concerns"):         {"view"},
    ("staff", "events"):           {"view"},
    ("staff", "event_ticket_items"): {"view"},
    ("staff", "event_tickets"):      {"view"},
    ("staff", "channels"):         {"view"},
    ("staff", "*"):                set(),

    # ── AUDITOR: view only, everywhere; never "new" / "edit" / "delete" ────────────────────────────────
    # The wildcard is {"view"} on purpose: an auditor must be able to open any record, and any entity added
    # later is read-only for them by default. Write is refused server-side too (_perms_for gate on save).
    ("auditor", "*"):              {"view"},
}


_TDS_RATE_ENTITIES = ("tds_rates", "tds_section_rates", "tds_rate")


def _may_edit_tax_rates_cached() -> bool:
    """One lookup per request: _perms_for is called many times while a card renders."""
    try:
        from flask import g, has_request_context

        from app.security.audit_context import get_current_society_id
        sid = get_current_society_id()
        if has_request_context():
            cached = getattr(g, "_may_edit_tax_rates", None)
            if cached is not None and cached[0] == sid:
                return cached[1]
        from app.services import tax_rate_service
        ok = tax_rate_service.may_edit_tax_rates(sid)[0]
        if has_request_context():
            g._may_edit_tax_rates = (sid, ok)
        return ok
    except Exception:      # noqa: BLE001 - when in doubt, no edit right
        return False


def _perms_for(role: str, entity: str, user_type: str | None = None) -> set[str]:
    """Return allowed action set for role × entity."""
    key_specific = (role, entity)
    key_star     = (role, "*")
    perms = set()
    if key_specific in _PORTAL_PERMS:
        perms = set(_PORTAL_PERMS[key_specific])
    elif key_star in _PORTAL_PERMS:
        perms = set(_PORTAL_PERMS[key_star])
        
    # TDS rates: CA (accountant), Treasurer, or Secretary while there is no Treasurer. Never Admin (Setup Wizard is the
    # Admin's route), never Auditor. Decided server-side per request; see app/services/tax_rate_service.py.
    if entity in _TDS_RATE_ENTITIES and role in ("accountant", "apartment"):  # noqa: SIM102
        if _may_edit_tax_rates_cached():
            perms |= {"view", "edit", "new"}

    # What a tenant or visitor does not see, and which capability policy verbs the server would refuse this person:
    # both live in app/security/ui_permissions.py so the sidebar and these buttons cannot drift from the policy.
    from app.security import ui_permissions as _uip
    if role == "apartment" and _uip.entity_hidden_for(user_type, entity):
        return set()
    return _uip.apply_policy(role, entity, perms)

# ── Human-readable FK resolution ────────────────────────────────────────
# Prefer a joined alias from the row (e.g. fn_apt_charges returns
# 'flat_number' next to apt_id) over the raw foreign key value. Falls back
# to the raw id if the loader hasn't been enriched with that alias yet.
_FK_HUMAN_ALIASES = {
    "apt_id": "flat_number", "ven_id": "vendor_name", "sec_id": "security_name",
    "acc_id": "account_name", "vendor_id": "vendor_name",
    "security_id": "security_name", "apartment_id": "flat_number",
    "entity_id": "entity_name", "account_id": "account_name",
    "apt_maintenance_acc_id": "maintenance_account_name",
    "apt_interest_acc_id": "interest_account_name",
    "ven_pass_acc_id": "pass_account_name",
    # fn_accounts_list already self-joins accounts to return this — it was
    # just never registered here, so the accounts list was showing the raw
    # parent_account_id FK (or nothing) instead of the resolved name.
    "parent_account_id": "parent_account_name",
}

_FIELD_FORMATTERS = {
    "shift_count": lambda v: f"{int(v)} shift{'s' if int(v) != 1 else ''}",
    "gate_pass": lambda v: html.Span(
        "✓ Pass" if v else "✗ Fail",
        style={"color": "#17976e" if v else "#de5c52", "fontWeight": "600"},
    ),
    "duty_status": lambda v: html.Span(
        "✓ On Duty" if v else "✗ Off Duty",
        style={"color": "#17976e" if v else "#de5c52", "fontWeight": "600"},
    ),
    "noc_eligible": lambda v: html.Span(
        "✓ Eligible" if v else "✗ Not Eligible",
        style={"color": "#17976e" if v else "#de5c52", "fontWeight": "600"},
    ),
    "currency": lambda v: html.Span(
        f"₹{float(v):,.2f}" if v is not None else "—",
        style={"fontWeight": "600", "textAlign": "right", "display": "block"}
    ),
}

import re as _re

from app.utils import today_ist

_SNAKE_CASE_RE = _re.compile(r"^[a-z0-9]+(_[a-z0-9]+)+$")


def _humanize_string(val: str) -> str:
    """
    Turn raw snake_case enum/status text ('bid_submitted', 'bank')
    into readable Title Case ('In Progress', 'Bank Transfer').
    Only touches strings that look like a code/enum value (all-lowercase,
    underscore-separated) so real data — emails, names, flat numbers,
    free-text particulars — passes through untouched.
    """
    if isinstance(val, str) and _SNAKE_CASE_RE.match(val):
        return val.replace("_", " ").title()
    return val


# Unified date/datetime display format per app-wide convention: dd/mm/yyyy hh:mm:ss
# Plain `date` values (no time component, e.g. due_date, start_date) are shown
# as dd/mm/yyyy only — appending a synthetic 00:00:00 would be misleading.
def _format_datetime(val) -> str:
    if isinstance(val, datetime):
        if val.tzinfo is None:
            val = val.replace(tzinfo=timezone.utc)
        val = val.astimezone()
        return val.strftime("%d/%m/%Y %H:%M:%S")
    if isinstance(val, time):
        return val.strftime("%H:%M:%S")
    if isinstance(val, date):
        return val.strftime("%d/%m/%Y")
    if isinstance(val, str):
        # Be resilient to backend date strings that arrive as text.
        s = val.strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y",
                    "%d-%m-%Y", "%Y/%m/%d"):
            try:
                d = datetime.strptime(s, fmt)  # noqa: DTZ007
                return d.strftime("%d/%m/%Y %H:%M:%S" if " " in fmt else "%d/%m/%Y")
            except ValueError:
                continue
    return str(val) if val is not None else "—"


def _format_date_entry(val) -> str:
    """Render a date/datetime/string as dd/mm/yyyy for a date-entry input."""
    if val in (None, ""):
        return ""
    if isinstance(val, datetime):
        return val.strftime("%d/%m/%Y")
    if isinstance(val, date):
        return val.strftime("%d/%m/%Y")
    if isinstance(val, str):
        s = val.strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y",
                    "%d-%m-%Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(s, fmt).strftime("%d/%m/%Y")  # noqa: DTZ007
            except ValueError:
                continue
    return str(val)


def _parse_date_entry(val):
    """Parse a user-entered date string into the canonical yyyy-mm-dd string.

    Accepts dd/mm/yyyy (the app-wide entry convention) plus a few fallbacks.
    Returns None when the value is not a recognisable date.
    """
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")  # noqa: DTZ007
        except ValueError:
            continue
    return None


def _display_value(field_key: str, row_dict: dict):
    alt_key = _FK_HUMAN_ALIASES.get(field_key)
    if alt_key:
        alt_val = row_dict.get(alt_key)
        if alt_val not in (None, ""):
            return alt_val
    return row_dict.get(field_key)


# State-code patterns for _resolve_society_state — ordered so multi-word
# states (e.g. "uttar pradesh") match before their 2-letter abbreviation
# could false-positive on some other substring.
_STATE_ADDR_PATTERNS: dict[str, list[str]] = {
    "UP": ["uttar pradesh", ", up ", " up -", ",up-", " up "],
    "MH": ["maharashtra", ", mh ", " mh -", ",mh-", " mh "],
    "KA": ["karnataka", ", ka ", " ka -", ",ka-", " ka "],
    "TN": ["tamil nadu", ", tn ", " tn -", ",tn-", " tn "],
    "DL": ["delhi", ", dl ", " dl -", ",dl-", "new delhi"],
    "RJ": ["rajasthan", ", rj ", " rj -", ",rj-", " rj "],
    "MP": ["madhya pradesh", ", mp ", " mp -", ",mp-", " mp "],
    "WB": ["west bengal", ", wb ", " wb -", ",wb-", " wb "],
    "GJ": ["gujarat", ", gj ", " gj -", ",gj-", " gj "],
    "TS": ["telangana", ", ts ", " ts -", ",ts-", " ts "],
    "AP": ["andhra pradesh", ", ap ", " ap -", ",ap-", " ap "],
    "BR": ["bihar", ", br ", " br -", ",br-", " br "],
    "HR": ["haryana", ", hr ", " hr -", ",hr-", " hr "],
    "PB": ["punjab", ", pb ", " pb -", ",pb-", " pb "],
    "KL": ["kerala", ", kl ", " kl -", ",kl-", " kl "],
}


def _resolve_society_state(record_dict: dict, society_id: int | None) -> str:
    """Best-effort extraction of a society's 2-letter state code from its
    stored address or a state column. Falls back to 'ALL' when unknown —
    the banner then shows only Union-law links."""
    if not society_id:
        return "ALL"
    state = (record_dict or {}).get("state")
    if state and isinstance(state, str) and len(state) == 2:
        return state.upper()
    address = (record_dict or {}).get("address", "") or ""
    addr_lower = address.lower()
    for code, patterns in _STATE_ADDR_PATTERNS.items():
        for pat in patterns:
            if pat in addr_lower:
                return code
    return "ALL"


def _rcm_monthly_total(selected_fy: int | None, society_id: int | None) -> float:
    """Current-month RCM liability total for the register card."""
    if not selected_fy or not society_id:
        return 0.0
    from database import db_manager
    db_instance = db_manager.db
    if db_instance is None:
        return 0.0
    import datetime
    today = today_ist()
    month_start = today.replace(day=1)
    try:
        rows = db_instance._execute(
            "SELECT COALESCE(SUM(cgst_amount + sgst_amount), 0) AS total "
            "FROM rcm_liability "
            "WHERE society_id = %s "
            "AND liability_date >= %s AND liability_date < %s",
            (society_id,
             month_start.isoformat(),
             (month_start + datetime.timedelta(days=32)).replace(day=1).isoformat()),
            fetch_one=True,
        ) or {}
        return float(rows.get("total", 0) or 0)
    except Exception:  # noqa: BLE001
        return 0.0


# ── Fields hidden because the current view is already scoped to them ──────
def _context_hidden_fields(filters: dict | None) -> set[str]:
    filters = filters or {}
    hidden = {"society_id"}
    if filters.get("apartment_id"):
        hidden |= {"apartment_id", "apt_id", "entity_id", "role"}
    if filters.get("vendor_id"):
        hidden |= {"vendor_id", "ven_id", "entity_id", "role"}
    if filters.get("security_id"):
        hidden |= {"security_id", "sec_id", "entity_id", "role"}
    return hidden


def _field_visible(entity_plural: str, field: str, role: str) -> bool:
    from app.dash_apps.drilldown.profile_actions import FIELD_VISIBILITY
    restriction = FIELD_VISIBILITY.get(entity_plural, {}).get(field)
    return True if restriction is None else role in restriction



# ════════════════════════════════════════════════════════════════════════════
# IMAGE URL RESOLUTION
# ════════════════════════════════════════════════════════════════════════════

def get_image_url(image_path: str | None, society_id: int | None = None,
                  entity: str | None = None, pk: int | None = None) -> str | None:
    if not image_path or str(image_path).strip() == "":
        return None
    path = str(image_path).strip()
    if path.startswith(('http://', 'https://', 'data:image', '/assets/')):
        return path
    if '/' not in path and '\\' not in path:
        if society_id is not None:
            return f"/assets/{society_id}/{path}"
        elif entity == "society" and pk is not None:
            return f"/assets/{pk}/{path}"
        elif entity is not None:
            return f"/assets/default/{entity}/{path}"
        else:
            return f"/assets/default/{path}"
    return f"/assets/{path}"

# ════════════════════════════════════════════════════════════════════════════
# KPI CARD RENDERER
# ════════════════════════════════════════════════════════════════════════════

def render_kpi_card(card_id: str, title: str, icon: str, value: str,
                    color: str = "#1d74d8", subtitle: str = "",
                    clickable: bool = True) -> html.Div:
    return html.Div(
        id={"type": "kpi-card-div", "card_id": card_id},
        n_click=0,
        children=[
            dbc.Card(
                [
                    html.Div(
                        [
                            html.Div(
                                html.I(className=f"fas {icon}",
                                       style={"color": color, "fontSize": "22px"}),
                                style={"marginBottom": "8px"},
                            ),
                            html.Div(value, style={
                                "fontSize": "24px", "fontWeight": "800",
                                "color": "#15304f", "lineHeight": "1",
                            }),
                            html.Div(title, style={
                                "fontSize": "11px", "fontWeight": "600",
                                "color": "#7d8ea3", "marginTop": "4px",
                                "textTransform": "uppercase",
                            }),
                            html.Div(subtitle, style={
                                "fontSize": "10px", "color": "#aaa", "marginTop": "2px",
                            }) if subtitle else None,
                        ],
                        style={"padding": "14px", "textAlign": "center"},
                    ),
                    html.Div(style={
                        "position": "absolute", "left": 0, "top": 0,
                        "bottom": 0, "width": "4px", "background": color,
                        "borderRadius": "4px 0 0 4px",
                    }),
                ],
                style={
                    "position": "relative",
                    "cursor": "pointer" if clickable else "default",
                    "border": f"1px solid {color}22",
                    "boxShadow": f"0 4px 12px {color}18",
                    "borderRadius": "12px", "overflow": "hidden",
                    "background": "linear-gradient(135deg, rgba(255,255,255,0.95), rgba(248,251,255,0.9))",
                    "backdropFilter": "blur(10px)",
                },
            ),
        ],
        style={"padding": "6px"},
    )

# ════════════════════════════════════════════════════════════════════════════
# LIST CARD RENDERER  — portal-aware action buttons
# ════════════════════════════════════════════════════════════════════════════

def _build_accounts_tree(rows: list[dict]) -> list[dict]:
    """Turns fn_accounts_hierarchy's flat depth-first row list into a
    nested {row, children} tree. Relies on the rows already being in
    depth-first order (guaranteed by that function's own sort_path
    ORDER BY) — for any row at depth D, its parent is always the most
    recently seen row at depth D-1, since depth-first traversal always
    finishes emitting a node's own row immediately before descending into
    its first child."""
    roots: list[dict] = []
    children_at_depth: dict[int, list[dict]] = {-1: roots}
    for r in rows:
        row_dict = r.to_dict(include_calculated=True) if hasattr(r, "to_dict") else dict(r)
        depth = row_dict.get("depth") or 0
        node = {"row": row_dict, "children": []}
        parent_children = children_at_depth.get(depth - 1, roots)
        parent_children.append(node)
        children_at_depth[depth] = node["children"]
    return roots


def _fmt_account_amount(v) -> str:
    if v is None:
        return "—"
    v = float(v)
    sign = "-" if v < 0 else ""
    return f"{sign}₹{abs(v):,.2f}"


# ════════════════════════════════════════════════════════════════════════════
# FINANCIAL STATEMENTS — shared presentation vocabulary
# ════════════════════════════════════════════════════════════════════════════
# The 6-Statements card renders six very different row shapes (asset register,
# investment register, WDV schedule, income/expenditure, equity funds, balance
# sheet) through three separate preview builders plus a fourth HTML string
# builder for print/PDF/email. Every one of them used to invent its own
# number, date and colour rules, which is why the six sections of a single
# report ended up looking like six different reports. The helpers below are the
# one place those rules live, so all seven builders agree by construction.
#
#   dates     — dd/mm/yyyy everywhere (app-wide convention, see
#               _format_date_entry), no time component, "—" when absent
#   currency  — ₹ with thousands separators and 2 decimals, "₹0.00" for a true
#               zero, "—" for a missing value
#   nature    — Dr-natured values red, Cr-natured values green, following the
#               long-standing Indian chart-of-accounts convention of printing
#               debit balances in red ink and credit balances in black/green
#   mutuality — plain coloured text (no badges), so the column reads as data
#               rather than as a status pill

_FIN_NAVY = "#15304f"
_FIN_DR = "#c0392b"          # Dr-natured (debit) balances
_FIN_CR = "#1e7e34"          # Cr-natured (credit) balances
_FIN_NIL = "#8a8f98"         # nil / not-applicable values
_FIN_TEXT = "#33383f"        # ordinary label text
_FIN_ZEBRA = "#fafbfd"       # alternating row tint
_FIN_RULE = "#e3e8ef"        # hairline borders

_FIN_CELL_BASE = {
    "fontSize": "12px",
    "padding": "6px 10px",
    "verticalAlign": "middle",
    # tabular figures keep the decimal points lined up down a column, which
    # is what makes a wide currency table look like a statement instead of
    # a grid of unrelated numbers
    "fontVariantNumeric": "tabular-nums",
    "fontFeatureSettings": "'tnum' 1",
    "whiteSpace": "nowrap",
    "border": "none",
}

_FIN_TH_STYLE = {
    "fontSize": "10px",
    "fontWeight": "700",
    "color": "#ffffff",
    "background": _FIN_NAVY,
    "textTransform": "uppercase",
    "letterSpacing": "0.5px",
    "padding": "8px 10px",
    "verticalAlign": "middle",
    "whiteSpace": "nowrap",
    "border": "none",
}


def _fin_cell(align="left", color=None, weight=None, background=None,
              indent=0, pad=None):
    """Build the single body-cell style every 6-Statements table shares."""
    st = dict(_FIN_CELL_BASE)
    st["textAlign"] = align
    if color:
        st["color"] = color
    if weight:
        st["fontWeight"] = weight
    if background:
        st["background"] = background
    if indent:
        st["paddingLeft"] = f"{10 + indent * 14}px"
    if pad:
        st["padding"] = pad
    return st


def _fin_th(label, align="left", width=None):
    st = dict(_FIN_TH_STYLE)
    st["textAlign"] = align
    if width:
        st["width"] = width
    return html.Th(label, style=st)


def _fin_money(v):
    """Currency cell text: '-₹1,234.56' / '₹1,234.56' / '₹0.00' / '—'."""
    if v is None or v == "":
        return "—"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "—"
    sign = "-" if f < 0 else ""
    return f"{sign}₹{abs(f):,.2f}"


def _fin_date(v):
    """Date cell text in dd/mm/yyyy; '—' when absent."""
    if v is None or v == "":
        return "—"
    return _format_date_entry(v)


def _fin_pct(v):
    if v is None or v == "":
        return "—"
    try:
        return f"{float(v):g}%"
    except (TypeError, ValueError):
        return "—"


def _fin_nature_color(nature):
    """Colour for an account's value by Dr/Cr nature (green = Cr, red = Dr)."""
    if not nature:
        return None
    return _FIN_CR if str(nature).strip().lower().startswith("cr") else _FIN_DR


def _fin_nature_of(row: dict, fallback_section_map=None):
    """
    Best-effort Dr/Cr nature of a row's account.

    Resolution order:
      1. an explicit drcr_account / drcr / nature column (balance sheet rows
         come straight off fn_fy_closing_report, which carries it)
      2. statement_section, mapped through the statutory presentation
         (Income and Liabilities/Equity are Cr; Expenditure and Assets are Dr)
      3. an explicit fallback the caller supplies for a column whose nature is
         fixed by construction even though the row itself carries no marker
    Returns "Dr", "Cr" or None when the nature is genuinely unknown.
    """
    for key in ("drcr_account", "drcr", "dr_cr", "nature"):
        val = (row or {}).get(key)
        if val:
            return "Cr" if str(val).strip().lower().startswith("cr") else "Dr"

    section = str((row or {}).get("statement_section") or "").strip().lower()
    if section:
        if fallback_section_map and section in fallback_section_map:
            return fallback_section_map[section]
        if section in ("income", "liability", "liabilities", "equity",
                       "capital", "surplus", "surplus/deficit"):
            return "Cr"
        if section in ("expenditure", "expense", "asset", "assets"):
            return "Dr"
    return None


def _fin_stat_of(row: dict):
    """
    The statutory head a Balance Sheet account is mapped to, as
    (head_code, head_label), or None when the account has no mapping.

    fn_fy_closing_report already returns statutory_head_code /
    statutory_head_label / statutory_statement_section /
    statutory_display_order for every row — they were simply never rendered
    on the card. The Excel export *did* use them (financial_statements_
    export.py groups by head and prints the label), so before this the same
    account appeared as "Sinking Fund Reserve" on screen and "Interest-Free
    Maintenance Security Corpus" in the downloaded workbook. Surfacing the
    head as a caption on each balance-sheet line makes the two agree.

    Returns None when unmapped, when the label is blank, or when the label is
    just the account's own name restated — in that last case a caption would
    add noise without adding information.
    """
    if not row:
        return None
    code = (row.get("statutory_head_code") or "").strip()
    label = (row.get("statutory_head_label") or "").strip()
    if not label:
        return None
    name = (row.get("account_name") or "").strip()
    if name and label.lower() == name.lower():
        return None
    return (code or None, label)


def _fin_value_color(v, nature):
    """Colour a currency cell: nature first, nil value muted, else inherit."""
    if v is None or v == "":
        return _FIN_NIL
    try:
        if float(v) == 0:
            return _FIN_NIL
    except (TypeError, ValueError):
        return _FIN_NIL
    return _fin_nature_color(nature) or _FIN_TEXT


def _fin_mutuality_cell(nature):
    """
    Mutuality as coloured text, not a badge — Mutual green, Non-Mutual red,
    unknown muted. Same meaning as the old badge, but it sits in the row like
    any other value instead of interrupting the numeric rhythm.
    """
    if not nature:
        return html.Span("—", style={"color": _FIN_NIL, "fontSize": "11px"})
    if "non" in str(nature).lower():
        return html.Span(
            "Non-Mutual",
            style={"fontSize": "11px", "fontWeight": "600",
                   "color": _FIN_DR, "whiteSpace": "nowrap"})
    return html.Span(
        "Mutual",
        style={"fontSize": "11px", "fontWeight": "600",
               "color": _FIN_CR, "whiteSpace": "nowrap"})


def _fin_section_title(num, title, note=None):
    """Numbered section heading shared by all six statements."""
    kids = [
        html.Span(f"{num}", style={
            "display": "inline-flex", "alignItems": "center",
            "justifyContent": "center", "minWidth": "20px", "height": "20px",
            "padding": "0 5px", "borderRadius": "5px",
            "background": _FIN_NAVY, "color": "#fff",
            "fontSize": "10px", "fontWeight": "700", "marginRight": "8px",
        }),
        html.Span(title, style={"fontSize": "12.5px", "fontWeight": "700",
                                "color": _FIN_NAVY, "letterSpacing": "0.2px"}),
    ]
    if note:
        kids.append(html.Span(note, style={
            "fontSize": "10px", "color": _FIN_NIL, "fontStyle": "italic",
            "marginLeft": "10px"}))
    return html.Div(kids, style={
        "display": "flex", "alignItems": "center", "flexWrap": "wrap",
        "marginTop": "22px", "marginBottom": "8px", "paddingBottom": "6px",
        "borderBottom": f"2px solid {_FIN_NAVY}22",
    })


def _fin_footnote(text):
    return html.Div(text, style={
        "fontSize": "10px", "color": _FIN_NIL, "fontStyle": "italic",
        "marginTop": "4px", "marginBottom": "10px", "lineHeight": "1.5",
    })


def _render_account_tree_node(node: dict, entity: str) -> html.Details:
    """One <details>/<summary> tree node, recursing into node['children'].
    Reuses the same {"type": "list-row", "entity": entity, "pk": ...}
    click target every other list card's table row already uses for
    navigation (see the html.Tr construction earlier in this file) — the
    existing drilldown_callbacks.py handler for that pattern needs no
    changes to work here too, since it only cares about the id shape, not
    which component fired it."""
    r = node["row"]
    depth = r.get("depth") or 0
    children = node["children"]
    pk_val = str(r.get("id") or "0")

    label_bits = [
        html.Span(r.get("tab_name") or r.get("name") or "", style={"fontWeight": "700"}),
        html.Span(f"  {r.get('name') or ''}", style={"color": "#8a97a8", "fontSize": "11px"}),
    ]
    if r.get("has_bf"):
        label_bits.append(dbc.Badge("BF", color="info", className="ms-2",
                                     style={"fontSize": "9px"}))
    if r.get("is_depreciable"):
        label_bits.append(dbc.Badge("Dep", color="secondary", className="ms-1",
                                     style={"fontSize": "9px"}))

    summary = html.Summary(
        html.Div([
            html.Div(label_bits, style={"display": "flex", "alignItems": "center"}),
            html.Small(_fmt_account_amount(r.get("current_balance")),
                       style={"color": "#15304f", "fontWeight": "600"}),
        ], style={"display": "flex", "justifyContent": "space-between",
                  "alignItems": "center", "gap": "10px"}),
        id={"type": "list-row", "entity": entity, "pk": pk_val},
        n_clicks=0,
        style={"cursor": "pointer", "padding": "5px 8px", "borderRadius": "6px",
               "listStyle": "none"},
    )

    body = [summary]
    if children:
        body.append(html.Div(
            [_render_account_tree_node(c, entity) for c in children],
            style={"paddingLeft": "18px",
                   "borderLeft": "1px dashed rgba(120,148,181,0.3)",
                   "marginLeft": "6px"},
        ))

    return html.Details(
        body,
        open=(depth < 2),  # root + first level expanded by default; deeper nodes collapsed
        style={"marginBottom": "1px"},
    )


def render_accounts_tree_card(title: str, icon: str, rows: list[dict], entity: str,
                               total_rows: int, header_right: list) -> html.Div:
    """TreeView for the Accounts list card — parent/child nodes nested by
    fn_accounts_hierarchy's depth column, native <details>/<summary>
    (zero extra JS/CSS dependency — every browser supports these
    natively) rather than a third-party tree-view package. No pagination:
    the whole chart of accounts (a few dozen rows, typically) renders at
    once, since a tree doesn't nest sensibly across a page boundary."""
    tree = _build_accounts_tree(rows)
    if not tree:
        body_content = html.Div([
            html.I(className="fas fa-inbox me-2", style={"color": "#ccc", "fontSize": "20px"}),
            html.Div("No accounts found", style={"color": "#aaa", "fontSize": "13px", "marginTop": "4px"}),
        ], className="text-center", style={"padding": "28px 0"})
    else:
        body_content = html.Div([_render_account_tree_node(n, entity) for n in tree])

    return html.Div([
        html.Div(
            html.Div([
                html.Div([
                    html.I(className=f"fas {icon} me-2", style={"color": COLORS["primary"]}),
                    html.Strong(title, style={"fontSize": "13px"}),
                    dbc.Badge(str(total_rows), color="primary", className="ms-2",
                              style={"fontSize": "10px"}),
                ], style={"display": "flex", "alignItems": "center"}),
                html.Div(header_right,
                         style={"display": "flex", "alignItems": "center",
                                "gap": "6px", "flexWrap": "wrap"}),
            ], style={"display": "flex", "justifyContent": "space-between",
                      "alignItems": "center", "flexWrap": "wrap", "gap": "8px"}),
            style={"padding": "10px 16px",
                   "background": "linear-gradient(180deg,rgba(255,255,255,0.85),rgba(248,251,255,0.95))"},
        ),
        html.Div(body_content, style={"padding": "12px 16px", "maxHeight": "560px",
                                       "overflowY": "auto"}),
    ], style={
        "borderRadius": "16px",
        "border": "1px solid rgba(255,255,255,0.65)",
        "boxShadow": "0 10px 30px rgba(15,23,42,0.08)",
        "overflow": "hidden",
    })


def render_list_card(card_id: str, title: str, icon: str,
                      columns: list[dict], rows: list[dict],
                      entity: str, page: int = 1, total_rows: int = 0,
                      page_size: int = 15, auth_data: dict | None = None,
                      filters: dict | None = None,
                      sort: dict | None = None,
                      col_filters: dict | None = None,
                      filter_options: dict | None = None,
                      fy_options: list[int] | None = None,
                      selected_fy: int | None = None,
                      month_options: list[dict] | None = None,
                      selected_month: int | None = None,
                      account_options: list[dict] | None = None,
                      selected_account_id: int | None = None,
                      search: str | None = None) -> html.Div:

    auth_data  = auth_data or {}
    role  = auth_data.get("role", "guest")
    auth_data.get("society_id")

    sort = sort or {}
    sort_col   = sort.get("column")
    sort_dir   = (sort.get("direction") or "asc").lower()
    col_filters = {k: v for k, v in (col_filters or {}).items() if v not in (None, "")}

    # ── Resolve permissions for this role × entity ─────────────────────────
    allowed = _perms_for(role, entity, auth_data.get("user_type"))
    # cashbook/ledger rows are paired display constructs from
    # fn_cashbook_paired_v3 / fn_account_ledger_fy — they carry no single
    # `id` column, so a per-row View/Edit/Delete button would resolve to
    # pk="0" for every row and silently open the same (wrong) profile
    # each time. These two are read-only reports; row-level actions never
    # made sense for them. `allowed` (unmodified) still drives header-level
    # actions like the "New" shortcut on cashbook.
    row_actions_allowed = allowed if entity not in ("cashbook", "ledger") else set()
    hidden = _context_hidden_fields(filters)
    visible_columns = [
        c for c in columns
        if (c.get("field") or c.get("name") or "") not in hidden
        and _field_visible(entity, c.get("field") or c.get("name") or "", role)
    ]
    # A raw foreign-key column (entity_id, acc_id ...) is displayed as its human name (see _display_value),
    # so listing it next to the name column shows the same value twice. Keep the name column only.
    _present = {(c.get("field") or c.get("name") or "") for c in visible_columns}
    visible_columns = [
        c for c in visible_columns
        if _FK_HUMAN_ALIASES.get(c.get("field") or c.get("name") or "") not in _present
    ]
    total_pages = max(1, -(-total_rows // page_size))

    # ── Header row (sortable) ──────────────────────────────────────────────
    header_cells = []
    filter_cells = []
    for c in visible_columns:
        field_key = c.get("field") or c.get("name") or ""
        col_label = c.get("label") or c.get("name") or field_key.title()

        # Sort indicator: active column shows ▲/▼, others show a faint ⇅ hint
        is_sorted = (sort_col == field_key)
        if is_sorted:
            arrow = "▲" if sort_dir == "asc" else "▼"
            arrow_style = {"color": COLORS["primary"], "fontSize": "10px",
                           "marginLeft": "4px", "fontWeight": "700"}
        else:
            arrow = "⇅"
            arrow_style = {"color": "#c2cdda", "fontSize": "10px",
                           "marginLeft": "4px", "fontWeight": "400"}
        indicator = html.Span(arrow, style=arrow_style)

        header_cells.append(html.Th(
            html.Div([
                html.Span(col_label),
                indicator,
            ], style={"display": "flex", "alignItems": "center",
                      "gap": "2px", "cursor": "pointer",
                      "whiteSpace": "nowrap"}),
            id={"type": "list-sort", "entity": entity, "column": field_key},
            n_clicks=0,
            style={
                "fontSize": "11px", "fontWeight": "700", "color": "#7d8ea3",
                "padding": "10px 8px", "userSelect": "none",
                "background": "rgba(248,251,255,0.97)",
            },
        ))

        # Per-column filter dropdown: "All" + distinct values for this column
        opts = [{"label": "All", "value": "__ALL__"}]
        for v in (filter_options or {}).get(field_key, []):
            opts.append({"label": str(v), "value": str(v)})
        cur_val = col_filters.get(field_key)
        filter_cells.append(html.Td(
            dcc.Dropdown(
                id={"type": "list-filter", "entity": entity, "column": field_key},
                options=opts,
                value=cur_val if cur_val else "__ALL__",
                clearable=False,
                searchable=False,
                style={"fontSize": "11px", "width": "100%"},
            ),
            style={"padding": "4px 6px", "background": "#f4f7fb"},
        ))

    if row_actions_allowed:
        header_cells.append(html.Th("Actions", style={
            "fontSize": "11px", "fontWeight": "700", "color": "#7d8ea3",
            "padding": "10px 8px",
        }))
        filter_cells.append(html.Td(
            "", style={"padding": "4px 6px", "background": "#f4f7fb"}))

    body_rows = []
    for row in rows:
        row_dict = (row.to_dict(include_calculated=True)
                    if hasattr(row, "to_dict") else dict(row))
        # The row's key is the entity's PK_MAP column, not always "id": To Do tasks are keyed by task_key
        # ("receipt:12"). Falling back to "0" for them made every row/eye click resolve to no record, so nothing opened.
        pk_val = str(row_dict.get(PK_MAP.get(entity, "id")) or row_dict.get("id") or row_dict.get("ID") or "0")

        cells = []
        for c in visible_columns:
            field_key = c.get("field") or c.get("name") or ""
            val = _display_value(field_key, row_dict)
            fmt = c.get("format")
            is_formatted = False
            if fmt in _FIELD_FORMATTERS and val is not None:
                val = _FIELD_FORMATTERS[fmt](val)
                is_formatted = True  # val is now a Dash component — don't re-coerce below

            # Highlight the winning choice once a poll's results are
            # declared — winning_choice comes from fn_polls_list and is
            # NULL on a tie/no votes, so nothing gets highlighted then.
            is_winning_choice = False
            if entity == "polls" and field_key.startswith("choice_") and val not in (None, ""):
                try:
                    choice_num = int(field_key.rsplit("_", 1)[1])
                except (ValueError, IndexError):
                    choice_num = None
                is_winning_choice = (
                    row_dict.get("status") == "results_declared"
                    and choice_num is not None
                    and row_dict.get("winning_choice") == choice_num
                )

            if is_formatted:
                pass
            elif is_winning_choice:
                val = html.Span(
                    [html.I(className="fas fa-trophy me-1", style={"color": "#e6a817"}),
                     _humanize_string(str(val))],
                    style={"color": "#17976e", "fontWeight": "800"},
                )
                is_formatted = True
            elif isinstance(val, bool):
                val = html.Span(
                    ["✓" if val else "✗"],
                    style={"color": "#17976e" if val else "#de5c52", "fontWeight": "700"},
                )
            elif isinstance(val, (date, datetime)):
                val = _format_datetime(val)
            elif val is None:
                val = "—"
            elif isinstance(val, str):
                val = _humanize_string(val)
            else:
                val = str(val)
            td_kwargs = {}
            if entity == "cashbook":
                # Cr-side cells open the Cr account's ledger, Dr-side cells the Dr account's (B/F and C/F rows
                # carry no account id and stay inert). The id is unique per cell: the same account repeats
                # down the list, and Dash rejects duplicate component ids.
                _side = "cr" if field_key.startswith("cr_") else ("dr" if field_key.startswith("dr_") else None)
                _acc = row_dict.get(f"{_side}_acc_id") if _side else None
                if _acc:
                    td_kwargs = {
                        "id": {"type": "cb-account", "side": _side, "acc": str(_acc), "row": len(body_rows)},
                        "n_clicks": 0,
                        "title": f"Open {'Cr' if _side == 'cr' else 'Dr'} account ledger",
                    }
            cells.append(html.Td(val, style={
                "fontSize": "12px", "verticalAlign": "middle", "padding": "8px 8px",
                **({"cursor": "pointer"} if td_kwargs else {}),
            }, **td_kwargs))

        # ── Action buttons scoped by portal permissions ──────────────────
        if row_actions_allowed:
            action_btns = []

            # "view" button is always shown when an actions column is present —
            # it is now the sole way to open a profile since html.Tr no longer
            # carries n_clicks (removing the bubbling conflict with delete/edit).
            action_btns.append(dbc.Button(
                html.I(className="fas fa-eye"),
                id={"type": "list-view", "entity": entity, "pk": pk_val},
                size="sm", color="info", outline=True,
                title="View details",
                style={"fontSize": "11px", "padding": "3px 7px",
                       "borderRadius": "7px"},
            ))

            if "edit" in row_actions_allowed:
                action_btns.append(dbc.Button(
                    html.I(className="fas fa-edit"),
                    id={"type": "list-edit", "entity": entity, "pk": pk_val},
                    size="sm", color="primary", outline=True,
                    title="Edit record",
                    style={"fontSize": "11px", "padding": "3px 7px",
                           "borderRadius": "7px"},
                ))

            if "delete" in row_actions_allowed:
                _delete_label = to_singular(entity).replace("_", " ")
                # NOTE: dcc.ConfirmDialogProvider's popup silently fails to
                # appear when wrapping a dbc.Button (open dash-bootstrap-
                # components bug — the click sinks straight to n_clicks
                # instead of surfacing the browser confirm). We use a plain
                # html.Button styled with the equivalent Bootstrap utility
                # classes ("btn btn-sm btn-outline-danger") so it looks and
                # behaves identically to the dbc.Button used elsewhere in
                # this row, while remaining compatible with ConfirmDialogProvider.
                action_btns.append(dcc.ConfirmDialogProvider(
                    children=html.Button(
                        html.I(className="fas fa-trash-alt"),
                        className="btn btn-sm btn-outline-danger",
                        title="Delete record",
                        style={"fontSize": "11px", "padding": "3px 7px",
                               "borderRadius": "7px"},
                    ),
                    id={"type": "list-delete", "entity": entity, "pk": pk_val},
                    message=(
                        "Start a reversal of this entry? You will be asked for a reason, and a checker must sign it "
                        "before anything is reversed. A confirmed entry is reversed in the ledger (a reversal entry "
                        "is posted); it is not erased."
                        if entity in ("receipts", "expenses")
                        else f"Delete this {_delete_label}? This cannot be undone."
                    ),
                ))

            if entity == "receipts" and role == "admin" and row_dict.get("status") == "pending":
                action_btns.append(dbc.Button(
                    html.I(className="fas fa-check"),
                    id={"type": "list-confirm", "entity": entity, "pk": pk_val},
                    size="sm", color="success", outline=True,
                    title="Confirm receipt",
                    style={"fontSize": "11px", "padding": "3px 7px",
                           "borderRadius": "7px"},
                ))

            if entity == "receivables" and role == "admin" and row_dict.get("status") == "unverified":
                bg_id = row_dict.get("bill_group_id")
                if bg_id:
                    action_btns.append(dbc.Button(
                        html.I(className="fas fa-check"),
                        id={"type": "list-confirm-bill-group", "entity": entity, "pk": str(bg_id)},
                        size="sm", color="success", outline=True,
                        title="Confirm bill group",
                        style={"fontSize": "11px", "padding": "3px 7px",
                               "borderRadius": "7px"},
                    ))
                    action_btns.append(dbc.Button(
                        html.I(className="fas fa-times"),
                        id={"type": "list-reject-bill-group", "entity": entity, "pk": str(bg_id)},
                        size="sm", color="danger", outline=True,
                        title="Reject bill group",
                        style={"fontSize": "11px", "padding": "3px 7px",
                               "borderRadius": "7px"},
                    ))

            # "Reconcile" — bank statement matching (bank_reconcile_callbacks.py).
            # Shown for any unreconciled receipt/expense row, regardless of
            # payment mode (2026-09 decision: reconciliation isn't limited to
            # mode='bank'). Opens the picker modal listing candidate
            # bank_statement_lines for this row's amount/date rather than
            # navigating — same non-navigating pattern as the QR modal
            # trigger, so it doesn't go through the main drilldown router.
            if entity in ("receipts", "expenses") and role == "admin" and not row_dict.get("reconciled_at"):
                action_btns.append(dbc.Button(
                    html.I(className="fas fa-link"),
                    id={"type": "list-reconcile", "entity": entity, "pk": pk_val},
                    size="sm", color="warning", outline=True,
                    title="Reconcile against bank statement",
                    style={"fontSize": "11px", "padding": "3px 7px",
                           "borderRadius": "7px"},
                ))

            # ── Quick-action buttons derived from PROFILE_ACTIONS ──
            # These let users perform logical actions directly from the
            # list card without opening the profile first.
            entity_actions = PROFILE_ACTIONS.get(entity, [])
            for act in entity_actions:
                act_id = act.get("action_id", "")
                act_roles = act.get("roles")
                if act_roles and role not in act_roles:
                    continue
                if not _action_visible(row_dict, act):
                    continue
                # Skip actions that already have dedicated buttons above
                if act_id in ("edit", "delete", "view"):
                    continue
                # Skip actions that are purely profile-scoped (no navigation
                # or server-side action that makes sense at list level)
                # All remaining actions are rendered as quick-action buttons.
                act_label = act.get("label", act_id)
                act_color = act.get("color", "primary")
                act_icon = act.get("icon", "fa-bolt")
                action_btns.append(dbc.Button(
                    [html.I(className=f"fas {act_icon} me-1"), act_label],
                    id={"type": "profile-action", "entity": entity,
                        "pk": pk_val, "action": act_id,
                        "target": act.get("target_card") or ""},
                    size="sm", color=act_color, outline=True,
                    title=act_label,
                    style={"fontSize": "10px", "padding": "2px 6px",
                           "borderRadius": "7px"},
                ))

            cells.append(html.Td(
                html.Div(action_btns, style={"display": "flex", "gap": "4px",
                                             "flexWrap": "nowrap"}),
                style={"padding": "6px 8px", "verticalAlign": "middle"},
            ))

        if entity == "cashbook":
            # Paired Cr/Dr display row: it has no single record to open, the cells above do the clicking.
            body_rows.append(html.Tr(cells, style={"transition": "background 0.12s ease"}))
        else:
            body_rows.append(
                html.Tr(
                    cells,
                    id={"type": "list-row", "entity": entity, "pk": str(pk_val)},
                    n_clicks=0,
                    style={"transition": "background 0.12s ease"},
                )
            )

    # Ledger row highlighting: BF in yellow, closing in green, negative balance in red.
    # fn_account_ledger_fy returns row_type ('bf' | 'txn' |
    # 'full_depreciation' | 'half_depreciation' | 'closing') and
    # particulars like 'Balance B/F' / 'Balance C/F -> X' — NOT an
    # is_closing boolean or the literal string 'Brought Forward' that this
    # block checked for previously, which meant the highlighting never
    # actually fired.
    if entity == "ledger" and rows:
        for i, row in enumerate(rows):
            if i >= len(body_rows):
                break
            row_dict = (row.to_dict(include_calculated=True)
                        if hasattr(row, "to_dict") else dict(row))
            row_type = row_dict.get("row_type")
            balance = float(row_dict.get("balance") or 0)
            if row_type == "closing":
                body_rows[i].style = {"backgroundColor": "#d4edda", "fontWeight": "700"}
            elif balance < 0:
                body_rows[i].style = {"backgroundColor": "#f8d7da"}
            elif row_type == "bf":
                body_rows[i].style = {"backgroundColor": "#fff3cd"}
            elif row_type in ("full_depreciation", "half_depreciation", "depreciation"):
                body_rows[i].style = {"backgroundColor": "#e2e3ff"}

    # Cashbook B/F ('CiH' opening) in yellow, C/F ('CiH' closing) in green.
    # Two shapes to detect (2026-08): the Month Selector view tags these
    # with row_type='bf'/'closing' (_shape_cashbook_month_rows() in
    # loaders.py); the whole-FY view (no month selected) gets them
    # straight from fn_cashbook_paired_v3 itself now, with no row_type at
    # all — detected there by cr_account_name/dr_account_name == 'CiH'
    # instead, matching the same detection drilldown_callbacks.py's
    # sort/filter path uses to keep these rows pinned.
    if entity == "cashbook" and rows:
        for i, row in enumerate(rows):
            if i >= len(body_rows):
                break
            row_dict = (row.to_dict(include_calculated=True)
                        if hasattr(row, "to_dict") else dict(row))
            row_type = row_dict.get("row_type")
            if row_type == "bf" or row_dict.get("cr_account_name") == "CiH":
                body_rows[i].style = {"backgroundColor": "#fff3cd", "fontWeight": "700"}
            elif row_type == "closing" or row_dict.get("dr_account_name") == "CiH":
                body_rows[i].style = {"backgroundColor": "#d4edda", "fontWeight": "700"}
        

    if not body_rows:
        span = len(columns) + (1 if row_actions_allowed else 0)
        # FY / month / account selections are filters too — they are stored
        # outside col_filters and read into the loader query, so a list
        # emptied by one of them must not claim "nothing recorded yet".
        has_active_filters = bool(
            (search or "").strip() or col_filters
            or selected_fy or selected_month or selected_account_id
        )
        if has_active_filters:
            empty_message = "No records match your search or filters"
            empty_action = dbc.Button(
                "Clear search and filters",
                id={"type": "empty-action", "entity": entity, "action": "clear"},
                n_clicks=0,
                size="sm",
                color="secondary",
                outline=True,
                className="mt-2",
            )
        elif "new" in allowed:
            empty_message = f"No {title.lower()} recorded yet"
            empty_action = dbc.Button(
                [html.I(className="fas fa-plus me-1"), "Create the first record"],
                id={"type": "empty-action", "entity": entity, "action": "new"},
                n_clicks=0,
                size="sm",
                color="primary",
                className="mt-2",
            )
        else:
            empty_message = "No records are available"
            empty_action = None
        body_rows = [html.Tr(html.Td(
            html.Div([
                html.I(className="fas fa-inbox me-2",
                       style={"color": "#ccc", "fontSize": "20px"}),
                html.Div(empty_message,
                         style={"color": "#aaa", "fontSize": "13px",
                                "marginTop": "4px"}),
                empty_action,
            ], className="text-center", style={"padding": "28px 0"}),
            colSpan=span,
        ))]

    # ── Card header (title + New button + search) ────────────────────────
    header_right = []

    # "New" button — only when role has 'new' permission
    if "new" in allowed:
        new_target = f"form_{to_singular(entity)}_new"
        # Special cases
        _new_target_map = {
            "receipts": "form_receipt_new",
            "expenses": "form_expense_new",
            "cashbook": "form_receipt_new",
        }
        new_target = _new_target_map.get(entity, new_target)

        header_right.append(dbc.Button(
            [html.I(className="fas fa-plus me-1"), "New"],
            id={"type": "btn-new", "entity": entity},
            size="sm", color="success", outline=True,
            style={"fontSize": "11px", "borderRadius": "8px",
                   "fontWeight": "600"},
        ))

        # "Bulk Enroll" — Excel upload for the enroll-tab entities.
        # Uses the single global modal in app_shell.py (see
        # bulk_enroll_callbacks.py), not a per-card component, so it's just
        # a plain button id here — no pattern-matching MATCH/ALL needed.
        if entity in ("apartments", "vendors", "security", "apartment_users", "assets", "supervisor", "staff", "users", "team"):
            header_right.append(dbc.Button(
                [html.I(className="fas fa-file-excel me-1"), "Bulk Enroll"],
                id={"type": "btn-bulk-enroll", "entity": entity},
                size="sm", color="success", outline=True,
                style={"fontSize": "11px", "borderRadius": "8px",
                       "fontWeight": "600"},
            ))

        # "Bulk Reconcile" — Excel bank statement upload against
        # receipts/expenses. Same single-global-modal pattern as Bulk
        # Enroll above (see bank_reconcile_callbacks.py).
        if entity in ("receipts", "expenses"):
            header_right.append(html.Div(
                html.Small(
                    [html.I(className="fas fa-info-circle me-1"), "Tip: click “Bulk Reconcile” to upload a bank statement, or “Reconcile” on a row to match a single line."],
                    style={"color": "#7d8ea3", "fontSize": "11px", "marginBottom": "2px", "display": "block"},
                ),
                style={"marginRight": "6px", "display": "flex", "alignItems": "center"},
            ))
            header_right.append(dbc.Button(
                [html.I(className="fas fa-file-invoice-dollar me-1"), "Bulk Reconcile"],
                id={"type": "btn-bulk-reconcile", "entity": entity},
                size="sm", color="warning", outline=True,
                style={"fontSize": "11px", "borderRadius": "8px",
                       "fontWeight": "600"},
            ))
            # Post Unmatched (Fixs 1-3) — admin only
            if role in ("admin", "master"):
                header_right.append(dbc.Button(
                    [html.I(className="fas fa-arrow-down me-1"), "Post Unmatched"],
                    id={"type": "btn-post-unmatched", "entity": entity},
                    size="sm", color="success", outline=True,
                    style={"fontSize": "11px", "borderRadius": "8px",
                           "fontWeight": "600"},
                ))
                header_right.append(dbc.Button(
                    [html.I(className="fas fa-trash me-1"), "Delete Unreconciled"],
                    id={"type": "btn-delete-unreconciled", "entity": entity},
                    size="sm", color="danger", outline=True,
                    style={"fontSize": "11px", "borderRadius": "8px",
                           "fontWeight": "600"},
                ))

    # FY select + "Export" button for Cashbook / Ledger — these two are the
    # entities whose underlying query is itself FY-scoped (see
    # drilldown_callbacks.py's `list_` branch, which resolves fy_options /
    # selected_fy and merges financial_year into `filters` before the SQL
    # call). The dropdown here is the only place that FY can be changed —
    # previously there was none; both views silently defaulted to the
    # current FY with no way to look at a prior year on-screen (the plain
    # XLSX buttons below export whatever page is currently on-screen,
    # not a full-FY workbook in the CB2025-2026.xlsx reference layout,
    # which is what the dedicated Export button produces instead).
    if entity in ("cashbook", "ledger") and fy_options:
        # Ledger Account selector — lets you switch which account's ledger
        # is showing directly from the card header, instead of only ever
        # being reachable by navigating back to Settings > Accounts and
        # drilling into a specific account's profile each time (the only
        # path that previously set filters["account_id"] at all — see
        # registry.py's profile_account "show_ledger" action). Indented by
        # depth (fn_accounts_hierarchy's tree order) so the flat <select>
        # still reads hierarchically even though a dropdown can't nest.
        if entity == "ledger" and account_options:
            header_right.append(dbc.Select(
                id={"type": "list-account-select", "entity": entity},
                options=[
                    {"label": ("\u00A0\u00A0" * a["depth"]) + a["label"], "value": a["id"]}
                    for a in account_options
                ],
                value=selected_account_id,
                size="sm",
                style={"width": "170px", "fontSize": "11px",
                       "borderRadius": "8px", "display": "inline-block"},
            ))
        header_right.append(dbc.Select(
            id={"type": "list-fy-select", "entity": entity},
            options=[{"label": f"FY {fy}-{str(fy + 1)[-2:]}", "value": fy}
                     for fy in fy_options],
            value=selected_fy,
            size="sm",
            style={"width": "110px", "fontSize": "11px",
                   "borderRadius": "8px", "display": "inline-block"},
        ))
        # Month Selector — cashbook only (ledger is a whole-FY account view,
        # not month-scoped). Narrows fn_cashbook_month_page to one calendar
        # month so month_opening_balance/month_closing_balance ('CiH' B/F
        # and C/F) can be computed and shown per the CB2025-2026.xlsx
        # reference layout — see loaders.py's cashbook branch and
        # _shape_cashbook_month_rows(). Includes a blank "All months"
        # option to fall back to the plain whole-FY fn_cashbook_paired_v3
        # view (no B/F/C/F rows, just the flat paired list).
        if entity == "cashbook" and month_options:
            header_right.append(dbc.Select(
                id={"type": "list-month-select", "entity": entity},
                options=[{"label": "All months", "value": ""}] + [
                    {"label": m["label"], "value": m["value"]} for m in month_options
                ],
                value=selected_month if selected_month else "",
                size="sm",
                style={"width": "100px", "fontSize": "11px",
                       "borderRadius": "8px", "display": "inline-block"},
            ))
        export_label = "Export Cashbook" if entity == "cashbook" else "Export Ledger"
        header_right.append(dbc.Button(
            [html.I(className="fas fa-file-excel me-1"), export_label],
            id={"type": "btn-fy-export", "entity": entity},
            size="sm", color="primary", outline=True,
            disabled=(entity == "ledger" and not (filters or {}).get("account_id")),
            title=("Open an account's ledger first" if entity == "ledger"
                   and not (filters or {}).get("account_id") else None),
            style={"fontSize": "11px", "borderRadius": "8px",
                   "fontWeight": "600"},
        ))
        header_right.append(dcc.Download(id={"type": "fy-export-trigger", "entity": entity}))

    header_right += [
        dbc.Input(
            id={"type": "list-search", "entity": entity},
            placeholder="Search…", size="sm", debounce=True,
            # fn_cashbook_month_page (Month Selector active) has no
            # p_search param — see loaders.py's cashbook branch — so the
            # box is disabled rather than silently accepting text that
            # does nothing.
            disabled=(entity == "cashbook" and bool(selected_month)),
            style={"width": "130px", "fontSize": "12px",
                   "borderRadius": "8px"},
        ),
        dbc.Button(
            [html.I(className="fas fa-download me-1"), "XLSX"],
            id={"type": "btn-xlsx-download", "entity": entity},
            size="sm", color="secondary", outline=True,
            style={"fontSize": "11px", "borderRadius": "8px"},
        ),
        dcc.Download(id={"type": "xlsx-download-trigger", "entity": entity}),
        dcc.Download(id={"type": "xls-download-trigger", "entity": entity}),
    ]

    if col_filters:
        header_right.append(dbc.Button(
            [html.I(className="fas fa-times me-1"), "Clear Filters"],
            id={"type": "list-clear-filters", "entity": entity},
            size="sm", color="warning", outline=True,
            style={"fontSize": "11px", "borderRadius": "8px", "fontWeight": "600"},
        ))

    # Accounts renders as a TreeView (parent/child nodes nested by
    # fn_accounts_hierarchy's depth), not the flat sortable/paginated
    # table every other entity uses — a chart of accounts is inherently
    # hierarchical (accounts.parent_account_id), and a flat table with a
    # "Parent" column doesn't convey that structure the way actual nesting
    # does. header_right (search/XLSX/New, built above) carries over
    # unchanged; only the body swaps from table+pager to tree.
    if entity == "accounts":
        return render_accounts_tree_card(title, icon, rows, entity, total_rows, header_right)

    return html.Div([
        html.Div(
            html.Div([
                html.Div([
                    html.I(className=f"fas {icon} me-2",
                           style={"color": COLORS["primary"]}),
                    html.Strong(title, style={"fontSize": "13px"}),
                    dbc.Badge(str(total_rows), color="primary",
                              className="ms-2",
                              style={"fontSize": "10px"}),
                ], style={"display": "flex", "alignItems": "center"}),
                html.Div(header_right,
                         style={"display": "flex", "alignItems": "center",
                                "gap": "6px", "flexWrap": "wrap"}),
            ], style={"display": "flex", "justifyContent": "space-between",
                      "alignItems": "center", "flexWrap": "wrap", "gap": "8px"}),
            style={"padding": "10px 16px",
                   "background": "linear-gradient(180deg,rgba(255,255,255,0.85),rgba(248,251,255,0.95))"},
        ),
        html.Div([
            html.Div(
                dbc.Table([
                    html.Thead([
                        html.Tr(header_cells,
                                style={"position": "sticky", "top": 0,
                                       "zIndex": 2,
                                       "background": "rgba(248,251,255,0.97)"}),
                        html.Tr(filter_cells,
                                style={"position": "sticky", "top": "38px",
                                       "zIndex": 1,
                                       "background": "#f4f7fb",
                                       "borderTop": "1px solid rgba(120,148,181,0.2)"}),
                    ]),
                    html.Tbody(body_rows),
                ], hover=True, responsive=True, size="sm",
                   style={"marginBottom": 0}),
                style={"overflowX": "auto", "maxHeight": "420px",
                       "overflowY": "auto"},
            ),
            # ── Pagination ──────────────────────────────────────────────
            html.Div([
                html.Small(
                    f"Showing {min((page-1)*page_size+1, total_rows)}–"
                    f"{min(page*page_size, total_rows)} of {total_rows}",
                    style={"color": "#aaa", "fontSize": "11px"},
                ),
                html.Div([
                    dbc.Button(
                        html.I(className="fas fa-chevron-left"),
                        id={"type": "list-page-prev", "entity": entity},
                        size="sm", disabled=(page <= 1),
                        style={"fontSize": "11px", "borderRadius": "8px"},
                    ),
                    html.Span(f"{page} / {total_pages}",
                              style={"padding": "0 12px", "fontSize": "12px",
                                     "fontWeight": "600", "color": "#15304f"}),
                    dbc.Button(
                        html.I(className="fas fa-chevron-right"),
                        id={"type": "list-page-next", "entity": entity},
                        size="sm", disabled=(page >= total_pages),
                        style={"fontSize": "11px", "borderRadius": "8px"},
                    ),
                ], style={"display": "flex", "alignItems": "center",
                          "gap": "4px"}),
            ], style={"display": "flex", "justifyContent": "space-between",
                      "alignItems": "center", "padding": "10px 0 0",
                      "borderTop": "1px solid rgba(120,148,181,0.1)",
                      "marginTop": "10px"}),
        ], style={"padding": "12px"}),
    ], style={
        "borderRadius": "16px",
        "border": "1px solid rgba(255,255,255,0.65)",
        "boxShadow": "0 10px 30px rgba(15,23,42,0.08)",
        "overflow": "hidden",
    })

# ════════════════════════════════════════════════════════════════════════════
# PROFILE CARD RENDERER
# ════════════════════════════════════════════════════════════════════════════

# Lifecycle stage labels for concerns_assigns.status — kept here (and mirrored
# in invite_to_callbacks.py / assign_to_callbacks.py) so the concern profile
# card can render a stage banner without a cross-module import.
# Stage legend: invited -> bid_submitted -> assigned -> accepted -> resolved -> closed
# 'declined' is a terminal opt-out, not a step in that chain, but it IS a
# value concerns_assigns.status can hold — it was missing here, so a caller
# who had declined fell through to the generic ".title()" fallback and got a
# bland blue pill with no actions explained.
_CONCERN_STAGE_LABEL = {
    "invited":       ("Invited",            "#7d8ea3"),
    "bid_submitted": ("Bid submitted",      "#1d74d8"),
    "declined":      ("Declined",           "#94a3b8"),
    "assigned":      ("Assigned",           "#e59620"),
    "accepted":      ("Accepted",           "#2563eb"),
    "resolved":      ("Resolved",           "#17976e"),
    "closed":        ("Closed",             "#64748b"),
}

_CONCERN_STATUS_BANNER = {
    "assigned": ("Assigned — work in progress", "#e59620"),
    "closed":   ("Closed — this concern is complete", "#64748b"),
}

# Stages after which a concern's content is frozen — nobody is being picked
# or worked on any more, so Invite/Assign would be meaningless.
_CONCERN_FINAL_STAGES = ("resolved", "closed")


def _concern_status_banner_text(status, assignments, role):
    """(text, colour) for the overall concern status banner.

    'open' is deliberately NOT a fixed string: it is the aggregate's bucket
    for three very different situations, and telling a caller "awaiting
    invitation/assignment" while three vendors have already bid (or while
    every invited candidate has declined) is what made the workflow feel
    stuck. Derive the wording from the actual assignment rows instead.
    """
    if status in _CONCERN_STATUS_BANNER:
        return _CONCERN_STATUS_BANNER[status]
    if status == "resolved":
        # Only admin/owner can actually close — promising vendors and
        # security a "close" they have no button for is just noise.
        if role in ("admin", "apartment"):
            return ("Resolved — ready to close", "#17976e")
        return ("Resolved — waiting for admin to close", "#17976e")
    if status == "open":
        rows = assignments or []
        if not rows:
            return ("New concern — invite a vendor to start bidding", "#de5c52")
        bids = sum(1 for a in rows if a.get("status") == "bid_submitted")
        pending = sum(1 for a in rows if a.get("status") in ("invited", "bid_submitted"))
        if pending:
            if bids:
                return (f"{bids} bid(s) received — assign someone to proceed", "#e59620")
            return (f"{pending} candidate(s) invited — waiting for bids", "#e59620")
        # Every candidate dropped out (or the only admin row was declined),
        # which puts the aggregate straight back to 'open'. Say so, otherwise
        # this looks identical to a concern nobody has looked at yet.
        return ("All candidates declined — re-invite or assign someone directly", "#de5c52")
    return ("In progress", "#1d74d8")


def _concern_team_banner_text(assignments):
    """One-line summary of who is handling the concern and how many bids are
    in. Rendered for EVERY portal including the owner, who has no
    concerns_assigns row of their own and therefore previously saw only the
    generic status banner — no assignee names, no bid count."""
    rows = assignments or []
    names = [
        (a.get("entity_name") or "").strip()
        for a in rows
        if a.get("status") in ("assigned", "accepted", "resolved", "closed")
        and (a.get("entity_name") or "").strip()
    ]
    bids = sum(1 for a in rows if a.get("status") == "bid_submitted")
    bits = []
    if names:
        bits.append("Assigned to: " + ", ".join(names))
    if bids:
        bits.append(f"{bids} bid(s) received")
    if not bits:
        return None
    return " · ".join(bits)

_CHANNEL_STATUS_BANNER = {
    True:  ("Active — accepting subscriptions and alerts",       "#17976e"),
    False: ("Inactive — no new alerts will be sent",             "#de5c52"),
}


# ════════════════════════════════════════════════════════════════════════════
# FINANCIAL RECONCILIATION — Provisions, Donations, Funds on profiles
# ════════════════════════════════════════════════════════════════════════════
# Each line shows: account name | statement balance (from ledger) |
# cash-count balance (editable input) | difference (check line).
# The difference updates live via a pattern-matching callback.


def _fetch_account_balances(db, society_id: int) -> dict:
    """Current ledger balances for Provisions, Donations/Gifts and Funds accounts."""
    try:
        rows = db._execute(
            "SELECT name, current_balance "
            "FROM fn_accounts_hierarchy(%s, NULL) "
            "WHERE (name ILIKE '%Provisions%' OR name ILIKE '%Gift%' OR name ILIKE '%Donation%' "
            "   OR name ILIKE '%Sinking Fund%' OR name ILIKE '%Repair Fund%' "
            "   OR name ILIKE '%Corpus Fund%' OR name ILIKE '%Depreciation Fund%') "
            "ORDER BY name",
            (society_id,), fetch_all=True,
        ) or []
        return {r["name"]: float(r.get("current_balance") or 0) for r in rows}
    except Exception:  # noqa: BLE001
        return {}


def _financial_reconciliation_section(society_id: int, record_dict: dict) -> list:
    """Provisions / Donations / Funds reconciliation lines with check-line difference."""
    from dash import dcc, html
    import dash_bootstrap_components as dbc

    balances = _fetch_account_balances(db, society_id)
    if not balances:
        return []

    rows = []
    total_stmt = 0.0
    total_cash = 0.0
    for i, (name, stmt) in enumerate(balances.items()):
        total_stmt += stmt
        cash = 0.0
        total_cash += cash
        diff = stmt - cash
        rows.append(html.Tr([
            html.Td(name, style={"fontSize": "12px", "padding": "6px 8px",
                                 "fontWeight": "600", "color": "#15304f"}),
            html.Td(f"₹{stmt:,.2f}", style={"fontSize": "12px", "padding": "6px 8px",
                                            "textAlign": "right", "color": "#7d8ea3"}),
            html.Td(dbc.Input(
                id={"type": "finrec-cash", "acct": name, "sid": society_id},
                value="0.00", type="number", step="0.01", min="0",
                size="sm",
                style={"width": "110px", "fontSize": "11px", "textAlign": "right",
                       "borderRadius": "6px", "padding": "2px 4px"},
            ), style={"padding": "6px 8px", "textAlign": "right"}),
            html.Td(html.Span(
                f"₹{diff:,.2f}",
                id={"type": "finrec-diff", "acct": name, "sid": society_id},
                style={"fontSize": "12px", "padding": "6px 8px",
                       "textAlign": "right", "fontWeight": "700",
                       "color": "#de5c52" if diff != 0 else "#17976e"},
            ), style={"padding": "6px 8px", "textAlign": "right"}),
        ]))

    diff_total = total_stmt - total_cash
    rows.append(html.Tr([
        html.Td("Total", style={"fontSize": "12px", "padding": "6px 8px",
                                "fontWeight": "700", "color": "#15304f",
                                "borderTop": "1px solid #c2cdda"}),
        html.Td(f"₹{total_stmt:,.2f}", style={"fontSize": "12px", "padding": "6px 8px",
                                              "textAlign": "right", "fontWeight": "700",
                                              "borderTop": "1px solid #c2cdda",
                                              "color": "#15304f"}),
        html.Td("", style={"borderTop": "1px solid #c2cdda"}),
        html.Td(html.Span(
            f"₹{diff_total:,.2f}",
            id={"type": "finrec-diff-total", "sid": society_id},
            style={"fontSize": "12px", "padding": "6px 8px",
                   "textAlign": "right", "fontWeight": "800",
                   "borderTop": "1px solid #c2cdda",
                   "color": "#de5c52" if diff_total != 0 else "#17976e"}),
        style={"borderTop": "1px solid #c2cdda"}),
    ]))

    header = html.Div([
        html.Strong("Provisions · Donations · Funds — Balance Check",
                    style={"fontSize": "13px", "color": "#15304f"}),
        html.Span("Statement vs cash-count · difference = statement − cash",
                  style={"fontSize": "10px", "color": "#7d8ea3", "marginLeft": "8px"}),
    ], style={"marginBottom": "6px"})

    return [
        dcc.Store(id={"type": "finrec-balances", "sid": society_id},
                  data=balances, storage_type="memory"),
        html.Div(header, style={"paddingLeft": "4px"}),
        dbc.Table([
            html.Thead(html.Tr([
                html.Th("Account", style={"fontSize": "10px", "padding": "6px 8px",
                                          "textAlign": "left"}),
                html.Th("Statement", style={"fontSize": "10px", "padding": "6px 8px",
                                            "textAlign": "right"}),
                html.Th("Cash Count", style={"fontSize": "10px", "padding": "6px 8px",
                                             "textAlign": "right"}),
                html.Th("Difference", style={"fontSize": "10px", "padding": "6px 8px",
                                             "textAlign": "right"}),
            ]), style={"background": "#f4f7fb"}),
            html.Tbody(rows),
        ], bordered=False, hover=True, size="sm",
           style={"marginBottom": "10px", "fontSize": "12px"}),
    ]


def render_profile_card(card_id: str, title: str, icon: str,
                        entity: str, record,
                        fields: list[dict], actions: list[dict] | None = None,
                        color: str = "#1d74d8",
                        auth_data: dict | None = None,
                        filters: dict | None = None) -> html.Div:
    """Profile card; a declared poll result also shows its Signatures panel (Secretary/President seal the tally)."""
    card = _render_profile_card_inner(card_id, title, icon, entity, record, fields, actions, color, auth_data, filters)
    try:
        rec = record.to_dict() if hasattr(record, "to_dict") else (record or {})
        if entity == "poll" and rec.get("id") and rec.get("status") == "results_declared":
            return html.Div([card, html.Div(_signature_panel_for("poll", rec["id"], approve_label="Sign result"),
                                            style={"padding": "0 16px 12px"})])
    except Exception as exc:  # noqa: BLE001
        print(f"poll signature panel skipped: {exc}")
    return card


def _render_profile_card_inner(card_id: str, title: str, icon: str,
                        entity: str, record,
                        fields: list[dict], actions: list[dict] | None = None,
                        color: str = "#1d74d8",
                        auth_data: dict | None = None,
                        filters: dict | None = None) -> html.Div:
    from app.dash_apps.drilldown.registry import to_plural

    auth_data  = auth_data or {}
    role  = auth_data.get("role", "guest")
    society_id = auth_data.get("society_id")
    allowed    = _perms_for(role, entity, auth_data.get("user_type"))
    entity_plural = to_plural(entity)
    hidden = _context_hidden_fields(filters)

    record_dict = (record.to_dict(include_calculated=True)
                   if hasattr(record, "to_dict") else record)
    pk_val = record_dict.get("id", "")

    # ── Resolve the society_id used for asset URL construction ───────────
    if entity == "society":
        img_society_id = pk_val
        img_entity_pk  = pk_val
    else:
        img_society_id = (
            record_dict.get("society_id")
            if record_dict.get("society_id") is not None
            else record_dict.get("_image_society_id")
            if record_dict.get("_image_society_id") is not None
            else society_id
        )
        img_entity_pk = pk_val

    # ── Split fields into image fields and text fields ───────────────────
    _IMAGE_FIELD_NAMES = {
        "photo", "photo_url", "image", "logo",
        "owner_photo", "id_proof", "secretary_sign", "login_background",
        "license", "payment_qr",
    }
    visible_fields = [
        f for f in fields
        if f.get("field") not in hidden
        and _field_visible(entity_plural, f.get("field"), role)
        and not (entity in ("concern", "event_ticket", "event_ticket_item") and f.get("field") == "qr_payload")
        and (not f.get("admin_only") or role == "admin")
    ]
    image_fields = [
        f for f in visible_fields
        if f.get("type") == "image" or f.get("field") in _IMAGE_FIELD_NAMES
    ]
    text_fields  = [f for f in visible_fields if f not in image_fields]

    # ── Concern QR code — rendered live from the stored qr_payload (society-
    # scoped "<society_id>-CON-<id>" string), not shown as a raw text field.
    # Scans dispatch to validate_concern_qr() in qr_service.py.
    concern_qr_section = []
    if entity == "concern" and pk_val:
        try:
            from app.services.qr_service import generate_qr_code
            qr_society_id = record_dict.get("society_id") or society_id
            qr_img, qr_payload = generate_qr_code(qr_society_id, "CON", pk_val)
            if qr_img:
                concern_qr_section.append(
                    html.Div([
                        html.Div([
                            html.I(className="fas fa-qrcode",
                                   style={"color": "#aaa", "fontSize": "10px",
                                          "marginRight": "5px"}),
                            html.Span("Concern QR",
                                      style={"color": "#7d8ea3", "fontSize": "10px",
                                             "fontWeight": "600",
                                             "textTransform": "uppercase"}),
                        ], style={"marginBottom": "5px"}),
                        html.Img(
                            src=qr_img,
                            style={
                                "maxWidth": "160px", "maxHeight": "160px",
                                "borderRadius": "8px",
                                "border": "1px solid rgba(0,0,0,0.08)",
                                "objectFit": "contain", "background": "#fff",
                                "padding": "4px", "display": "block",
                            },
                        ),
                        html.Div(qr_payload, style={
                            "fontSize": "10px", "color": "#7d8ea3",
                            "fontFamily": "monospace", "marginTop": "4px",
                        }),
                    ], style={
                        "marginBottom": "12px", "padding": "10px",
                        "background": "rgba(248,251,255,0.7)",
                        "borderRadius": "10px",
                        "border": "1px solid rgba(200,215,235,0.4)",
                    })
                )
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  concern QR render failed: {e}")

    # ── Event ticket QR — rendered live from the stored qr_payload so the
    # owner can hand the screen to security / admin to scan at the gate.
    # Scans dispatch to validate_event_ticket_qr() (qr_service.py). Mirrors the
    # concern QR section above.
    #
    # Branding (2026-08): also adds Print/Save as PDF/Email buttons — event
    # tickets previously had no print/download flow at all, only this
    # in-app QR view. Buttons reuse the same letterhead as receipts/NOCs
    # (print_letterhead.py); see document_actions.py.
    #
    # pk_val can be either a parent event_tickets.id (opened from the post-save
    # toast) or an event_ticket_items.id (opened from the list / gate scan).
    # Parent rows carry quantity_adult/quantity_child but no ticket_type/qr_payload;
    # item rows carry ticket_type/qr_payload. For parents we render every item's
    # QR; for items we render the single item's QR.
    event_ticket_qr_section = []
    if entity in ("event_ticket", "event_ticket_item") and pk_val:
        try:
            from app.services.qr_service import generate_qr_code
            qr_society_id = record_dict.get("society_id") or society_id
            is_item = bool(record_dict.get("ticket_type"))
            if is_item:
                ticket_items = [record_dict]
            else:
                # Parent ticket: fetch all its items so the booking view shows
                # every scannable QR (Adult + Child).
                ticket_items = db._execute(
                    "SELECT id, ticket_type, qr_payload, status FROM event_ticket_items "
                    "WHERE event_ticket_id = %s AND society_id = %s ORDER BY id",
                    (pk_val, qr_society_id), fetch_all=True,
                ) or []
            for ti in ticket_items:
                ti_id = ti["id"]
                qr_img, qr_payload = generate_qr_code(qr_society_id, "EVT", ti_id)
                if not qr_img:
                    continue
                status = ti.get("status") or record_dict.get("status", "")
                color = (
                    "#27ae60" if status == "used"
                    else "#e74c3c" if status == "cancelled"
                    else "#dc3545" if status == "pending"
                    else "#27ae60"
                )
                is_provisional = status == "pending"

                from app.dash_apps.callbacks.print_letterhead import (
                    QR_CAPTION,
                    get_letterhead_assets,
                )
                society_row = db._execute(
                    "SELECT name, address, logo, login_background, secretary_sign, secretary_name "
                    "FROM societies WHERE id = %s",
                    (qr_society_id,), fetch_one=True,
                ) or {}
                letterhead = get_letterhead_assets(society_row, qr_society_id)
                from app.dash_apps.callbacks.document_actions import document_actions
                from app.services import document_spec as ds
                _t_title = record_dict.get("event_title", "Event")
                _t_rows = [
                    ("Ticket Type", ti.get("ticket_type", "")),
                    ("Date & Time", f"{record_dict.get('event_date') or ''} {record_dict.get('event_time') or ''}".strip()),
                    ("Venue", record_dict.get("venue", "")),
                    ("Status", (status or "active").upper()),
                ]
                doc_store, doc_buttons = document_actions(
                    "event-ticket",
                    ds.new_spec(
                        kind="event-ticket", title=f"{_t_title} — Ticket", filename=f"Ticket_{ti_id}",
                        society_id=qr_society_id, letterhead=letterhead,
                        blocks=[ds.heading(_t_title),
                                ds.note(f"Booking Ref: {record_dict.get('booking_reference', '')}"),
                                *([ds.note("Provisional - Subject to realization of funds")] if is_provisional else []),
                                ds.rows(_t_rows)],
                        qr_url=qr_img, qr_caption=QR_CAPTION, subject=f"Ticket - {_t_title}",
                        stamp={"table": "event_ticket_items", "id": ti_id}),
                    email_label="Email Ticket", size="sm", bordered=False, margin_top="10px")

                event_ticket_qr_section.append(
                    html.Div([
                        doc_store,
                        html.Div([
                            html.I(className="fas fa-qrcode",
                                   style={"color": "#aaa", "fontSize": "10px",
                                          "marginRight": "5px"}),
                            html.Span("Ticket QR",
                                      style={"color": "#7d8ea3", "fontSize": "10px",
                                             "fontWeight": "600",
                                             "textTransform": "uppercase"}),
                        ], style={"marginBottom": "5px"}),
                        html.Img(
                            src=qr_img,
                            style={
                                "maxWidth": "160px", "maxHeight": "160px",
                                "borderRadius": "8px",
                                "border": "1px solid rgba(0,0,0,0.08)",
                                "objectFit": "contain", "background": "#fff",
                                "padding": "4px", "display": "block",
                            },
                        ),
                        html.Div(qr_payload, style={
                            "fontSize": "10px", "color": "#7d8ea3",
                            "fontFamily": "monospace", "marginTop": "4px",
                        }),
                        html.Div(
                            [
                                f"Status: {status.title() if status else 'Active'}",
                                html.Strong(
                                    " (Provisional - Subject to realization of funds)",
                                    style={"color": "#dc3545", "marginLeft": "5px"},
                                ) if is_provisional else None,
                            ],
                            style={"fontSize": "10px", "color": color,
                                   "fontWeight": "600", "marginTop": "4px"},
                        ),
                        doc_buttons,
                    ], style={
                        "marginBottom": "12px", "padding": "10px",
                        "background": "rgba(248,251,255,0.7)",
                        "borderRadius": "10px",
                        "border": "1px solid rgba(200,215,235,0.4)",
                    })
                )
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  event ticket QR render failed: {e}")

    # ── Vendor Pass QR — rendered live for the active vendor pass so the
    # vendor can print/save a pass document with society branding.
    # Shown on the vendor profile (entity=="vendor", looks up the active
    # pass for that vendor) AND on the dedicated Vendor Pass profile
    # (entity=="vendor_pass", opened straight after a Sell/Buy Pass save).
    vendor_pass_section = []
    if entity in ("vendor", "vendor_pass") and pk_val:
        try:
            from app.dash_apps.callbacks.print_letterhead import (
                QR_CAPTION,
                get_letterhead_assets,
            )
            from app.services.qr_service import generate_qr_code

            if entity == "vendor":
                vendor_pk = pk_val
                vendor_user_id = record_dict.get("user_id") or pk_val
                vendor_name = record_dict.get("name", "Vendor")
                service_type = record_dict.get("service_type", "")
                qr_society_id = record_dict.get("society_id") or society_id
                pass_row = db._execute(
                    "SELECT pass_type, issued_date, valid_until FROM vendor_passes "
                    "WHERE user_id=%s AND status='active' AND valid_until>=CURRENT_DATE "
                    "ORDER BY valid_until DESC LIMIT 1",
                    (vendor_user_id,),
                    fetch_one=True,
                ) or {}
            else:  # vendor_pass profile — pk_val is the vendor_passes row id
                vp_row = db._execute(
                    "SELECT vp.pass_type, vp.issued_date, vp.valid_until, vp.society_id, "
                    "u.id AS vendor_user_id, u.linked_id AS vendor_pk, "
                    "v.name AS vendor_name, v.service_type "
                    "FROM vendor_passes vp "
                    "JOIN users u ON u.id = vp.user_id "
                    "LEFT JOIN vendors v ON v.id = u.linked_id "
                    "WHERE vp.id = %s",
                    (pk_val,),
                    fetch_one=True,
                ) or {}
                vendor_pk = vp_row.get("vendor_pk") or pk_val
                vendor_user_id = vp_row.get("vendor_user_id") or vendor_pk
                vendor_name = vp_row.get("vendor_name", "Vendor")
                service_type = vp_row.get("service_type", "")
                qr_society_id = vp_row.get("society_id") or society_id
                pass_row = vp_row

            qr_img, qr_payload = generate_qr_code(qr_society_id, "VND", vendor_pk)
            if qr_img:
                society_row = db._execute(
                    "SELECT name, address, logo, login_background, secretary_sign, secretary_name "
                    "FROM societies WHERE id = %s",
                    (qr_society_id,),
                    fetch_one=True,
                ) or {}
                letterhead = get_letterhead_assets(society_row, qr_society_id)
                from app.dash_apps.callbacks.document_actions import document_actions
                from app.services import document_spec as ds
                _vp_name = vendor_name or "Vendor Pass"
                vp_store, vp_buttons = document_actions(
                    "vendor-pass",
                    ds.new_spec(
                        kind="vendor-pass", title=f"Vendor Pass — {vendor_name}", filename=f"VendorPass_{vendor_pk}",
                        society_id=qr_society_id, letterhead=letterhead,
                        blocks=[ds.heading(_vp_name),
                                ds.note(f"Service: {service_type or '—'}"),
                                ds.rows([("Pass Type", pass_row.get("pass_type") or "—"),
                                         ("Issued Date", str(pass_row.get("issued_date") or "—")),
                                         ("Valid Until", str(pass_row.get("valid_until") or "—")),
                                         ("Status", "ACTIVE")])],
                        qr_url=qr_img, qr_caption=QR_CAPTION, subject=f"Vendor Pass - {_vp_name}"),
                    email_label="Email Pass", size="sm", bordered=False, margin_top="10px")
                vendor_pass_section.append(
                    html.Div([
                        vp_store,
                        html.Div([
                            html.I(className="fas fa-id-card",
                                   style={"color": "#aaa", "fontSize": "10px",
                                          "marginRight": "5px"}),
                            html.Span("Vendor Pass",
                                      style={"color": "#7d8ea3", "fontSize": "10px",
                                             "fontWeight": "600",
                                             "textTransform": "uppercase"}),
                        ], style={"marginBottom": "5px"}),
                        html.Img(
                            src=qr_img,
                            style={
                                "maxWidth": "160px", "maxHeight": "160px",
                                "borderRadius": "8px",
                                "border": "1px solid rgba(0,0,0,0.08)",
                                "objectFit": "contain", "background": "#fff",
                                "padding": "4px", "display": "block",
                            },
                        ),
                        html.Div(qr_payload, style={
                            "fontSize": "10px", "color": "#7d8ea3",
                            "fontFamily": "monospace", "marginTop": "4px",
                        }),
                        vp_buttons,
                    ], style={
                        "marginBottom": "12px", "padding": "10px",
                        "background": "rgba(248,251,255,0.7)",
                        "borderRadius": "10px",
                        "border": "1px solid rgba(200,215,235,0.4)",
                    })
                )
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  vendor pass QR render failed: {e}")

    # ── Image gallery (full-width, above the 2-col grid) ────────────────
    image_section = list(concern_qr_section) + list(event_ticket_qr_section) + list(vendor_pass_section)
    for f in image_fields:
        image_path = record_dict.get(f["field"])
        if not image_path or str(image_path).strip() in ("", "None"):
            continue
        full_url = get_image_url(
            str(image_path).strip(),
            img_society_id,
            entity,
            img_entity_pk,          # ← was pk_val but now named consistently
        )
        if not full_url:
            continue
        size = f.get("size", "medium")
        max_h = {"small": "80px", "medium": "160px", "large": "260px"}.get(size, "160px")
        image_section.append(
            html.Div([
                html.Div([
                    html.I(className=f.get("icon", "fas fa-image"),
                           style={"color": "#aaa", "fontSize": "10px",
                                  "marginRight": "5px"}),
                    html.Span(f["label"],
                              style={"color": "#7d8ea3", "fontSize": "10px",
                                     "fontWeight": "600",
                                     "textTransform": "uppercase"}),
                ], style={"marginBottom": "5px"}),
                html.Img(
                    src=full_url,
                    style={
                        "maxWidth": "100%",
                        "maxHeight": max_h,
                        "borderRadius": "8px",
                        "border": "1px solid rgba(0,0,0,0.08)",
                        "objectFit": "contain",
                        "background": "#f8f9fa",
                        "padding": "4px",
                        "display": "block",
                    },
                ),
            ], style={
                "marginBottom": "12px",
                "padding": "10px",
                "background": "rgba(248,251,255,0.7)",
                "borderRadius": "10px",
                "border": "1px solid rgba(200,215,235,0.4)",
            })
        )

    # ── Text fields rendered as 2-column grid cells ──────────────────────
    _CONTACT_FIELDS = {
        "email":          ("mailto:", "fa-envelope", "#1d74d8"),
        "mobile":         ("tel:",     "fa-phone",    "#17976e"),
        "phone":          ("tel:",     "fa-phone",    "#17976e"),
        "contact_number": ("tel:",     "fa-phone",    "#17976e"),
        "telephone":      ("tel:",     "fa-phone",    "#17976e"),
        "owner_mobile":   ("tel:",     "fa-phone",    "#17976e"),
    }

    def _field_cell(f: dict) -> html.Div:
        val = _display_value(f["field"], record_dict)
        fmt = f.get("format")
        if fmt in _FIELD_FORMATTERS and val is not None:
            val = _FIELD_FORMATTERS[fmt](val)  # already a Dash component — skip below
        elif val is None:
            val = "—"
        elif isinstance(val, bool):
            val = html.Span("✓ Active" if val else "✗ Inactive",
                            style={"color": "#17976e" if val else "#de5c52", "fontWeight": "600"})
        elif isinstance(val, (date, datetime)):
            val = _format_datetime(val)
        elif isinstance(val, Decimal):
            val = f"₹{val:,.2f}"
        elif isinstance(val, str):
            val = _humanize_string(val)
        else:
            val = str(val)

        contact_href, contact_icon, contact_color = _CONTACT_FIELDS.get(f.get("field"), ("", "", ""))
        is_contact = bool(contact_href and isinstance(val, str) and val not in ("—", "", None))

        if is_contact:
            val = html.A(
                [val, html.I(className=f"fas {contact_icon} ms-1",
                             style={"fontSize": "10px", "color": contact_color})],
                href=f"{contact_href}{val}",
                style={"textDecoration": "none", "color": "inherit"},
            )

        cell_class = "profile-field-cell clickable" if is_contact else "profile-field-cell"

        return html.Div([
            html.Div([
                html.I(className=f.get("icon", "fas fa-circle-dot"),
                       style={"color": color, "fontSize": "9px",
                              "marginRight": "5px"}),
                html.Span(f["label"],
                          style={"color": "#7d8ea3", "fontSize": "10px",
                                 "fontWeight": "600",
                                 "textTransform": "uppercase"}),
            ], style={"marginBottom": "3px"}),
            html.Div(val, style={
                "fontSize": "13px", "fontWeight": "500", "color": "#15304f",
                "wordBreak": "break-word",
            }),
        ], style={
            "padding": "10px 12px",
            "background": "rgba(248,251,255,0.6)",
            "borderRadius": "10px",
            "border": "1px solid rgba(200,215,235,0.35)",
        }, className=cell_class)

    text_cells = [_field_cell(f) for f in text_fields]

# ── Concern actions: scope actions to the caller's own concerns_assigns
    # stage ──────────────────────────────────────────────────────────────
    # NOTE (fixed 2026-08): these buttons used to be shown to every
    # vendor/security/admin caller on every concern regardless of their own
    # concerns_assigns.status — "Bid" and "Decline" only make sense at
    # 'invited' (submit_concern_bid()/decline_concern_assignment() both
    # require status='invited' or fail), vendor "Resolved" only at
    # 'assigned', and admin "Accept"/"Decline"/"Resolved" only at
    # 'assigned'/'assigned'/'accepted' respectively (loaders.py).
    _concern_assignments = record_dict.get("_assignments") or []
    _concern_status = record_dict.get("status")
    my_concern_status = None
    if entity == "concern" and role in ("vendor", "security", "admin", "supervisor", "staff"):
        my_role_code = {"vendor": "VND", "security": "SEC", "admin": "ADM", "supervisor": "SPV", "staff": "STF"}[role]
        # admin, supervisor and staff are users rows (entity_id = users.id); vendor / security point at their own table
        my_entity_id = (auth_data.get("user_id") if role in ("admin", "supervisor", "staff")
                        else auth_data.get("linked_id"))
        for a in _concern_assignments:
            if a.get("role") == my_role_code and a.get("entity_id") == my_entity_id:
                my_concern_status = a.get("status")
                break

    # Security's "Resolved" needs BOTH halves of the spec's gate: the guard's
    # OWN row at 'assigned' AND an admin's 'accepted' row on the same concern.
    # Checking only the admin row offered the button to a guard who was never
    # assigned (or had already resolved), and the write then failed with
    # "No active (assigned) assignment found for you on this concern".
    any_admin_accepted = False
    if entity == "concern" and role == "security":
        for a in _concern_assignments:
            if a.get("role") == "ADM" and a.get("status") == "accepted":
                any_admin_accepted = True
                break

    # Close is refused by loaders.close_concern() unless the concern has at
    # least one assignment row and nobody is still mid-job; it used to render
    # at every stage, including on a brand-new concern where it did nothing
    # but still toasted "Concern closed".
    can_close_concern = False
    if entity == "concern":
        can_close_concern = bool(_concern_assignments) and not any(
            (a or {}).get("status") in ("assigned", "accepted") for a in _concern_assignments
        )

    # ── Action buttons filtered by role ─────────────────────────────────
    # renderers.py — render_profile_card(), action button loop
    action_btns = []
    for act in (actions or []):
        act_id = act.get("action_id", "")
        act_roles = act.get("roles")
        if act_roles and role not in act_roles:        # ← NEW: respects PROFILE_ACTIONS roles
            continue
        if not _action_visible(record_dict, act):
            continue
        if act_id == "edit"   and "edit"   not in allowed: continue
        if act_id == "delete" and "delete" not in allowed: continue
        # ── Poll lifecycle guards ────────────────────────────────────────
        # Edit: only while the poll is still active AND nobody has voted
        # yet — changing choices out from under existing votes would
        # corrupt the tally (server-side guarded too, see fn_edit_poll).
        if act_id == "edit" and entity == "poll":  # noqa: SIM102
            if record_dict.get("status") != "active" or (record_dict.get("total_votes") or 0) > 0:
                continue
        # Close Poll only makes sense from 'active'.
        if act_id == "close_poll" and entity == "poll" and record_dict.get("status") != "active": continue
        # Declare Results is a no-op (and rejected server-side) once
        # already declared.
        if act_id == "declare_results" and entity == "poll" and record_dict.get("status") == "results_declared": continue
        # ── Concern lifecycle guards ─────────────────────────────────────
        # Bid is available across the whole candidate window: a vendor may
        # submit once, then revise the figure before an admin assigns anyone
        # (loaders.submit_concern_bid accepts 'invited' OR 'bid_submitted').
        if act_id == "save_bid" and my_concern_status not in ("invited", "bid_submitted"): continue
        # Declining only makes sense before a bid exists — after that the
        # admin either picks the bid or doesn't.
        if act_id == "decline_concern" and my_concern_status != "invited": continue
        if act_id == "vendor_resolve":
            if my_concern_status != "assigned":
                continue
            if role == "security" and not any_admin_accepted:
                continue
        if act_id == "accept_concern" and my_concern_status != "assigned": continue
        if act_id == "decline_concern_admin" and my_concern_status != "assigned": continue
        if act_id == "admin_resolve" and my_concern_status != "accepted": continue
        if act_id == "close_concern" and not can_close_concern: continue
        if act_id == "resolve_on_behalf" and not any(
            (x or {}).get("status") == "assigned" and (x or {}).get("role") != "ADM"
            for x in _concern_assignments
        ): continue
        # Picking someone is pointless once the work is done.
        if act_id in ("invite", "assign") and _concern_status in _CONCERN_FINAL_STAGES: continue
        if act_id == "subscribe_channel":
            is_subscribed = record_dict.get("is_subscribed")
            act_label = "Subscribed" if is_subscribed else "Subscribe"
            act_color = "success" if is_subscribed else "outline-primary"
        else:
            act_label = act["label"]
            act_color = act.get("color", "primary")
        action_btns.append(dbc.Button(
            [html.I(className=f"fas {act.get('icon', 'fa-bolt')} me-2"),
            act_label],
            id={"type": "profile-action", "entity": entity, "pk": str(pk_val),
                "action": act_id, "target": act.get("target_card") or ""},
            n_clicks=0, color=act_color, size="sm",
            className="me-2 mb-2",
            style={"borderRadius": "10px", "fontWeight": "600"},
        ))

    # ── Concern lifecycle banners — only on the concern profile card ──────────
    # 4b: overall concern status banner
    _concern_banners = []
    if entity == "concern":
        for _n in (record_dict.get("_resolution_notes") or []):
            _who = _n.get("author_name") or _n.get("author_role")
            _kids = [html.Div(html.Strong(
                f"{_who}{' (on behalf of the team)' if _n.get('on_behalf') else ''} - resolution note"),
                style={"marginBottom": "4px"}), html.Div(_n.get("remark") or "")]
            if _n.get("has_photo"):
                _kids.append(html.A(
                    html.Img(src=f"/concern-resolution/{_n['id']}/photo", alt="Resolution photo",
                             style={"maxWidth": "100%", "maxHeight": "220px", "borderRadius": "8px", "marginTop": "8px"}),
                    href=f"/concern-resolution/{_n['id']}/photo", target="_blank"))
            _concern_banners.append(dbc.Alert(_kids, color="light", style={
                "fontSize": "12px", "padding": "8px 12px", "borderRadius": "8px",
                "marginBottom": "8px", "borderColor": "#1a8f5a40"}))
        _stext, _scolor = _concern_status_banner_text(
            _concern_status, _concern_assignments, role,
        )
        _concern_banners.append(dbc.Alert(
            [html.I(className="fas fa-info-circle me-2"), _stext],
            color="light",
            style={"fontSize": "12px", "fontWeight": "600", "padding": "8px 12px",
                   "borderRadius": "8px", "marginBottom": "8px",
                   "borderColor": f"{_scolor}40"},
        ))
        # Who is handling it / how many bids are in. Shown to every portal —
        # the owner has no concerns_assigns row of their own, so without this
        # they saw no assignee names and no bid count at all.
        _team_txt = _concern_team_banner_text(_concern_assignments)
        if _team_txt:
            _concern_banners.append(dbc.Alert(
                [html.I(className="fas fa-users me-2"),
                 html.Span([html.Strong(_team_txt)])],
                color="light",
                style={"fontSize": "12px", "fontWeight": "600", "padding": "8px 12px",
                       "borderRadius": "8px", "marginBottom": "8px",
                       "borderColor": "#1d74d840"},
            ))
        # 4a: caller's own assignment stage banner (vendor/security/admin —
        # the owner has no assignment row, hence no "Your involvement")
        if my_concern_status:
            _mlabel, _mcolor = _CONCERN_STAGE_LABEL.get(
                my_concern_status, (my_concern_status.title(), "#1d74d8"))
            _my_assign = None
            for _a in _concern_assignments:
                if _a.get("role") == my_role_code and _a.get("entity_id") == my_entity_id:
                    _my_assign = _a
                    break
            _bid = _my_assign.get("bid_amount") if _my_assign else None
            _stage_txt = f"{_mlabel} · ₹{_bid:,.0f}" if _bid not in (None, "") else _mlabel
            _concern_banners.append(dbc.Alert(
                [html.I(className="fas fa-hourglass-half me-2"),
                 html.Span(["Your involvement: ", html.Strong(_stage_txt)])],
                color="light",
                style={"fontSize": "12px", "fontWeight": "600", "padding": "8px 12px",
                       "borderRadius": "8px", "marginBottom": "8px",
                       "borderColor": f"{_mcolor}40"},
            ))

    # ── Channel lifecycle banners ──────────────────────────────────────────
    _channel_banners = []
    if entity == "channel" and pk_val:
        is_active = record_dict.get("active", True)
        _stext, _scolor = _CHANNEL_STATUS_BANNER.get(
            is_active, ("Unknown status", "#1d74d8"))
        _channel_banners.append(dbc.Alert(
            [html.I(className="fas fa-info-circle me-2"), _stext],
            color="light",
            style={"fontSize": "12px", "fontWeight": "600", "padding": "8px 12px",
                   "borderRadius": "8px", "marginBottom": "8px",
                   "borderColor": f"{_scolor}40"},
        ))
        pending_count = record_dict.get("pending_count", 0)
        if pending_count:
            _channel_banners.append(dbc.Alert(
                [html.I(className="fas fa-bell me-2"),
                 html.Strong(f"{pending_count} pending alert(s) awaiting response")],
                color="warning",
                style={"fontSize": "12px", "fontWeight": "600", "padding": "8px 12px",
                       "borderRadius": "8px", "marginBottom": "8px"},
            ))

    # ── Poll UI: lifecycle banner + voting buttons + results under hr divider
    _poll_ui = []
    if entity == "poll" and pk_val:
        poll_status = record_dict.get("status", "")
        choice_count = record_dict.get("choice_count", 0)
        choices = [record_dict.get(f"choice_{i}") for i in range(1, choice_count + 1)]
        total_votes = record_dict.get("total_votes") or 0
        has_voted = record_dict.get("has_voted")
        user_vote = record_dict.get("user_vote")
        vote_counts = record_dict.get("vote_counts") or {}
        # Results only become visible once an admin has explicitly declared
        # them — Close Poll alone just stops new votes, it isn't a reveal.
        show_results = poll_status == "results_declared"
        can_vote = poll_status == "active" and not has_voted

        # Unmistakable status banner, mirroring the concern-status banner
        # pattern above — the bars further down are easy to miss on a
        # crowded profile card, this isn't.
        _poll_banner = {
            "results_declared": ("🏆 Results Declared", "#17976e"),
            "closed":            ("Voting Closed — results not yet declared", "#e59620"),
        }.get(poll_status)
        if _poll_banner:
            _btext, _bcolor = _poll_banner
            _poll_ui.append(dbc.Alert(
                [html.I(className="fas fa-poll me-2"), _btext],
                color="light",
                style={"fontSize": "12px", "fontWeight": "700", "padding": "8px 12px",
                       "borderRadius": "8px", "marginBottom": "8px",
                       "borderColor": f"{_bcolor}40", "color": _bcolor},
            ))

        if can_vote and choices:
            _poll_ui.append(
                html.Hr(style={"margin": "4px 0 12px", "opacity": "0.2"})
            )
            _poll_ui.append(
                html.Div([
                    html.Span("Cast your vote", style={
                        "fontSize": "13px", "fontWeight": "700",
                        "color": "#15304f", "marginBottom": "8px", "display": "block"
                    }),
                    html.Div([
                        dbc.Button(
                            [html.I(className="fas fa-check me-1"), f" {choice_text}"],
                            id={"type": "poll-vote-btn", "poll_id": str(pk_val), "choice": str(i)},
                            color="primary", size="sm", outline=False,
                            className="me-2 mb-2",
                            style={"borderRadius": "8px", "minWidth": "160px", "textAlign": "left"},
                        )
                        for i, choice_text in enumerate(choices, start=1)
                        if choice_text
                    ], style={"display": "flex", "flexWrap": "wrap", "gap": "6px"}),
                ], style={"marginBottom": "8px"})
            )

        if show_results and total_votes > 0:
            bars = []
            for i, choice_text in enumerate(choices, start=1):
                vote_count = vote_counts.get(f"choice_{i}", 0) or 0
                pct = (vote_count / total_votes * 100) if total_votes > 0 else 0
                bars.append(
                    html.Div([
                        html.Span(f"{choice_text}", style={"fontSize": "13px", "fontWeight": "600"}),
                        html.Div([
                            html.Div(
                                style={
                                    "height": "20px",
                                    "width": f"{pct}%",
                                    "backgroundColor": "#1859b8",
                                    "borderRadius": "4px",
                                    "transition": "width 0.3s ease",
                                }
                            ),
                        ], style={"flex": "1", "backgroundColor": "#eee", "borderRadius": "4px", "overflow": "hidden", "minWidth": "40px"}),
                        html.Span(f"{vote_count} ({pct:.1f}%)", style={"fontSize": "12px", "width": "80px", "textAlign": "right"}),
                    ], style={"display": "flex", "alignItems": "center", "gap": "8px", "marginBottom": "4px"}),
                )
            _poll_ui.append(
                html.Div([
                    html.Hr(style={"margin": "4px 0 12px", "opacity": "0.2"}),
                    html.H6("Results", style={"fontWeight": "700", "color": "#15304f", "fontSize": "14px", "marginBottom": "8px"}),
                    html.Div(bars),
                    html.Small(f"{total_votes} total vote(s)", style={"color": "#999", "fontSize": "12px"}),
                ])
            )
        elif show_results and total_votes == 0:
            _poll_ui.append(
                html.Div([
                    html.Hr(style={"margin": "4px 0 12px", "opacity": "0.2"}),
                    html.Small("No votes yet.", style={"color": "#999"}),
                ])
            )

        if has_voted and user_vote:
            _poll_ui.append(
                html.Div([
                    html.I(className="fas fa-check-circle me-1", style={"color": "#2ecc71"}),
                    html.Span(f"You voted for: {choices[user_vote - 1]}", style={"fontWeight": "600", "color": "#15304f"}),
                ], className="text-success mt-2")
            )

        if show_results:
            try:
                from app.dash_apps.callbacks.document_actions import document_actions
                from app.dash_apps.callbacks.print_letterhead import (
                    QR_CAPTION,
                    get_letterhead_assets,
                )
                from app.services import document_spec as ds
                from app.services.qr_service import generate_qr_code
                qr_society_id = record_dict.get("society_id") or society_id
                qr_img, _qr_payload = generate_qr_code(qr_society_id, "POL", pk_val)
                society_row = db._execute(
                    "SELECT name, address, logo, login_background, secretary_sign, secretary_name "
                    "FROM societies WHERE id = %s",
                    (qr_society_id,), fetch_one=True,
                ) or {}
                letterhead = get_letterhead_assets(society_row, qr_society_id)
                _vc = vote_counts if isinstance(vote_counts, dict) else {}
                _poll_rows = []
                for _i, _ch in enumerate(choices):
                    _cnt = int(_vc.get(f"choice_{_i + 1}") or 0)
                    _pct = (_cnt / total_votes * 100) if total_votes else 0
                    _poll_rows.append([str(_ch), ds.cell(f"{_cnt} votes ({_pct:.1f}%)", a="right", b=True)])
                _poll_blocks = [ds.heading(f"Poll: {title}"),
                                ds.note(f"Status: {(poll_status or 'active').upper()}", tone="muted")]
                if record_dict.get("description"):
                    _poll_blocks.append(ds.text(record_dict.get("description")))
                _poll_blocks += [ds.table([], _poll_rows), ds.note(f"Total Votes: {total_votes or 0}", tone="muted")]
                poll_store, poll_buttons = document_actions(
                    "poll",
                    ds.new_spec(
                        kind="poll", title=f"{title} — Poll Record", filename=f"Poll_{pk_val}", society_id=qr_society_id,
                        letterhead=letterhead, blocks=_poll_blocks, qr_url=qr_img or "", qr_caption=QR_CAPTION,
                        subject=f"Poll Record: {title}",
                        blocked="" if poll_status == "results_declared" else "Poll results are not declared yet."),
                    email_label="Email Poll", bordered=False, margin_top="0")
                _poll_ui.append(html.Div([poll_store, poll_buttons], style={
                    "marginTop": "10px", "paddingTop": "10px", "borderTop": "1px dashed #ddd"}))
            except Exception as e:  # noqa: BLE001
                print(f"⚠️  poll QR/letterhead render failed: {e}")

    # ── Universal Entity Banner ──────────────────────────────────────────────────
    _entity_banner = []
    banner_text = _ENTITY_BANNERS.get(entity)
    if banner_text:
        _entity_banner.append(dbc.Alert(
            [
                html.I(className="fas fa-info-circle me-2"),
                banner_text
            ],
            color="info",
            style={"fontSize": "12px", "padding": "8px 12px", "borderRadius": "8px", "marginBottom": "8px"}
        ))

    return html.Div([
        html.Div(
            html.Div([
                html.Div([
                    html.Div(
                        html.I(className=f"fas {icon}",
                               style={"color": "#fff", "fontSize": "16px"}),
                        style={
                            "width": "38px", "height": "38px",
                            "borderRadius": "10px",
                            "background": f"linear-gradient(135deg,{color},{color}aa)",
                            "display": "flex", "alignItems": "center",
                            "justifyContent": "center",
                            "marginRight": "12px", "flexShrink": "0",
                        },
                    ),
                    html.Div([
                        html.Strong(title, style={"fontSize": "14px"}),
                        html.Div(f"ID: {pk_val}",
                                 style={"fontSize": "11px", "color": "#999"}),
                    ]),
                ], style={"display": "flex", "alignItems": "center"}),
            ], style={"display": "flex", "justifyContent": "space-between",
                      "alignItems": "center"}),
            style={"padding": "12px 16px",
                   "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
        ),
        html.Div([

            # ── Concern lifecycle banners (status + caller's own stage) ─
            *(_concern_banners if _concern_banners else []),

            # ── Channel lifecycle banners (active/inactive + pending alerts) ─
            *(_channel_banners if _channel_banners else []),

            # ── Universal Entity banner ─
            *(_entity_banner if _entity_banner else []),

            # ── Compliance settings rule reference (RWA/CHS GST/TDS/fund banner) ─
            _compliance_rules_banner(entity_plural, _resolve_society_state(record_dict, society_id)),

            # ── Images (full-width, stacked) ─────────────────────────
            html.Div(image_section) if image_section else None,

            # ── Text fields in 2-column responsive grid ──────────────
            html.Div(
                text_cells,
                style={
                    "display": "grid",
                    "gridTemplateColumns": "repeat(2, 1fr)",
                    "gap": "10px",
                    "marginBottom": "14px",
                },
            ) if text_cells else None,

            # ── Financial reconciliation: Provisions, Donations, Funds ─
            *(_financial_reconciliation_section(society_id, record_dict) if society_id else []),

            # ── Channel subscriber list ───────────────────────────────
            *(_render_channel_subscribers(record_dict) if entity == "channel" and pk_val else []),

            # ── Channel alert events history ──────────────────────────
            *(_render_channel_alert_events(record_dict) if entity == "channel" and pk_val else []),

            # ── Poll UI (voting + results) ───────────────────────────
            *(_poll_ui),

            # ── Action buttons ────────────────────────────────────────
            html.Div([
                html.Hr(style={"margin": "4px 0 12px", "opacity": "0.2"}),
                html.Div(action_btns,
                         style={"display": "flex", "flexWrap": "wrap",
                                "gap": "6px"}),
            ]) if action_btns else None,

        ], style={"padding": "16px", "maxHeight": "620px",
                  "overflowY": "auto"}),
    ], style={
        "borderRadius": "16px", "border": f"1px solid {color}22",
        "boxShadow": f"0 10px 30px {color}18",
        "background": "linear-gradient(180deg,rgba(255,255,255,0.92),rgba(248,251,255,0.88))",
        "backdropFilter": "blur(12px)", "overflow": "hidden",
    })


def render_account_profile_card(card_id: str, title: str, icon: str,
                                entity: str, record: dict,
                                fields: list[dict], actions: list[dict] | None = None,
                                color: str = "#1d74d8",
                                auth_data: dict | None = None,
                                filters: dict | None = None,
                                ledger_rows: list[dict] | None = None,
                                fy_options: list | None = None,
                                selected_fy: int | None = None,
                                society_id: int | None = None) -> html.Div:
    """Account profile page that includes both the account fields and the
    ledger transaction table below it, matching the CB2024-2025.xlsx layout."""
    from app.dash_apps.drilldown.registry import to_plural

    auth_data  = auth_data or {}
    role  = auth_data.get("role", "guest")
    allowed    = _perms_for(role, entity, auth_data.get("user_type"))
    entity_plural = to_plural(entity)
    hidden = _context_hidden_fields(filters)

    record_dict = (record.to_dict(include_calculated=True)
                   if hasattr(record, "to_dict") else record)
    pk_val = record_dict.get("id", "")

    # ── Resolve the society_id used for asset URL construction ───────────
    (
        record_dict.get("society_id")
        if record_dict.get("society_id") is not None
        else society_id
    )

    visible_fields = [
        f for f in fields
        if f.get("field") not in hidden
        and _field_visible(entity_plural, f.get("field"), role)
        and (not f.get("admin_only") or role == "admin")
    ]

    def _field_cell(f: dict) -> html.Div:
        val = _display_value(f["field"], record_dict)
        fmt = f.get("format")
        if fmt in _FIELD_FORMATTERS and val is not None:
            val = _FIELD_FORMATTERS[fmt](val)
        elif val is None:
            val = "—"
        elif isinstance(val, bool):
            val = html.Span("✓ Active" if val else "✗ Inactive",
                            style={"color": "#17976e" if val else "#de5c52", "fontWeight": "600"})
        elif isinstance(val, (date, datetime)):
            val = _format_datetime(val)
        elif isinstance(val, Decimal):
            val = f"₹{val:,.2f}"
        elif isinstance(val, str):
            val = _humanize_string(val)
        else:
            val = str(val)

        return html.Div([
            html.Div([
                html.I(className=f.get("icon", "fas fa-circle-dot"),
                       style={"color": color, "fontSize": "9px",
                              "marginRight": "5px"}),
                html.Span(f["label"],
                          style={"color": "#7d8ea3", "fontSize": "10px",
                                 "fontWeight": "600", "textTransform": "uppercase"}),
            ], style={"marginBottom": "3px"}),
            html.Div(val, style={
                "fontSize": "13px", "fontWeight": "500", "color": "#15304f",
                "wordBreak": "break-word",
            }),
        ], style={
            "padding": "10px 12px",
            "background": "rgba(248,251,255,0.6)",
            "borderRadius": "10px",
            "border": "1px solid rgba(200,215,235,0.35)",
        })

    text_cells = [_field_cell(f) for f in visible_fields]

    # ── Ledger table ────────────────────────────────────────────────────
    ledger_section = []
    if ledger_rows is not None:
        ledger_columns = [
            {"name": "Date", "field": "row_date"},
            {"name": "Account", "field": "account_name"},
            {"name": "Entity", "field": "entity_name"},
            {"name": "Particulars", "field": "particulars"},
            {"name": "CB Folio", "field": "cb_folio"},
            {"name": "Debit", "field": "debit", "format": "currency"},
            {"name": "Credit", "field": "credit", "format": "currency"},
            {"name": "Running Balance", "field": "running_balance", "format": "currency"},
        ]

        def _ledger_row(r):
            rd = r.to_dict(include_calculated=True) if hasattr(r, "to_dict") else dict(r)
            row_type = rd.get("row_type")
            style = {}
            if row_type == "bf":
                style = {"backgroundColor": "#fff3cd", "fontWeight": "700"}
            elif row_type == "closing":
                style = {"backgroundColor": "#d4edda", "fontWeight": "700"}
            elif row_type == "depreciation":
                style = {"backgroundColor": "#e2e3ff"}
            elif rd.get("running_balance", 0) < 0:
                style = {"backgroundColor": "#f8d7da"}

            cells = []
            for c in ledger_columns:
                field_key = c.get("field") or c.get("name") or ""
                val = _display_value(field_key, rd)
                fmt = c.get("format")
                if fmt in _FIELD_FORMATTERS and val is not None:
                    val = _FIELD_FORMATTERS[fmt](val)
                elif val is None:
                    val = "—"
                elif isinstance(val, (date, datetime)):
                    val = _format_datetime(val)
                elif isinstance(val, (Decimal, float)):
                    val = f"₹{float(val):,.2f}"
                elif isinstance(val, str):
                    val = _humanize_string(val)
                else:
                    val = str(val)
                cells.append(html.Td(val, style={
                    "fontSize": "12px", "verticalAlign": "middle", "padding": "6px 8px",
                }))
            return html.Tr(cells, style=style)

        header_cells = []
        for c in ledger_columns:
            header_cells.append(html.Th(c["name"], style={
                "fontSize": "11px", "fontWeight": "700", "color": "#7d8ea3",
                "padding": "8px",
            }))

        body_rows = [_ledger_row(r) for r in (ledger_rows or [])]
        if not body_rows:
            body_rows = [html.Tr(html.Td(
                html.Div([
                    html.I(className="fas fa-inbox me-2",
                           style={"color": "#ccc", "fontSize": "20px"}),
                    html.Div("No ledger entries found",
                             style={"color": "#aaa", "fontSize": "13px",
                                    "marginTop": "4px"}),
                ], className="text-center", style={"padding": "16px 0"}),
                colSpan=len(ledger_columns),
            ))]

        ledger_table = dbc.Table([
            html.Thead(html.Tr(header_cells)),
            html.Tbody(body_rows),
        ], bordered=False, hover=True, responsive=True, size="sm",
           style={"marginTop": "4px", "marginBottom": "0"})

        # FY selector + Export for ledger
        fy_opts = fy_options or []
        sel_fy = selected_fy
        ledger_header = html.Div([
            html.Div([
                html.I(className="fas fa-book me-2", style={"color": color}),
                html.Strong("Ledger", style={"fontSize": "13px"}),
                dbc.Badge(f"FY {sel_fy}-{str(sel_fy + 1)[-2:]}" if sel_fy else "—",
                          color="primary", className="ms-2",
                          style={"fontSize": "10px"}),
            ], style={"display": "flex", "alignItems": "center", "marginBottom": "8px"}),
            html.Div([
                dbc.Select(
                    id={"type": "list-fy-select", "entity": "ledger"},
                    options=[{"label": f"FY {fy}-{str(fy + 1)[-2:]}", "value": fy}
                             for fy in fy_opts],
                    value=sel_fy,
                    size="sm",
                    style={"width": "110px", "fontSize": "11px",
                           "borderRadius": "8px", "display": "inline-block"},
                ),
                dbc.Button(
                    [html.I(className="fas fa-file-excel me-1"), "Export Ledger"],
                    id={"type": "btn-fy-export", "entity": "ledger"},
                    size="sm", color="primary", outline=True,
                    disabled=(not pk_val),
                    title=("Open an account first" if not pk_val else None),
                    style={"fontSize": "11px", "borderRadius": "8px",
                           "fontWeight": "600"},
                ),
                dcc.Download(id={"type": "fy-export-trigger", "entity": "ledger"}),
            ], style={"display": "flex", "alignItems": "center", "gap": "8px", "flexWrap": "wrap"}),
        ], style={"padding": "10px 16px",
                   "background": "linear-gradient(180deg,rgba(255,255,255,0.85),rgba(248,251,255,0.95))"})

        ledger_section = html.Div([
            ledger_header,
            html.Div(ledger_table, style={"overflowX": "auto", "maxHeight": "420px",
                                          "overflowY": "auto", "padding": "0 16px 12px"}),
        ], style={
            "borderRadius": "16px",
            "border": "1px solid rgba(255,255,255,0.65)",
            "boxShadow": "0 10px 30px rgba(15,23,42,0.08)",
            "overflow": "hidden",
        })

    # ── Action buttons filtered by role ─────────────────────────────────
    action_btns = []
    for act in (actions or []):
        act_id = act.get("action_id", "")
        act_roles = act.get("roles")
        if act_roles and role not in act_roles:
            continue
        if not _action_visible(record_dict, act):
            continue
        if act_id == "edit" and "edit" not in allowed:
            continue
        if act_id == "delete" and "delete" not in allowed:
            continue
        act_label = act["label"]
        act_color = act.get("color", "primary")
        act_icon = act.get("icon", "fa-bolt")
        action_btns.append(dbc.Button(
            [html.I(className=f"fas {act_icon} me-2"), act_label],
            id={"type": "profile-action", "entity": entity, "pk": str(pk_val),
                "action": act_id, "target": act.get("target_card") or ""},
            n_clicks=0, color=act_color, size="sm",
            className="me-2 mb-2",
            style={"borderRadius": "10px", "fontWeight": "600"},
        ))

    return html.Div([
        html.Div(
            html.Div([
                html.Div([
                    html.Div(
                        html.I(className=f"fas {icon}",
                               style={"color": "#fff", "fontSize": "16px"}),
                        style={
                            "width": "38px", "height": "38px",
                            "borderRadius": "10px",
                            "background": f"linear-gradient(135deg,{color},{color}aa)",
                            "display": "flex", "alignItems": "center",
                            "justifyContent": "center", "marginRight": "12px",
                        },
                    ),
                    html.Div([
                        html.Strong(title, style={"fontSize": "14px"}),
                        html.Div(f"ID: {pk_val}",
                                 style={"fontSize": "11px", "color": "#999"}),
                    ]),
                ], style={"display": "flex", "alignItems": "center"}),
            ], style={"display": "flex", "justifyContent": "space-between",
                      "alignItems": "center"}),
            style={"padding": "12px 16px",
                   "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
        ),
        html.Div([
            # Ledger first, Account Profile below it.
            html.Div(ledger_section, style={"marginBottom": "14px"}) if ledger_section else None,
            html.Div(
                text_cells,
                style={
                    "display": "grid",
                    "gridTemplateColumns": "repeat(2, 1fr)",
                    "gap": "10px",
                    "marginBottom": "14px",
                },
            ) if text_cells else None,
            html.Div([
                html.Hr(style={"margin": "4px 0 12px", "opacity": "0.2"}),
                html.Div(action_btns,
                         style={"display": "flex", "flexWrap": "wrap",
                                "gap": "6px"}),
            ]) if action_btns else None,
        ], style={"padding": "16px", "maxHeight": "620px",
                  "overflowY": "auto"}),
    ], style={
        "borderRadius": "16px", "border": f"1px solid {color}22",
        "boxShadow": f"0 10px 30px {color}18",
        "background": "linear-gradient(180deg,rgba(255,255,255,0.92),rgba(248,251,255,0.88))",
        "backdropFilter": "blur(12px)", "overflow": "hidden",
    })


# ════════════════════════════════════════════════════════════════════════════
# FORM CARD RENDERER
# ════════════════════════════════════════════════════════════════════════════

def render_form_card(card_id: str, title: str, icon: str,
                     entity: str, fields: list[dict],
                     submit_label: str = "Save",
                     prefill: dict | None = None,
                     color: str = "#17976e",
                     society_id: int | None = None,
                     role: str | None = None,
                     auth_data: dict | None = None) -> html.Div:
    from app.dash_apps.drilldown.registry import to_plural
    prefill = dict(prefill or {})
    if not prefill.get("id"):
        # New-entry form (no existing row id) — layer _NEW_FORM_DEFAULTS
        # (schema_introspect.py) under whatever the caller already supplied,
        # so e.g. events.open_to defaults to "all" and asset disposal
        # fields default to their at-rest values, without ever overwriting
        # an explicit profile-scoped prefill the caller set intentionally.
        from app.dash_apps.drilldown.schema_introspect import _NEW_FORM_DEFAULTS
        for k, v in _NEW_FORM_DEFAULTS.get(to_plural(entity), {}).items():
            prefill.setdefault(k, v)
    entity_plural = to_plural(entity)
    fields = [f for f in fields if _field_visible(entity_plural, f.get("id"), role or "admin")]

    # Apply field_config visibility rules
    try:
        from app.utils.field_config import get_default, get_tooltip  # noqa: F401
        from app.utils.field_config import is_visible as fc_visible
        fields = [f for f in fields if fc_visible(entity_plural, f.get("id"), role or "admin")]
    except ImportError:
        pass

    # Owner's self-service "Raise Concern" form shares its schema-driven
    # apartment_id field with Admin's "pick any flat" picker (see
    # _concern_wait_banner's docstring above) — that field is an ordinary
    # FK dropdown with no built-in role restriction, so an apartment-role
    # user could otherwise change it away from their own flat. The actual
    # value is always pinned server-side regardless (handle_form_submit in
    # drilldown_callbacks.py), but showing an editable picker that doesn't
    # do anything would just be confusing, so it's hidden here and replaced
    # with a short locked-flat note instead.
    _owner_locked_apartment_field = (
        entity_plural in ("concerns", "apartment_users") and (role or "admin") == "apartment"
    )
    if _owner_locked_apartment_field:
        fields = [f for f in fields if f.get("id") != "apartment_id"]


    # The society 'plan' is owned by the platform (master): a society admin can
    # see it on the list/profile (rendered read-only there) but must NOT change
    # it from the Edit form — plan changes are a master-only billing action.
    if entity == "society" and prefill.get("id") and (role or "admin") != "master":
        fields = [f for f in fields if f.get("id") != "plan"]

    # Hide onboarding/operational details when editing a society from the
    # master portal (focuses the form on billing/auth).
    if entity == "society" and (role or "admin") == "master":
        master_hidden = {
            "primary_bank_account_id", "secretary_name", "secretary_phone", "secretary_email",
            "secretary_sign", "payment_qr", "login_background", "logo", "calc_start_date",
        }
        fields = [f for f in fields if f.get("id") not in master_hidden]

    # A "role"-mode drill-in field (e.g. receipts.entity_id + receipts.role)
    # sets BOTH columns from one tap in the picker modal — the sibling role
    # column would otherwise still render as its own plain CHECK-options
    # select, letting it drift out of sync with the picker's choice. Hide
    # it here; its value travels as a form-field-hidden input alongside the
    # drill-in field itself (see the "drillin" branch below).
    for f in fields:
        if f.get("type") == "drillin" and (f.get("drillin") or {}).get("mode") == "role":
            _role_fid = f["drillin"]["role_field"]
            fields = [x for x in fields if x.get("id") != _role_fid]
            break

    form_rows = [
          dcc.Input(id={"type":"form-entity-pk","entity":entity},
                    type="hidden", value=str(prefill.get("id",""))),
      ]

    # ── Universal Entity Banner ──────────────────────────────────────────────────
    banner_text = _ENTITY_BANNERS.get(entity)
    if banner_text:
        form_rows.append(dbc.Alert(
            [
                html.I(className="fas fa-info-circle me-2"),
                banner_text
            ],
            color="info",
            style={"fontSize": "12px", "padding": "8px 12px", "borderRadius": "8px", "marginBottom": "14px"}
        ))

    if _owner_locked_apartment_field and not prefill.get("id"):
        locked_msg = "This concern will be raised for your own flat." if entity_plural == "concerns" else "This member will be added to your own flat."
        form_rows.append(dbc.Alert(
            [html.I(className="fas fa-lock me-2"), locked_msg],
            color="secondary",
            style={"fontSize": "12px", "fontWeight": "600", "padding": "8px 12px"},
        ))

    # ── Concern QR — Edit form only, never New (concern has no id yet, and
    # qr_payload isn't generated until _save_concern's INSERT completes) ──
    if entity == "concern" and prefill.get("id"):
        try:
            from app.services.qr_service import generate_qr_code
            qr_society_id = prefill.get("society_id") or society_id
            qr_img, qr_payload = generate_qr_code(qr_society_id, "CON", prefill["id"])
            if qr_img:
                form_rows.append(html.Div([
                    html.Div([
                        html.I(className="fas fa-qrcode",
                               style={"color": "#aaa", "fontSize": "10px", "marginRight": "5px"}),
                        html.Span("Concern QR", style={"color": "#7d8ea3", "fontSize": "10px",
                                                        "fontWeight": "600", "textTransform": "uppercase"}),
                    ], style={"marginBottom": "5px"}),
                    html.Img(src=qr_img, style={
                        "maxWidth": "140px", "maxHeight": "140px", "borderRadius": "8px",
                        "border": "1px solid rgba(0,0,0,0.08)", "objectFit": "contain",
                        "background": "#fff", "padding": "4px", "display": "block",
                    }),
                    html.Div(qr_payload, style={
                        "fontSize": "10px", "color": "#7d8ea3",
                        "fontFamily": "monospace", "marginTop": "4px",
                    }),
                ], style={
                    "marginBottom": "14px", "padding": "10px",
                    "background": "rgba(248,251,255,0.7)", "borderRadius": "10px",
                    "border": "1px solid rgba(200,215,235,0.4)",
                }))
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  concern QR render failed on edit form: {e}")

    for f in fields:
        fid      = f["id"]
        pre_val  = prefill.get(fid)
        ftype    = f.get("type", "text")
        required = f.get("required", False)
        label_txt = f["label"] + (" *" if required else "")

        # Apply pre-fill from field_config if no explicit prefill
        if pre_val is None:
            try:
                from app.utils.field_config import get_default as fc_default
                pre_val = fc_default(entity_plural, fid)
            except ImportError:
                pass

        # Build label with tooltip
        label_children = [label_txt]
        try:
            from app.utils.field_config import get_tooltip as fc_tooltip
            from app.utils.field_config import is_editable as fc_editable
            tooltip_text = fc_tooltip(entity_plural, fid)
            if tooltip_text:
                label_children.append(
                    html.Span("?", className="field-tooltip-icon", **{"data-tooltip": tooltip_text})
                )
            # Apply read-only if not editable
            if not fc_editable(entity_plural, fid, role or "admin"):
                ftype = "readonly"
        except ImportError:
            pass

        if ftype == "select" and f.get("dynamic_options"):
            from app.dash_apps.drilldown.schema_introspect import (
                load_dynamic_select_options,
            )
            opts = load_dynamic_select_options(f["dynamic_options"], society_id)
            ctrl = dcc.Dropdown(
                id={"type": "form-field", "entity": entity, "field": fid},
                options=opts, value=pre_val,
                placeholder=f"Select {f['label']}…",
                clearable=not required,
                style={"fontSize": "13px"},
            )
        elif ftype == "select" and f.get("options_from"):
            from app.dash_apps.drilldown.schema_introspect import load_fk_options
            opts = load_fk_options(f["options_from"])
            ctrl = dcc.Dropdown(
                id={"type": "form-field", "entity": entity, "field": fid},
                options=opts, value=pre_val,
                placeholder=f"Select {f['label']}…",
                clearable=not required,
                style={"fontSize": "13px"},
            )
        elif ftype == "select":
            # Support both plain string options (existing behavior — e.g.
            # boolean true/false, CHECK-constraint values) and explicit
            # {"label":..., "value":...} dict options (added for
            # events.open_to via _EXPLICIT_SELECT_OPTIONS).
            opts = [
                o if isinstance(o, dict) else {"label": o.title(), "value": o}
                for o in f.get("options", [])
            ]
            
            # Filter user_type options for apartment_users based on the logged-in resident's own type.
            # NB: `entity` is the SINGULAR name here ("apartment_user"); comparing it to the plural meant this
            # filter never ran and every resident was offered "Owner" in the dropdown.
            if entity_plural == "apartment_users" and fid == "user_type" and role == "apartment":
                caller_type = (auth_data or {}).get("user_type")
                if caller_type == "owner":
                    opts = [o for o in opts if o["value"] in ("family", "tenant", "visitor")]
                elif caller_type in ("family", "tenant"):
                    opts = [o for o in opts if o["value"] == "visitor"]
                else:
                    opts = []

            if entity == "polls" and fid == "open_to":
                ctrl = dbc.RadioItems(
                    id={"type": "form-field", "entity": entity, "field": fid},
                    options=opts, value=pre_val or "no_dues",
                    inline=True, style={"fontSize": "13px", "marginTop": "8px"}
                )
            else:
                ctrl = dcc.Dropdown(
                    id={"type": "form-field", "entity": entity, "field": fid},
                    options=opts, value=pre_val,
                    placeholder=f"Select {f['label']}…",
                    clearable=not required,
                    style={"fontSize": "13px"},
                )
        elif ftype == "textarea":
            ctrl = dbc.Textarea(
                id={"type": "form-field", "entity": entity, "field": fid},
                value=str(pre_val) if pre_val is not None else "",
                placeholder=f["label"], rows=3,
                style={"fontSize": "13px", "borderRadius": "10px"},
            )
        elif ftype == "date":
            _iso_pre = _parse_date_entry(pre_val) if isinstance(pre_val, str) else None
            if not _iso_pre and pre_val not in (None, ""):
                _iso_pre = _parse_date_entry(_format_date_entry(pre_val))
            ctrl = dcc.DatePickerSingle(
                id={"type": "form-field-date", "entity": entity, "field": fid},
                date=_iso_pre or today_ist().isoformat(),
                display_format="DD/MM/YYYY",
                style={"fontSize": "13px", "borderRadius": "10px"},
            )

        elif ftype == "time":
            ctrl = dbc.Input(
                id={"type": "form-field", "entity": entity, "field": fid},
                type="time",
                value=str(pre_val) if pre_val else "",
                style={"fontSize": "13px", "borderRadius": "10px"},
            )

        elif ftype == "drillin":
            # Tap-through card picker (New Receipt/Expense/Concern/… entity
            # selection) — replaces a raw numeric entity_id input or a long
            # flat FK dropdown. See app/dash_apps/drilldown/drillin.py and
            # drillin_callbacks.py for the modal + its wiring.
            from app.dash_apps.drilldown.drillin import (
                TABLE_ICON_COLOR,
                drillin_label_for,
                role_target_table,
            )
            drillin_cfg = f.get("drillin") or {}
            d_mode = drillin_cfg.get("mode")
            role_fid = drillin_cfg.get("role_field") if d_mode == "role" else None
            role_val = prefill.get(role_fid) if role_fid else None

            target_table = None
            if d_mode == "role" and role_val:
                _tt = role_target_table(drillin_cfg, role_val)
                target_table = _tt["table"] if _tt else None
            elif d_mode == "single":
                target_table = drillin_cfg.get("table")

            picked_label = None
            if pre_val and target_table:
                picked_label = drillin_label_for(target_table, pre_val, society_id)

            icon, color = (TABLE_ICON_COLOR.get(target_table, ("fas fa-hand-pointer", "#7d8ea3"))
                           if target_table else ("fas fa-hand-pointer", "#7d8ea3"))
            role_label = (drillin_cfg.get("roles", {}).get(role_val) or {}).get("label") if role_val else None
            if picked_label:
                display_text = f"{role_label + ': ' if role_label and d_mode == 'role' else ''}{picked_label}"
            else:
                display_text = "Tap to select…"

            hidden_inputs = [
                dcc.Input(
                    id={"type": "form-field-hidden", "entity": entity, "field": fid},
                    type="hidden", value=str(pre_val) if pre_val else "",
                ),
            ]
            if role_fid:
                hidden_inputs.append(dcc.Input(
                    id={"type": "form-field-hidden", "entity": entity, "field": role_fid},
                    type="hidden", value=str(role_val) if role_val else "",
                ))

            ctrl = html.Div([
                *hidden_inputs,
                html.Div([
                    html.I(className=f"{icon} me-2", style={"color": color}),
                    html.Span(display_text, style={
                        "flex": "1",
                        "color": "#2a3b52" if picked_label else "#9aa7b8",
                        "fontWeight": "600" if picked_label else "400",
                    }),
                    html.I(className="fas fa-chevron-right", style={"color": "#c2cdda", "fontSize": "11px"}),
                ], id={"type": "drillin-trigger", "entity": entity, "field": fid},
                   n_clicks=0,
                   style={
                       "display": "flex", "alignItems": "center",
                       "padding": "10px 12px", "borderRadius": "10px",
                       "border": "1px solid #dbe3ee", "background": "#fff",
                       "cursor": "pointer", "fontSize": "13px",
                   }),
            ])

        elif ftype == "readonly":
            ctrl = dbc.Input(
                id={"type": "form-field", "entity": entity, "field": fid},
                value=str(pre_val) if pre_val is not None else "",
                disabled=True,
                style={"fontSize": "13px", "borderRadius": "10px",
                       "background": "#f5f7fa"},
            )
        elif ftype == "image_upload":
            cam_vid_id   = f"cam-vid-{entity}-{fid}"
            cam_cvs_id   = f"cam-cvs-{entity}-{fid}"
            cam_snap_id  = f"cam-snap-{entity}-{fid}"
            cam_stop_id  = f"cam-stop-{entity}-{fid}"
            cam_btn_id   = f"cam-btn-{entity}-{fid}"
            prev_img_id  = f"cam-prev-{entity}-{fid}"
            hidden_marker = f'"entity": "{entity}", "field": "{fid}"'
  
            _btn_base = {
                "display":       "inline-flex",
                "alignItems":    "center",
                "justifyContent":"center",
                "cursor":        "pointer",
                "userSelect":    "none",
                "borderRadius":  "8px",
                "fontSize":      "12px",
                "fontWeight":    "600",
                "padding":       "6px 14px",
                "border":        "none",
            }
  
            ctrl = [
                html.Div([
                    dcc.Upload(
                        id={"type": "form-upload", "entity": entity,
                            "field": fid},
                        children=html.Div([
                            html.I(className="fas fa-cloud-upload-alt me-1"),
                            "Upload / Drop",
                        ], style={"fontSize": "12px"}),
                        style={
                            "flex":         "1",
                            "height":       "42px",
                            "lineHeight":   "42px",
                            "borderWidth":  "2px",
                            "borderStyle":  "dashed",
                            "borderRadius": "10px",
                            "textAlign":    "center",
                            "borderColor":  "#667eea",
                            "background":   "rgba(102,126,234,0.04)",
                            "cursor":       "pointer",
                            "color":        "#667eea",
                            "minWidth":     "110px",
                        },
                        multiple=False, accept="image/*",
                    ),
  
                    html.Div(
                        [html.I(className="fas fa-camera me-1"), "Camera"],
                        id=cam_btn_id,
                        **{
                            "data-cam-video":  cam_vid_id,
                            "data-cam-canvas": cam_cvs_id,
                            "data-cam-snap":   cam_snap_id,
                            "data-cam-stop":   cam_stop_id,
                        },
                        style={
                            **_btn_base,
                            "flex":       "0 0 auto",
                            "height":     "42px",
                            "border":     "2px dashed #1abc9c",
                            "background": "rgba(26,188,156,0.06)",
                            "color":      "#1abc9c",
                            "padding":    "0 14px",
                        },
                    ),
                ], style={"display": "flex", "gap": "8px",
                          "marginBottom": "8px"}),
  
                html.Video(
                    id=cam_vid_id,
                    autoPlay=True, muted=True,
                    style={
                        "width":         "100%",
                        "maxHeight":     "200px",
                        "borderRadius":  "10px",
                        "display":       "none",
                        "objectFit":     "cover",
                        "background":    "#111",
                        "marginBottom":  "6px",
                    },
                ),
                html.Canvas(id=cam_cvs_id, style={"display": "none"}),
  
                html.Div([
                    html.Div(
                        [html.I(className="fas fa-circle me-1"), "Snap"],
                        id=cam_snap_id,
                        **{
                            "data-cam-video":     cam_vid_id,
                            "data-cam-canvas":    cam_cvs_id,
                            "data-cam-btn":       cam_btn_id,   # ← NEW: lets snapCamCapture reset the Camera button label
                            "data-cam-stop":      cam_stop_id,
                            "data-preview-id":    prev_img_id,
                            "data-hidden-marker": hidden_marker,
                        },
                        style={
                            **_btn_base,
                            "background": "#de5c52",
                            "color":      "#fff",
                            "display":    "none",
                        },
                    ),
                    html.Div(
                        [html.I(className="fas fa-stop me-1"), "Stop"],
                        id=cam_stop_id,
                        **{
                            "data-cam-video": cam_vid_id,
                            "data-cam-btn":   cam_btn_id,
                            "data-cam-snap":  cam_snap_id,
                        },
                        style={
                            **_btn_base,
                            "background": "#7d8ea3",
                            "color":      "#fff",
                            "display":    "none",
                        },
                    ),
                ], style={"display": "flex", "gap": "6px",
                          "justifyContent": "center",
                          "marginBottom":   "6px"}),
  
                dcc.Input(
                    id={"type": "form-field-hidden", "entity": entity,
                        "field": fid},
                    type="hidden", value=pre_val or "",
                ),
  
                # ── Edit-form existing image preview ──────────────────────
                # When editing a record that already has an image, show it
                # here so the user can see what is currently stored before
                # deciding to replace it.  A new upload or camera snap will
                # overwrite this div via the handle_image_upload /
                # handle_camera_capture server callbacks.
                html.Div(
                    id={"type": "image-preview", "entity": entity,
                        "field": fid},
                    style={"marginTop": "4px"},
                    children=(
                        [
                            html.Img(
                                src=get_image_url(
                                    str(pre_val).strip(),
                                    society_id,
                                    entity,
                                    prefill.get("id"),
                                ),
                                style={
                                    "maxWidth":     "200px",
                                    "maxHeight":    "150px",
                                    "borderRadius": "8px",
                                    "border":       "1px solid #ddd",
                                    "display":      "block",
                                    "objectFit":    "cover",
                                },
                            ),
                            html.Small(
                                "Current image — upload or snap to replace",
                                style={
                                    "color":     "#7d8ea3",
                                    "fontSize":  "11px",
                                    "marginTop": "4px",
                                    "display":   "block",
                                },
                            ),
                        ]
                        if pre_val
                        and isinstance(pre_val, str)
                        and pre_val.strip()
                        and get_image_url(
                            str(pre_val).strip(), society_id, entity, prefill.get("id")
                        )
                        else []
                    ),
                ),
  
                html.Img(
                    id=prev_img_id,
                    style={
                        "display":      "none",
                        "maxWidth":     "100%",
                        "maxHeight":    "160px",
                        "borderRadius": "8px",
                        "marginTop":    "6px",
                        "border":       "1px solid #ddd",
                    },
                ),
            ]
        elif ftype == "account_dropdown_event_ticket":
            # Only NULL, or the "Event Ticket" (4240) header itself, or one
            # of its direct children (e.g. "Holi" = 4241) — an event isn't
            # allowed to post to an unrelated account.
            _acc_opts = [{"label": "— None —", "value": ""}]
            if society_id:
                try:
                    _rows = db._execute(
                        "SELECT id, name FROM accounts "
                        "WHERE society_id=%s AND (id=4240 OR parent_account_id=4240) " # not robust
                        "ORDER BY (id=4240) DESC, name", # not robust
                        (society_id,),
                        fetch_all=True,
                    ) or []
                    _acc_opts += [
                        {"label": f"{r['id']} — {r['name']}", "value": r["id"]}
                        for r in _rows
                    ]
                except Exception as _e:  # noqa: BLE001
                    print(f"⚠️  event ticket account dropdown load error: {_e}")
            _pre_acc = int(pre_val) if pre_val not in (None, "", "None") else None
            ctrl = dcc.Dropdown(
                id={"type": "form-field", "entity": entity, "field": fid},
                options=_acc_opts,
                value=_pre_acc,
                placeholder="Select Event Ticket account (optional)…",
                clearable=False,
                style={"fontSize": "13px"},
                optionHeight=40,
            )
        elif ftype in ("account_dropdown_receipt", "account_dropdown_expense", "account_dropdown_cr", "account_dropdown_dr", "account_dropdown_asset"):
            _drcr = None
            _ph = "Select account…"
            if ftype in ("account_dropdown_receipt", "account_dropdown_cr"):
                _drcr = "Cr"
                _ph = "Select income account…"
            elif ftype in ("account_dropdown_expense", "account_dropdown_dr"):
                _drcr = "Dr"
                _ph = "Select expense account…"
            elif ftype == "account_dropdown_asset":
                _drcr = "Dr"
                _ph = "Select asset account…"

            _acc_opts = []
            if society_id:
                try:
                    query = "SELECT id, COALESCE(tab_name,'') AS tab_name, name FROM accounts WHERE society_id=%s"
                    params = [society_id]
                    if _drcr:
                        query += " AND drcr_account=%s"
                        params.append(_drcr)
                    query += " ORDER BY tab_name, name"
                    
                    _rows = db._execute(query, tuple(params), fetch_all=True) or []
                    _acc_opts = [
                        {
                            "label": f"{r['id']} — {r['tab_name']} — {r['name']}",
                            "value": r["id"],
                        }
                        for r in _rows
                    ]
                except Exception as _e:  # noqa: BLE001
                    print(f"⚠️  account dropdown load error: {_e}")
            # Resolve pre_val: could be an int id already, or None
            _pre_acc = int(pre_val) if pre_val not in (None, "", "None") else None
            ctrl = dcc.Dropdown(
                id={"type": "form-field", "entity": entity, "field": fid},
                options=_acc_opts,
                value=_pre_acc,
                placeholder=_ph,
                clearable=False,
                style={"fontSize": "13px"},
                optionHeight=40,
            )
        else:
            extra_props = {"step": "any"} if ftype == "number" else {}
            ctrl = dbc.Input(
                id={"type": "form-field", "entity": entity, "field": fid},
                type=ftype,
                value=str(pre_val) if pre_val is not None else "",
                placeholder=f["label"],
                style={"fontSize": "13px", "borderRadius": "10px"},
                **extra_props
            )

        _row = dbc.Row([
            dbc.Col(
                dbc.Label(label_children,
                          style={"fontSize": "12px", "fontWeight": "500",
                                 "color": "#555"}),
                width=4, style={"paddingTop": "6px"},
            ),
            dbc.Col(ctrl, width=8),
        ], className="mb-2")

        # Payment-mode-conditional visibility: cheque_no only matters for
        # mode='cheque', transaction_id only for the reference-number modes
        # (upi/card/bank/crypto) — cash needs neither. Wrapped (rather than
        # left always-visible) so Receipts/Expenses don't ask for a cheque
        # number when the payer chose UPI, or vice versa. Initial display
        # is computed server-side from the current/prefilled mode (avoids
        # a flash of the wrong fields on load); mode_conditional_
        # callbacks.py's clientside callback keeps it in sync as the user
        # changes the Mode dropdown, entity-scoped via MATCH so it only
        # ever touches receipts/expenses rows.
        if fid in ("cheque_no", "transaction_id") and entity_plural in ("receipts", "expenses"):
            _cur_mode = prefill.get("mode")
            if _cur_mode is None:
                try:
                    from app.utils.field_config import get_default as _fc_default
                    _cur_mode = _fc_default(entity_plural, "mode")
                except ImportError:
                    _cur_mode = "cash"
            _visible = (
                (fid == "cheque_no" and _cur_mode == "cheque") or
                (fid == "transaction_id" and _cur_mode in ("upi", "card", "bank", "crypto"))
            )
            form_rows.append(html.Div(
                _row,
                id={"type": "mode-conditional-row", "entity": entity, "field": fid},
                style={} if _visible else {"display": "none"},
            ))
        else:
            form_rows.append(_row)

    if entity == "patrol_location":
        # Interactive map widget for dropping a pin to get lat/lon
        map_html = html.Div(
            id={"type": "patrol-map-container", "entity": entity},
            style={"height": "300px", "width": "100%", "marginTop": "10px", "borderRadius": "10px", "border": "1px solid #ccc", "zIndex": 1},
        )
        dummy_out = html.Div(id={"type": "patrol-map-dummy", "entity": entity}, style={"display": "none"})
        # Hidden trigger button — clicking the map fires a real native click
        # on this button (via JS .click()), which Dash tracks through its
        # normal n_clicks mechanism. A *separate* clientside callback then
        # Outputs the picked coordinates directly into the lat/lon form-
        # field "value" props (see patrol_map_callbacks.py) — the same
        # proven Output-based pattern used by qty_stepper_callbacks.py,
        # rather than trying to poke React-controlled inputs from outside
        # Dash's own callback graph.
        picked_trigger = html.Button(
            id={"type": "patrol-map-picked", "entity": entity},
            style={"display": "none"},
            **{"data-lat": "", "data-lon": ""},
        )
        coord_readout = html.Div(
            id={"type": "patrol-map-readout", "entity": entity},
            style={"fontSize": "11px", "color": "#777", "marginTop": "4px"},
        )
        form_rows.append(dbc.Row([
            dbc.Col(dbc.Label("Pick Location on Map", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=12),
            dbc.Col(map_html, width=12),
            dbc.Col(coord_readout, width=12),
            dummy_out,
            picked_trigger,
        ], className="mb-2"))

    # ── Expense-form TDS autofill plumbing (2026-09) ────────────────────────
    # A dcc.Store to carry the server-computed TDS suggestion (tds_pct,
    # tds_section, pan_captured, pan_warning, …) — see expense_tds_autofill()
    # in drilldown_callbacks.py — plus a banner placeholder right under the
    # entity_id drill-in field that expense_tds_pan_banner() fills in with a
    # PAN warning when TDS applies and no PAN is on file for the picked
    # vendor. Both previously had nowhere to render, so the computed
    # pan_warning payload never reached the UI.
    if entity_plural == "expenses":
        form_rows.append(dcc.Store(id={"type": "tds-autofill", "entity": "expense"}, data={}))
        form_rows.append(html.Div(id={"type": "tds-pan-banner", "entity": "expense"}))

    # Filter out None (the PK input was only added once)
    form_rows = [r for r in form_rows if r is not None]

    # Build form header
    form_header = html.Div(
        html.Div([
            html.Div(
                html.I(className=f"fas {icon}",
                       style={"color": "#fff", "fontSize": "15px"}),
                style={
                    "width": "34px", "height": "34px",
                    "borderRadius": "9px",
                    "background": f"linear-gradient(135deg,{color},{color}aa)",
                    "display": "flex", "alignItems": "center",
                    "justifyContent": "center",
                    "marginRight": "10px", "flexShrink": "0",
                },
            ),
            html.Strong(title, style={"fontSize": "13px"}),
        ], style={"display": "flex", "alignItems": "center"}),
        style={"padding": "10px 16px",
               "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
    )

    # Build form banner (user-friendly help text)
    form_banner = None
    try:
        from app.utils.field_config import get_banner
        mode = "edit" if prefill.get("id") else "new"
        banner_text = get_banner(entity_plural, mode)
        if banner_text:
            form_banner = html.Div(
                banner_text,
                className="form-banner",
            )
    except ImportError:
        pass

    return html.Div([
        form_header,
        form_banner,
        html.Div([
            html.Div([
                html.Div(form_rows),
                dbc.Button(
                    [html.I(className="fas fa-check me-2"), submit_label],
                    id={"type": "form-submit", "entity": entity,
                        "card_id": card_id},
                    n_clicks=0, color="success", className="mt-3 w-100",
                    style={"borderRadius": "12px", "fontWeight": "700"},
                ),
            ], style={"flex": "1", "minWidth": "260px"}),
            _payment_qr_banner(entity_plural, society_id, prefill),
            _concern_wait_banner(entity_plural, prefill),
            _compliance_rules_banner(entity_plural, _resolve_society_state(prefill, society_id)),
        ], style={"padding": "16px", "maxHeight": "520px",
                  "overflowY": "auto", "display": "flex",
                  "flexWrap": "wrap", "gap": "16px", "alignItems": "flex-start"}),
    ], style={
        "borderRadius": "16px", "border": f"1px solid {color}22",
        "boxShadow": f"0 10px 30px {color}18",
        "background": "linear-gradient(180deg,rgba(255,255,255,0.92),rgba(248,251,255,0.88))",
        "overflow": "hidden",
    })


# Generic (schema-driven) entities whose "New" form collects money that is
# credited to the society, and should therefore show the payment QR so the
# payer can scan-and-pay right there. "events" is included because an event's
# account_id can point at an income/Cr account (e.g. an "Event
# Ticket" account collecting entry fees) — see _account_is_credit() below
# for the narrower per-record check.
_QR_BANNER_ENTITIES = {"receipts", "events"}


def _concern_wait_banner(entity_plural: str, prefill: dict) -> html.Div | None:
    """
    Shows a short heads-up on the NEW concern form (Admin's 'Flat No' picker
    and Owner's self-service form both funnel through form_concern_new) so
    the person raising it knows the next step.
    Not shown on Edit (prefill has an "id").

    It used to say "please wait for bids from vendors/security", which
    described a step that hasn't started: nobody has been invited yet, so
    there are no bids to wait for, and security never bids at all (they're
    placed straight at 'assigned'). The real next step is inviting.
    """
    if entity_plural != "concerns" or prefill.get("id"):
        return None
    return dbc.Alert(
        [
            html.I(className="fas fa-hourglass-half me-2"),
            "After submitting, use Invite on the concern profile to ask vendors to bid. Once bids arrive, use Assign to pick one. Security staff are assigned directly and don't bid.",
        ],
        color="info",
        style={"fontSize": "13px", "fontWeight": "600", "flex": "0 0 auto", "maxWidth": "260px"},
    )


def _account_is_credit(acc_id, society_id) -> bool:
    """True if accounts.drcr_account for acc_id is 'Cr' (money coming IN
    to the society), False otherwise (including when unset/unknown)."""
    if not acc_id or not society_id:
        return False
    try:
        row = db._execute(
            "SELECT drcr_account FROM accounts WHERE id = %s AND society_id = %s",
            (acc_id, society_id), fetch_one=True,
        )
        return (row or {}).get("drcr_account") == "Cr"
    except Exception as e:  # noqa: BLE001
        print(f"_account_is_credit error: {e}")
        return False


def render_payment_qr_widget(society_id, label: str = "Scan to pay the society") -> html.Div | None:
    """
    Renders the society's payment QR, right-flex-floated, for use on any form
    that collects money credited to the society (New Receipt, Pay Dues, Buy
    Pass, Event-with-income-account, etc).

    When the society has saved its UPI handle (societies.upi_vpa) the QR is
    generated from it and the handle is printed beside it, so it always matches
    what the admin saved. Otherwise the uploaded image (societies.payment_qr)
    is shown. Returns None (renders nothing) if the society has neither.
    """
    if not society_id:
        return None
    try:
        row = db._execute(
            "SELECT payment_qr, upi_vpa, upi_payee_name FROM societies WHERE id = %s",
            (society_id,), fetch_one=True,
        )
        vpa = (row or {}).get("upi_vpa")
        if vpa:
            from app.services import upi_qr
            payee = (row or {}).get("upi_payee_name") or ""
            qr_url = upi_qr.qr_png_data_uri(upi_qr.build_upi_uri(vpa, payee))
            return html.Div([
                html.Div(label, style={"fontSize": "12px", "fontWeight": "700", "color": "#15304f",
                                       "textAlign": "center", "marginBottom": "8px"}),
                html.Img(src=qr_url, alt="UPI payment QR",
                         style={"display": "block", "margin": "0 auto 6px", "width": "180px",
                                "borderRadius": "10px", "border": "1px solid #e2e8f0", "background": "#fff"}),
                html.Div(vpa, style={"fontSize": "12px", "fontWeight": "600", "textAlign": "center",
                                     "color": "#15304f", "wordBreak": "break-all"}),
                html.Div(payee, style={"fontSize": "11px", "textAlign": "center", "color": "#7d8ea3"}) if payee else None,
                html.Div("After paying, report the payment here with its UTR so the society can confirm it.",
                         style={"fontSize": "11px", "textAlign": "center", "color": "#7d8ea3", "marginTop": "6px"}),
            ], style={"flex": "0 0 auto", "maxWidth": "220px", "float": "right"})
        qr_path = (row or {}).get("payment_qr")
        if not qr_path:
            return None
        qr_url = get_image_url(qr_path, society_id, "society", society_id)
        return html.Div([
            html.Div(label, style={
                "fontSize": "12px", "fontWeight": "700", "color": "#15304f",
                "textAlign": "center", "marginBottom": "8px",
            }),
            html.Img(
                src=qr_url,
                alt="Payment QR",
                style={
                    "display": "block", "margin": "0 auto 14px", "maxWidth": "180px",
                    "minHeight": "120px", "borderRadius": "10px",
                    "border": "1px solid #e2e8f0", "background": "#f4f6f9",
                    "objectFit": "contain",
                },
            ),
        ], style={"flex": "0 0 auto", "maxWidth": "220px", "float": "right"})
    except Exception as e:  # noqa: BLE001
        print(f"render_payment_qr_widget error: {e}")
        return None


# ════════════════════════════════════════════════════════════════════════════
# COMPLIANCE SETTINGS BANNER — plain-language rule reference for each toggle
# on society_compliance_settings, so the person setting them doesn't have to
# already know CHS/RWA tax law to set them correctly. General information
# only, not legal/tax advice — every section says so, and points at primary
# sources (CBIC, Income Tax Dept, state statutes) rather than asserting a
# definitive answer, since several of these (GST-on-funds treatment, TDS
# thresholds, state bye-law rates) are genuinely contested, revised
# periodically, or state-specific.
#
# External links are stored in kpi_rule_links (DB) and fetched per-category
# at render time, scoped to the society's state + 'ALL'. Admins can add /
# retire links without a code deploy via the KPI Rule Links admin page.
# ════════════════════════════════════════════════════════════════════════════

def _compliance_rules_banner(entity_plural: str, society_state: str = "ALL") -> html.Div | None:
    if entity_plural != "compliance_settings":
        return None

    from app.services.kpi_rule_links_service import (
        get_categories,
        get_links_for_categories,
    )

    categories = get_categories()
    cat_keys = list(categories.keys())

    links_by_cat = get_links_for_categories(cat_keys, state=society_state)

    def _tooltip_icon(term: str, definition: str, cat_key: str = "general") -> html.Span:
        """Small tooltip icon with definition for a term."""
        safe_key = "".join(ch if ch.isalnum() else "-" for ch in str(cat_key).lower())
        tip_id = f"tooltip-{safe_key}-{term.lower().replace(' ', '-')}"
        return html.Span(
            [
                html.I(
                    className="fas fa-info-circle ms-1",
                    id=tip_id,
                    role="button",
                    tabIndex=0,
                    **{"aria-label": f"Help: {term}"},
                    style={"cursor": "help", "fontSize": "11px", "color": "#999", "verticalAlign": "middle"},
                ),
                dbc.Tooltip(
                    definition,
                    target=tip_id,
                    placement="top",
                ),
            ],
            style={"display": "inline-flex", "alignItems": "center"},
        )

    def _rule_block(title: str, body: list, cat_key: str) -> html.Div:
        links = links_by_cat.get(cat_key, [])
        link_elements = [
            html.A(label, href=url, target="_blank", rel="noopener noreferrer",
                   style={"fontSize": "11px", "marginRight": "12px",
                          "color": COLORS["info"], "textDecoration": "none"})
            for label, url in [(lk.label, lk.url) for lk in links]
        ]
        # Add tooltip icons for known terms in title
        display_title = title
        tooltip_span = None
        if "TDS" in title.upper() and "no-pan" not in cat_key.lower():
            tooltip_span = _tooltip_icon("TDS", "Tax Deducted at Source — income tax deducted by the payer at prescribed rates before paying the vendor.", cat_key)
        elif "RCM" in title.upper():
            tooltip_span = _tooltip_icon("RCM", "Reverse Charge Mechanism — the recipient of goods/services pays GST directly to government instead of the supplier.", cat_key)
        elif "GST" in title.upper() and "fund" not in cat_key.lower():
            tooltip_span = _tooltip_icon("GST", "Goods and Services Tax — unified indirect tax on supply of goods/services in India.", cat_key)
        elif "ITC" in title.upper():
            tooltip_span = _tooltip_icon("ITC", "Input Tax Credit — GST paid on purchases that can be offset against GST liability on sales.", cat_key)
        elif "MUTUALITY" in title.upper() or "mutuality" in cat_key.lower():
            tooltip_span = _tooltip_icon("Mutuality", "Mutuality Principle — income from members for common purposes may be exempt from income tax under certain conditions.", cat_key)

        title_content = html.Span([display_title, tooltip_span]) if tooltip_span else display_title

        return html.Div([
            html.Div(title_content, style={"fontWeight": "700", "fontSize": "12.5px",
                                            "color": COLORS["primary"], "marginBottom": "3px"}),
            html.Div(body, style={"fontSize": "12px", "color": "#3a4a5c",
                                   "lineHeight": "1.5", "marginBottom": "4px"}),
            html.Div(link_elements) if link_elements else None,
        ], style={"marginBottom": "14px", "paddingBottom": "10px",
                   "borderBottom": "1px solid rgba(0,0,0,0.06)"})

    return html.Div([
        dbc.Alert([
            html.I(className="fas fa-scale-balanced me-2"),
            html.Strong("General information, not legal or tax advice. "),
            ("These toggles change how the system calculates GST, TDS, and fund "
            "contributions — confirm each choice against your society's own "
            "registered bye-laws and your CA before relying on it for a filing."),
        ], color="warning", style={"fontSize": "12px", "padding": "8px 12px",
                                     "marginBottom": "12px"}),

        _rule_block(
            categories.get("sinking_fund", "Sinking Fund / Repair Fund Rate Basis"),
            [
                ("Statutory minimums vary by state — Maharashtra's Model Bye-Laws "
                "set 0.25% of construction cost/year for the Sinking Fund and 0.75% "
                "for the Repair & Maintenance Fund, while UP's Apartment Rules 2011 "
                "set no fixed percentage (the rate is whatever the AOA's own bye-laws "
                "or General Body decide). Cooperative societies are a State subject — "
                "check your own state's Act and your society's registered bye-laws."),
            ],
            "sinking_fund",
        ),

        _rule_block(
            categories.get("fund_gst", "Fund GST Exempt"),
            [
                ("Whether Sinking/Repair Fund collections sit outside GST at all, "
                "or are treated like any other RWA collection subject to the same "
                "₹7,500/member/month threshold below, is genuinely unsettled — "
                "CBIC's circular treats them as consideration for future services "
                "in some readings, contested in others. Default here is exempt; "
                "verify with a GST practitioner before filing on that basis."),
            ],
            "fund_gst",
        ),

        _rule_block(
            categories.get("fund_interest", "Fund Charges Interest"),
            [
                ("Whether overdue Sinking/Repair Fund contributions accrue the "
                "same late-payment interest as overdue maintenance is a bye-law "
                "question, not a fixed rule — check what your society's own "
                "registered bye-laws specify."),
            ],
            "fund_interest",
        ),

        _rule_block(
            categories.get("gst_registered", "GST Registered / GSTIN / GST Filing Cadence"),
            [
                ("GST applies only when BOTH hold: society turnover exceeds ₹20 "
                "lakh/year AND a member's own monthly maintenance exceeds ₹7,500. "
                "Both conditions must be crossed — one alone doesn't trigger it. "
                "Per CBIC's Circular 109/28/2019-GST, once a member's charge "
                "crosses ₹7,500, GST applies to the ENTIRE amount, not just the "
                "excess (a Madras HC ruling has gone the other way on this point — "
                "treat it as contested, not settled). Filing cadence (monthly vs. "
                "QRMP/quarterly) is chosen at GST registration, not decided by "
                "this system."),
            ],
            "gst_registered",
        ),

        _rule_block(
            categories.get("tds_no_pan", "TDS No-PAN Action (warn vs. block)"),
            [
                ("Under Section 206AA, TDS can still be deducted from a vendor "
                "with no PAN on file — at the higher no-PAN rate (typically 20%) "
                "rather than the normal Section 194C/194J rate. That means "
                "\"warn\" is usually the right default: blocking the payment isn't "
                "legally required, and many small vendors (individual plumbers, "
                "local contractors) genuinely have no PAN. Current thresholds — "
                "194C: ₹30,000/bill or ₹1,00,000/year; 194J: recently raised to "
                "₹50,000/year (from ₹30,000) — are revised periodically, so check "
                "the official page rather than relying on a number fixed in this "
                "banner."),
            ],
            "tds_no_pan",
        ),

        _rule_block(
            categories.get("rera", "RERA"),
            [
                ("The Real Estate (Regulation and Development) Act, 2016 operates "
                "alongside state apartment/cooperative laws. Homeowners can approach "
                "the state RERA authority for legal action on matters like builder "
                "maintenance obligations even where the state's own dispute-resolution "
                "mechanisms apply."),
            ],
            "rera",
        ),

        _rule_block(
            categories.get("apartment_act", "Apartment Act / AOAs"),
            [
                ("State-specific apartment acts (e.g., UP Apartment Act 2010) regulate "
                "construction, ownership, and maintenance of apartment buildings with "
                "four or more units, mandating formation of an Apartment Owners "
                "Association (AOA). An AOA under such an Act isn't itself the "
                "registration mechanism — the Registrar of Societies registers it as "
                "a society under the Societies Registration Act 1860."),
            ],
            "apartment_act",
        ),

        _rule_block(
            categories.get("cooperative_act", "Cooperative Societies Act"),
            [
                ("The older, parallel registration route for cooperative housing "
                "societies specifically (as opposed to apartment/condominium-style "
                "AOAs). Each state has its own Cooperative Societies Act providing "
                "for registration, operation, and management of cooperative societies."),
            ],
            "cooperative_act",
        ),

        _rule_block(
            categories.get("income_tax_mutuality", "Income Tax — Mutuality Principle"),
            [
                ("Mutual (member-sourced: maintenance, parking, transfer fees) vs. "
                "non-mutual (tower rent, hall rental, FD interest) income "
                "classification is a judicially-developed doctrine (Principle of "
                "Mutuality), not a single numbered section — get this one checked "
                "against your society's actual income mix, since it determines "
                "what's taxable at all."),
            ],
            "income_tax_mutuality",
        ),
    ], style={
        "background": "linear-gradient(180deg,rgba(255,255,255,0.97),rgba(248,251,255,0.92))",
        "border": f"1px solid {COLORS['info']}33",
        "borderRadius": "12px", "padding": "14px 16px", "marginTop": "8px",
        "maxWidth": "420px", "maxHeight": "480px", "overflowY": "auto",
    })


def _payment_qr_banner(entity_plural: str, society_id, prefill: dict) -> html.Div | None:
    """
    Shows the society's payment_qr image (societies.payment_qr) at the top
    of NEW forms for entities that credit money to the society, so a payer
    filling it in has the scan code right there. Not shown on Edit (prefill
    has an "id").

    - receipts: always shown on New (every receipt records money in).
    - events: shown on New only when account_id already resolves to
      a Cr (income) account, e.g. an "Event Ticket" account — an event
      wired to an expense account doesn't collect money, so no QR.
    """
    if prefill.get("id") or not society_id or entity_plural not in _QR_BANNER_ENTITIES:
        return None
    if entity_plural == "events":
        acc_id = prefill.get("account_id")
        if not _account_is_credit(acc_id, society_id):
            return None
    return render_payment_qr_widget(society_id)

# ════════════════════════════════════════════════════════════════════════════
# BREADCRUMB RENDERER
# ════════════════════════════════════════════════════════════════════════════

def render_breadcrumb(nav_stack: list[dict]) -> html.Nav:
    items = []
    for i, entry in enumerate(nav_stack):
        is_last = i == len(nav_stack) - 1
        label = entry.get("entity_label") or entry.get("label", "?")
        if is_last:
            items.append(html.Li([
                html.I(className="fas fa-circle me-1",
                       style={"fontSize": "6px", "color": COLORS["primary"]}),
                html.Span(label, style={"fontWeight": "700"}),
            ], className="breadcrumb-item active"))
        else:
            items.append(html.Li(
                html.A(label, href="#",
                       style={"color": COLORS["primary"],
                              "textDecoration": "none"},
                       id={"type": "breadcrumb-click", "index": i},
                       n_clicks=0),
                className="breadcrumb-item",
            ))
    return html.Nav(
        html.Ol(items, className="breadcrumb",
                style={"margin": 0, "padding": 0}),
        style={
            "background": "rgba(255,255,255,0.7)",
            "backdropFilter": "blur(8px)",
            "padding": "8px 16px", "borderRadius": "12px",
            "marginBottom": "16px",
            "border": "1px solid rgba(255,255,255,0.5)",
        },
    )

# ════════════════════════════════════════════════════════════════════════════
# UTILITY
# ════════════════════════════════════════════════════════════════════════════

def model_to_display(record) -> dict:
    if hasattr(record, "to_dict"):
        return record.to_dict(include_calculated=True)
    return record if isinstance(record, dict) else {}


def _action_visible(record: dict, action: dict) -> bool:
    """Check if an action should be visible for the given record.

    Actions can specify a 'condition' dict like:
        {"field": "status", "equals": "pending"}
    which means the action is only visible when record[field] == equals.
    """
    condition = action.get("condition")
    if not condition:
        return True
    field = condition.get("field")
    expected = condition.get("equals")
    if field is None or expected is None:
        return True
    return (record or {}).get(field) == expected


# ════════════════════════════════════════════════════════════════════════════
# LEDGER INDEX CARD — FY Closing Report as a tree with BF / Movement / Dep /
# Own Closing / Total Closing columns. Clicking a node opens that account's
# profile (which now includes its ledger table).
# ════════════════════════════════════════════════════════════════════════════

def render_ledger_index_card(rows: list[dict], fy_options: list[int], selected_fy: int | None,
                              society_id: int | None = None) -> html.Div:
    color = "#17976e"

    def _fy_label(fy):
        return f"{fy}-{str(fy + 1)[-2:]}"

    pills = html.Div([
        html.Div(
            _fy_label(fy),
            id={"type": "kpi-card-div", "card_id": f"kpi_fy_closing_report__{fy}"},
            n_clicks=0,
            style={
                "padding": "6px 14px", "borderRadius": "20px", "fontSize": "12px",
                "fontWeight": "700", "cursor": "pointer", "display": "inline-block",
                "marginRight": "8px", "marginBottom": "8px",
                "background": color if fy == selected_fy else "#fff",
                "color": "#fff" if fy == selected_fy else "#555",
                "border": f"1px solid {color}" if fy == selected_fy else "1px solid #e0e0e0",
            },
        )
        for fy in fy_options
    ], style={"marginBottom": "12px"})

    header = html.Div([
        html.Div([
            html.Div(html.I(className="fas fa-columns",
                            style={"color": "#fff", "fontSize": "16px"}),
                     style={"width": "38px", "height": "38px", "borderRadius": "10px",
                            "background": f"linear-gradient(135deg,{color},{color}aa)",
                            "display": "flex", "alignItems": "center",
                            "justifyContent": "center", "marginRight": "12px"}),
            html.Div([
                html.Strong("Ledger Index", style={"fontSize": "14px"}),
                html.Div(f"FY {_fy_label(selected_fy)}" if selected_fy else "—",
                         style={"fontSize": "11px", "color": "#999"}),
            ]),
        ], style={"display": "flex", "alignItems": "center"}),
        html.Div([
            pills,
            dbc.Button(
                [html.I(className="fas fa-file-excel me-1"), "Export Ledger"],
                id={"type": "btn-fy-export", "entity": "ledger_index"},
                size="sm", color="primary", outline=True,
                style={"fontSize": "11px", "borderRadius": "8px", "fontWeight": "600"},
            ),
            dcc.Download(id={"type": "fy-export-trigger", "entity": "ledger_index"}),
        ], style={"display": "flex", "alignItems": "center", "gap": "8px", "flexWrap": "wrap"}),
    ], style={"padding": "12px 16px",
              "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"})

    if not rows:
        body = dbc.Alert("No accounts found for this financial year.", color="secondary",
                          style={"borderRadius": "10px"})
    else:
        tree = _build_accounts_tree(rows)

        # Single shared column template — used for the header AND every tree
        # row at every depth. Depth indentation is applied *inside* the
        # Account cell only (see `indent` below), never by shrinking a row's
        # own wrapping container, so the B/F..Dr/Cr columns land on the same
        # pixel positions as the header regardless of how deep a node is
        # nested.
        LEDGER_GRID_COLS = "2fr 1fr 1fr 1fr 1fr 1fr 0.8fr"
        LEDGER_INDENT_PX = 16  # indentation added to the Account cell per depth level

        def _node_amount(v):
            if v is None:
                return "—"
            v = float(v)
            sign = "-" if v < 0 else ""
            return f"{sign}₹{abs(v):,.2f}"

        def _render_node(node: dict) -> html.Details:
            r = node["row"]
            depth = r.get("depth") or 0
            children = node["children"]
            pk_val = str(r.get("account_id") or "0")
            display_side = r.get("display_side", "")
            total_closing = r.get("total_closing")

            label_bits = [
                html.Span(r.get("tab_name") or r.get("account_name") or "", style={"fontWeight": "700"}),
                html.Span(f"  {r.get('account_name') or ''}", style={"color": "#8a97a8", "fontSize": "11px"}),
            ]
            if r.get("has_bf"):
                label_bits.append(dbc.Badge("BF", color="info", className="ms-2",
                                             style={"fontSize": "9px"}))
            if r.get("is_depreciable"):
                label_bits.append(dbc.Badge("Dep", color="secondary", className="ms-1",
                                             style={"fontSize": "9px"}))

            side_color = "#17976e" if display_side == "Cr" else ("#c0392b" if display_side == "Dr" else "#15304f")

            # Explicit, always-rendered toggle icon (a "+"/"−" chip driven by
            # CSS via the `li-caret` class) rather than a CSS ::before marker
            # squeezed into leftover padding — that approach was getting
            # crowded out whenever a node's own padding shrank the space
            # reserved for it, making the toggle unreadable.
            caret = (html.Span(className="li-caret", title="Expand / collapse") if children
                     else html.Span(className="li-caret li-caret-leaf"))

            account_cell = html.Div(
                [caret, html.Div(label_bits, style={"display": "flex", "alignItems": "center", "flexWrap": "wrap"})],
                style={"display": "flex", "alignItems": "center",
                       "paddingLeft": f"{depth * LEDGER_INDENT_PX}px", "minWidth": 0},
            )

            row_cells = [
                account_cell,
                html.Div(_node_amount(r.get("own_bf")), style={"fontSize": "11px", "color": "#555", "textAlign": "right"}),
                html.Div(_node_amount(r.get("own_movement")), style={"fontSize": "11px", "color": "#555", "textAlign": "right"}),
                html.Div(_node_amount(r.get("depreciation_charge")), style={"fontSize": "11px", "color": "#555", "textAlign": "right"}),
                html.Div(_node_amount(r.get("own_closing")), style={"fontSize": "11px", "color": "#555", "textAlign": "right"}),
                html.Div(_node_amount(total_closing), style={"fontSize": "12px", "fontWeight": "700", "color": side_color, "textAlign": "right"}),
                html.Div(display_side, style={"fontSize": "11px", "fontWeight": "700", "color": side_color, "textAlign": "right"}),
            ]

            summary = html.Summary(
                html.Div(row_cells, style={"display": "grid", "gridTemplateColumns": LEDGER_GRID_COLS,
                                            "alignItems": "center", "columnGap": "8px", "padding": "6px 8px"}),
                id={"type": "list-row", "entity": "accounts", "pk": pk_val},
                n_clicks=0,
                className="ledger-node-summary",
            )

            body = [summary]
            if children:
                # No padding/margin/border on this wrapper — anything here
                # would shrink the available width for every descendant row
                # and throw off column alignment a little more at each
                # nesting level. All visual nesting instead comes from the
                # Account cell's own indentation above.
                body.append(html.Div([_render_node(c) for c in children]))

            return html.Details(
                body,
                open=(depth < 2),
                style={"marginBottom": "1px"},
            )

        tree_nodes = [_render_node(n) for n in tree] if tree else []

        header_row = html.Div([
            html.Div("Account", style={"fontWeight": "700", "fontSize": "11px", "color": "#7d8ea3", "padding": "8px"}),
            html.Div("B/F", style={"fontWeight": "700", "fontSize": "11px", "color": "#7d8ea3", "textAlign": "right", "padding": "8px"}),
            html.Div("Movement", style={"fontWeight": "700", "fontSize": "11px", "color": "#7d8ea3", "textAlign": "right", "padding": "8px"}),
            html.Div("Dep", style={"fontWeight": "700", "fontSize": "11px", "color": "#7d8ea3", "textAlign": "right", "padding": "8px"}),
            html.Div("Own Closing", style={"fontWeight": "700", "fontSize": "11px", "color": "#7d8ea3", "textAlign": "right", "padding": "8px"}),
            html.Div("Total Closing", style={"fontWeight": "700", "fontSize": "11px", "color": "#7d8ea3", "textAlign": "right", "padding": "8px"}),
            html.Div("Dr/Cr", style={"fontWeight": "700", "fontSize": "11px", "color": "#7d8ea3", "textAlign": "right", "padding": "8px"}),
        ], style={"display": "grid", "gridTemplateColumns": LEDGER_GRID_COLS, "columnGap": "8px",
                  "borderBottom": "1px solid rgba(120,148,181,0.2)", "background": "rgba(248,251,255,0.97)"})

        body = html.Div(tree_nodes, className="ledger-index-tree", style={"padding": "8px 12px", "maxHeight": "560px", "overflowY": "auto"})

        content = html.Div([header_row, body], style={"borderTop": "1px solid rgba(120,148,181,0.2)"})

    return html.Div([
        header,
        html.Div(content if rows else body, style={"padding": "12px 16px"}),
    ], style={
        "borderRadius": "16px",
        "border": f"1px solid {color}22",
        "boxShadow": f"0 10px 30px {color}18",
        "overflow": "hidden",
    })


# ════════════════════════════════════════════════════════════════════════════
# FY CLOSING REPORT CARD — fn_fy_closing_report, full account-by-account detail
# ════════════════════════════════════════════════════════════════════════════

def render_fy_closing_card(rows: list, error: str | None,
                            fy_options: list, selected_fy,
                            mutuality_summary: dict | None = None,
                            society_id: int | None = None,
                            reserve_preview: dict | None = None,
                            reserve_history: list[dict] | None = None,
                            reserve_error: str | None = None,
                            can_post_reserve: bool = False,
                            lock_state: dict | None = None,
                            can_lock: bool = False) -> html.Div:
    """
    Read-only FY Closing Report — same account-by-account detail for every
    role that can reach it (Admin/Owner/Vendor/Security all confirmed the
    full-detail option). FY pills reuse the existing kpi-card-div click
    pipeline (id pattern "kpi_fy_closing_report__<fy>") rather than a new
    callback — see the special case in drilldown_callbacks.py.

    mutuality_summary (from loaders.get_income_tax_mutuality_summary) drives
    a small on-screen Income Tax — Mutuality KPI block plus an "Export
    Mutuality Summary" button, which streams the full Excel workbook via the
    same btn-fy-export/dcc.Download pattern as every other export on this
    card (cashbook/ledger/ledger_index) — not a standalone route.

    reserve_preview / reserve_history / can_post_reserve feed the statutory
    reserve appropriation panel (render_reserve_appropriation_panel), the one
    writing action on this card. All three are optional so the existing
    read-only callers and tests keep working unchanged; the panel is simply
    omitted when no preview is supplied.

    lock_state / can_lock feed the financial-year lock panel (render_fy_lock_panel): the read-only preview, the
    locks to date and the lock's ledger anchor, and whether the viewer holds finance.period.close (the Treasurer).
    Both optional, so existing callers are unchanged.
    """
    color = "#17976e"

    def _fy_label(fy):
        return f"{fy}-{str(fy + 1)[-2:]}"

    pills = html.Div([
        html.Div(
            _fy_label(fy),
            id={"type": "kpi-card-div", "card_id": f"kpi_fy_closing_report__{fy}"},
            n_clicks=0,
            style={
                "padding": "6px 14px", "borderRadius": "20px", "fontSize": "12px",
                "fontWeight": "700", "cursor": "pointer", "display": "inline-block",
                "marginRight": "8px", "marginBottom": "8px",
                "background": color if fy == selected_fy else "#fff",
                "color": "#fff" if fy == selected_fy else "#555",
                "border": f"1px solid {color}" if fy == selected_fy else "1px solid #e0e0e0",
            },
        )
        for fy in fy_options
    ], style={"marginBottom": "12px"})

    header = html.Div([
        html.Div([
            html.Div(html.I(className="fas fa-file-invoice-dollar",
                            style={"color": "#fff", "fontSize": "16px"}),
                     style={"width": "38px", "height": "38px", "borderRadius": "10px",
                            "background": f"linear-gradient(135deg,{color},{color}aa)",
                            "display": "flex", "alignItems": "center",
                            "justifyContent": "center", "marginRight": "12px"}),
            html.Div([
                html.Strong("FY Closing Report", style={"fontSize": "14px"}),
                html.Div(f"FY {_fy_label(selected_fy)}" if selected_fy else "—",
                         style={"fontSize": "11px", "color": "#999"}),
            ]),
        ], style={"display": "flex", "alignItems": "center", "marginBottom": "12px"}),
        html.Div([
            pills,
            html.Div([
                dbc.Button(
                    [html.I(className="fas fa-file-excel me-2"), "Export Mutuality Summary"],
                    id={"type": "btn-fy-export", "entity": "mutuality_summary"},
                    size="sm", color="success", outline=True,
                    style={"borderRadius": "10px", "fontWeight": "600", "fontSize": "11px",
                           "marginBottom": "12px", "marginRight": "8px"},
                ),
                dcc.Download(id={"type": "fy-export-trigger", "entity": "mutuality_summary"}),
                # Fixed (2026-09): fn_fixed_asset_register_fy / asset_export.py have
                # been ready since the "fixed asset register compliance" patch — this
                # was the last missing piece, per that patch's own follow-up note.
                # Same btn-fy-export/dcc.Download pattern as every other export here.
                dbc.Button(
                    [html.I(className="fas fa-file-excel me-2"), "Export Fixed Asset Register"],
                    id={"type": "btn-fy-export", "entity": "fixed_asset_register"},
                    size="sm", color="success", outline=True,
                    style={"borderRadius": "10px", "fontWeight": "600", "fontSize": "11px",
                           "marginBottom": "12px", "marginRight": "8px"},
                ),
                dcc.Download(id={"type": "fy-export-trigger", "entity": "fixed_asset_register"}),
                # Fixed (2026-09): gst_export.py / tds_export.py have been
                # backend-ready since before the fixed-asset-register patch —
                # same pre-existing "dispatcher exists, no button" gap as
                # fixed_asset_register had. Same MATCH-pattern wiring, no
                # backend changes needed for either.
                dbc.Button(
                    [html.I(className="fas fa-file-excel me-2"), "Export GST Summary"],
                    id={"type": "btn-fy-export", "entity": "gst_summary"},
                    size="sm", color="success", outline=True,
                    style={"borderRadius": "10px", "fontWeight": "600", "fontSize": "11px",
                           "marginBottom": "12px", "marginRight": "8px"},
                ),
                dcc.Download(id={"type": "fy-export-trigger", "entity": "gst_summary"}),
                dbc.Button(
                    [html.I(className="fas fa-file-excel me-2"), "Export RCM Liability"],
                    id={"type": "btn-fy-export", "entity": "rcm_liability"},
                    size="sm", color="success", outline=True,
                    style={"borderRadius": "10px", "fontWeight": "600", "fontSize": "11px",
                           "marginBottom": "12px", "marginRight": "8px"},
                ),
                dcc.Download(id={"type": "fy-export-trigger", "entity": "rcm_liability"}),
                dbc.Button(
                    [html.I(className="fas fa-file-excel me-2"), "Export TDS Summary"],
                    id={"type": "btn-fy-export", "entity": "tds_summary"},
                    size="sm", color="success", outline=True,
                    style={"borderRadius": "10px", "fontWeight": "600", "fontSize": "11px",
                           "marginBottom": "12px"},
                ),
                dcc.Download(id={"type": "fy-export-trigger", "entity": "tds_summary"}),
            ]) if selected_fy else None,
        ], style={"display": "flex", "justifyContent": "space-between", "alignItems": "flex-start", "flexWrap": "wrap"}),
        html.Div(
            [
                html.Div(
                    [
                        html.Strong("RCM Liability Register", style={"fontSize": "13px"}),
                        html.Div(
                            f"Current month RCM liability: ₹{_rcm_monthly_total(selected_fy, society_id):,.2f}",
                            style={"fontSize": "11px", "color": "#555"},
                        ),
                    ],
                    style={"marginBottom": "6px"},
                ),
                dbc.Button(
                    [html.I(className="fas fa-check me-1"), "Mark GSTR Filed"],
                    id={"type": "btn-rcm-gstr-file", "entity": "rcm_liability"},
                    size="sm", color="primary", outline=True,
                    style={"fontSize": "11px"},
                ),
            ],
            style={"display": "flex", "justifyContent": "space-between", "alignItems": "center",
                   "border": "1px solid #dee2e6", "borderRadius": "8px",
                   "padding": "10px 14px", "marginTop": "10px"},
        ) if selected_fy else None,
    ], style={"padding": "12px 16px",
              "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"})

    mutuality_kpi = None
    if mutuality_summary:
        def _kpi_tile(label, value, tile_color):
            return html.Div([
                html.Div(label, style={"fontSize": "10px", "color": "#888",
                                        "fontWeight": "600", "textTransform": "uppercase"}),
                html.Div(f"₹{value:,.2f}", style={"fontSize": "15px", "fontWeight": "700",
                                                    "color": tile_color}),
            ], style={"flex": "1", "minWidth": "140px", "padding": "10px 12px",
                      "background": "#fff", "borderRadius": "10px",
                      "border": "1px solid #eee"})

        mutuality_kpi = html.Div([
            html.Div("Income Tax — Mutuality Summary", style={
                "fontSize": "12px", "fontWeight": "700", "color": "#444",
                "marginBottom": "8px",
            }),
            html.Div([
                _kpi_tile("Mutual Income (exempt)",
                          mutuality_summary.get("mutual_income", 0), "#17976e"),
                _kpi_tile("Non-Mutual Income (taxable)",
                          mutuality_summary.get("non_mutual_income", 0), "#c0392b"),
                _kpi_tile("Non-Mutual Expense",
                          mutuality_summary.get("non_mutual_expense", 0), "#555"),
                _kpi_tile("Est. Taxable Income",
                          mutuality_summary.get("taxable_estimate", 0), "#b8860b"),
            ], style={"display": "flex", "gap": "10px", "flexWrap": "wrap"}),
            html.Div(
                "Estimate only — verify against your CA before filing.",
                style={"fontSize": "10px", "color": "#999", "marginTop": "6px",
                       "fontStyle": "italic"},
            ),
        ], style={"padding": "12px 16px", "background": "#f8f9fb",
                  "borderTop": "1px solid #eee", "borderBottom": "1px solid #eee"})

    # Statutory reserve appropriation. Built before the early returns so the
    # panel is visible even when the account table itself failed to load —
    # "why can't I close the year" is answered by this panel, not the table.
    reserve_panel = (
        render_reserve_appropriation_panel(
            reserve_preview,
            history=reserve_history,
            error=reserve_error,
            fy=selected_fy,
            can_post=can_post_reserve,
        )
        if (reserve_preview is not None or reserve_error)
        else None
    )

    lock_panel = render_fy_lock_panel(lock_state, selected_fy, can_lock) if lock_state else None

    if error:
        return html.Div([
            header,
            mutuality_kpi,
            html.Div(
                dbc.Alert([html.I(className="fas fa-exclamation-triangle me-2"), error],
                          color="warning", style={"borderRadius": "10px"}),
                style={"padding": "16px"},
            ),
            html.Div(reserve_panel, style={"padding": "0 0 4px"}) if reserve_panel else None,
            html.Div(lock_panel, style={"padding": "0 0 4px"}) if lock_panel else None,
        ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
                  "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})

    if not rows:
        body = dbc.Alert("No accounts found for this financial year.", color="secondary",
                          style={"borderRadius": "10px"})
    else:
        head = html.Thead(html.Tr([
            html.Th("Account"), html.Th("B/F", className="text-end"),
            html.Th("Movement", className="text-end"), html.Th("Dep.", className="text-end"),
            html.Th("Own Closing", className="text-end"),
            html.Th("Total Closing", className="text-end"), html.Th("Dr/Cr"),
        ], style={"fontSize": "11px"}))

        def _row(r):
            is_root = not r.get("parent_account_id")
            return html.Tr([
                html.Td(r.get("account_name", ""),
                        style={"fontWeight": "700" if is_root else "400",
                               "paddingLeft": "8px" if is_root else "24px"}),
                html.Td(f"{float(r.get('own_bf') or 0):,.2f}", className="text-end"),
                html.Td(f"{float(r.get('own_movement') or 0):,.2f}", className="text-end"),
                html.Td(f"{float(r.get('depreciation_charge') or 0):,.2f}", className="text-end"),
                html.Td(f"{float(r.get('own_closing') or 0):,.2f}", className="text-end"),
                html.Td(f"{float(r.get('display_amount') or 0):,.2f}",
                        className="text-end", style={"fontWeight": "700"}),
                html.Td(
                    r.get("display_side", ""),
                    style={"color": "#17976e" if r.get("display_side") == "Cr" else "#c0392b",
                           "fontWeight": "700"},
                ),
            ], style={"fontSize": "12px",
                      "background": "#fafcff" if is_root else "transparent"})

        body = dbc.Table(
            [head, html.Tbody([_row(r) for r in rows])],
            bordered=False, hover=True, responsive=True, size="sm",
            style={"marginTop": "4px"},
        )

    return html.Div([
        header,
        mutuality_kpi,
        html.Div(body, style={"padding": "16px"}),
        # Statutory reserve appropriation sits below the account table, since
        # the reserve is a destination for the year's result — the reader has
        # just seen the closing figures that produce the surplus.
        html.Div(reserve_panel, style={"padding": "0 0 4px"}) if reserve_panel else None,
        # Locking comes last: it is the final, irreversible step, after the figures and the reserve above.
        html.Div(lock_panel, style={"padding": "0 0 4px"}) if lock_panel else None,
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
              "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})


# ════════════════════════════════════════════════════════════════════════════
# RESERVE APPROPRIATION PANEL (share of net surplus to the Reserve Fund; the
# percentage is society policy - regime parameter reserve_appropriation_pct -
# not a rate fixed by the UP Act or the Model Bye-Laws)
# ════════════════════════════════════════════════════════════════════════════
# Sits on the FY Closing card, which is where the year's result already lives.
# The panel is read-only by itself; the single write it can trigger is
# delegated to fn_fy_close_reserve_appropriation via the admin-only callback
# in drilldown_callbacks.py.

_FIN_GREEN = "#1e7e34"
_FIN_AMBER = "#b8860b"


def render_reserve_appropriation_panel(
    preview: dict | None,
    history: list[dict] | None = None,
    error: str | None = None,
    fy: int | None = None,
    can_post: bool = False,
) -> html.Div:
    """
    Render the statutory reserve appropriation panel.

    preview is the row from fn_fy_close_preview: net surplus, the amount a
    `reserve_pct` share would move, the receiving account, and `blockers`
    explaining why the close is not permitted. Rendered as a disabled,
    fully-explained button rather than a hidden one, so an admin can see that
    the year is closable and exactly what would happen.

    can_post is the role gate. The SQL function is the real authority — it
    re-checks the books and the idempotency itself — but hiding the button
    for non-admins keeps the card honest about who may write to the ledger.
    """
    color = _FIN_NAVY
    history = history or []

    if error:
        return html.Div([
            html.Div([
                html.I(className="fas fa-coins me-2",
                       style={"color": color, "fontSize": "14px"}),
                html.Strong("Statutory Reserve Appropriation"),
            ], style={"fontSize": "13px", "fontWeight": "700", "color": color,
                      "marginBottom": "8px"}),
            dbc.Alert([html.I(className="fas fa-exclamation-triangle me-2"), error],
                      color="warning", style={"borderRadius": "8px",
                                              "fontSize": "11px"}),
        ], style={"margin": "0 16px 16px", "padding": "14px 16px",
                  "background": "#f8f9fb", "borderRadius": "10px",
                  "border": f"1px solid {color}1a"})

    if not preview:
        return html.Div([
            dbc.Alert("Reserve appropriation preview unavailable for this FY.",
                      color="secondary", style={"borderRadius": "8px", "fontSize": "11px"}),
        ], style={"margin": "0 16px 16px", "padding": "14px 16px",
                  "background": "#f8f9fb", "borderRadius": "10px",
                  "border": f"1px solid {color}1a"})

    surplus = float(preview.get("surplus") or 0)
    proposed = float(preview.get("proposed_transfer") or 0)
    pct = float(preview.get("reserve_pct") or 0)
    blockers = preview.get("blockers")
    notes = preview.get("notes")
    already = bool(preview.get("already_closed"))
    can_close = bool(preview.get("can_close"))
    balanced = bool(preview.get("books_balanced"))
    reserve_name = preview.get("reserve_acc_name") or "— not resolved —"

    def _tile(label, value, vcolor):
        return html.Div([
            html.Div(label, style={"fontSize": "9.5px", "fontWeight": "700",
                                   "color": _FIN_NIL, "textTransform": "uppercase",
                                   "letterSpacing": "0.4px", "marginBottom": "3px"}),
            html.Div(value, style={"fontSize": "15px", "fontWeight": "700",
                                   "color": vcolor, "fontVariantNumeric": "tabular-nums"}),
        ], style={"flex": "1", "minWidth": "130px", "padding": "10px 12px",
                  "background": "#ffffff", "borderRadius": "8px",
                  "border": f"1px solid {color}14"})

    tiles = html.Div([
        _tile("Net surplus (Cr)", f"₹{surplus:,.2f}",
              _FIN_GREEN if surplus > 0 else (_FIN_DR if surplus < 0 else _FIN_NIL)),
        _tile(f"Reserve share ({pct:g}%)", f"₹{proposed:,.2f}",
              _FIN_GREEN if proposed > 0 else _FIN_NIL),
        _tile("Credit to", reserve_name, color),
        _tile("Books balanced", "Yes" if balanced else "No",
              _FIN_GREEN if balanced else _FIN_DR),
    ], style={"display": "flex", "gap": "10px", "flexWrap": "wrap",
              "marginBottom": "12px"})

    # Status banner — the one thing an admin most needs to read at a glance.
    if already:
        banner = dbc.Alert(
            [html.I(className="fas fa-lock me-2"),
             f"FY {_fin_fy_label(fy)} is already closed"
             + (f" ({preview.get('closure_status')})" if preview.get("closure_status") else "")
             + ". The reserve has been appropriated; this year cannot be closed again."],
            color="success", style={"borderRadius": "8px", "fontSize": "11px",
                                    "marginBottom": "10px"})
    elif not balanced:
        banner = dbc.Alert(
            [html.I(className="fas fa-exclamation-triangle me-2"),
             (f"Books are out of balance by ₹{float(preview.get('imbalance_amount') or 0):,.2f}. "
             "The close is blocked — fix the ledger first.")],
            color="danger", style={"borderRadius": "8px", "fontSize": "11px",
                                   "marginBottom": "10px"})
    elif not can_close:
        banner = dbc.Alert(
            [html.I(className="fas fa-info-circle me-2"), blockers or
             "This year cannot be appropriated to the reserve."],
            color="secondary", style={"borderRadius": "8px", "fontSize": "11px",
                                      "marginBottom": "10px"})
    elif not can_post:
        if proposed > 0:
            banner = dbc.Alert(
                [html.I(className="fas fa-user-lock me-2"),
                 (f"₹{proposed:,.2f} would be transferred from Income & Expenditure A/c "
                 f"to {reserve_name}. Only an admin can post this.")],
                color="info", style={"borderRadius": "8px", "fontSize": "11px",
                                     "marginBottom": "10px"})
        else:
            banner = dbc.Alert(
                [html.I(className="fas fa-user-lock me-2"),
                 ("This year would be closed with no reserve appropriation. "
                 "Only an admin can post this.")],
                color="info", style={"borderRadius": "8px", "fontSize": "11px",
                                     "marginBottom": "10px"})
    else:
        banner = dbc.Alert(
            [html.I(className="fas fa-arrow-right me-2"),
             (f"₹{proposed:,.2f} (={pct:g}% of the ₹{surplus:,.2f} net surplus) will be "
             f"transferred from Income & Expenditure A/c to {reserve_name}. "
             f"The remaining ₹{surplus - proposed:,.2f} stays in the P&L and continues "
             f"to be reported as Reserves & Surplus on the Balance Sheet.")],
            color="warning", style={"borderRadius": "8px", "fontSize": "11px",
                                    "marginBottom": "10px"})

    # A note is not a blocker: the close is allowed, it just does something
    # other than the usual appropriation (a deficit year posts no journal).
    if notes and can_close and not already:
        banner = html.Div([banner, dbc.Alert(
            [html.I(className="fas fa-info-circle me-2"), notes],
            color="secondary", style={"borderRadius": "8px", "fontSize": "11px",
                                      "marginTop": "8px"})])

    # Admin-only write. Disabled unless the SQL preview agrees the close is
    # permitted, the year is open, and the viewer is an admin.
    pct_input = dbc.Input(
        id="fy-close-reserve-pct", type="number", min=0, max=100, step=0.5,
        value=pct, disabled=True,
        style={"width": "82px", "fontSize": "12px", "borderRadius": "6px"},
    )
    submit = dbc.Button(
        [html.I(className="fas fa-lock me-2"),
         (f"Close FY {_fin_fy_label(fy)} & Transfer to Reserve" if proposed > 0
          else f"Close FY {_fin_fy_label(fy)} (no appropriation)")],
        id="fy-close-reserve-submit",
        n_clicks=0,
        color="success", outline=True,
        disabled=not (can_close and not already and can_post),
        style={"borderRadius": "8px", "fontWeight": "600", "fontSize": "11px"},
    )
    pct_note = html.Div(
        html.I(className="fas fa-circle-info me-1",
               style={"fontSize": "9px", "color": _FIN_NIL}),
        "Share is fixed by the Model Bye-Laws for this regime and applied by the "
        "database; it is shown for reference only.",
        style={"fontSize": "9.5px", "color": _FIN_NIL, "fontStyle": "italic",
               "marginTop": "6px"})

    toast = html.Div(id="fy-close-reserve-toast", style={"marginTop": "10px"})

    # Prior closes — proof the reserve is actually being built up, which is
    # the whole point of the feature and was previously invisible.
    if history:
        hrows = []
        for h in history:
            xfer = float(h.get("reserve_transferred") or 0)
            hrows.append(html.Tr([
                html.Td(f"FY {_fin_fy_label(h.get('financial_year'))}",
                        style={"fontSize": "11px", "fontWeight": "600"}),
                html.Td(f"₹{float(h.get('surplus') or 0):,.2f}", className="text-end",
                        style={"fontSize": "11px"}),
                html.Td(f"{float(h.get('reserve_pct') or 0):g}%", className="text-end",
                        style={"fontSize": "11px"}),
                html.Td(f"₹{xfer:,.2f}", className="text-end",
                        style={"fontSize": "11px", "fontWeight": "700",
                               "color": _FIN_GREEN if xfer > 0 else _FIN_NIL}),
                html.Td(h.get("reserve_acc_name") or "—",
                        style={"fontSize": "10.5px", "color": "#555"}),
                html.Td(str(h.get("status") or "—").title(),
                        style={"fontSize": "10.5px", "textAlign": "center",
                               "fontWeight": "600",
                               "color": {"closed": _FIN_GREEN,
                                         "no_surplus": _FIN_NIL,
                                         "reversed": _FIN_DR}.get(
                                   h.get("status"), _FIN_NIL)}),
                html.Td(_fin_date(h.get("closed_at")) if h.get("closed_at") else "—",
                        style={"fontSize": "10.5px", "textAlign": "center",
                               "color": "#666"}),
            ]))
        history_table = html.Div([
            html.Div("Closure history", style={"fontSize": "11px", "fontWeight": "700",
                                               "color": "#444", "marginBottom": "6px",
                                               "marginTop": "14px"}),
            dbc.Table([
                html.Thead(html.Tr([
                    html.Th("FY", style={"fontSize": "10px", "background": color,
                                          "color": "#fff"}),
                    html.Th("Surplus", className="text-end",
                            style={"fontSize": "10px", "background": color, "color": "#fff"}),
                    html.Th("Share", className="text-end",
                            style={"fontSize": "10px", "background": color, "color": "#fff"}),
                    html.Th("Appropriated", className="text-end",
                            style={"fontSize": "10px", "background": color, "color": "#fff"}),
                    html.Th("Credited To",
                            style={"fontSize": "10px", "background": color, "color": "#fff"}),
                    html.Th("Status", className="text-center",
                            style={"fontSize": "10px", "background": color, "color": "#fff"}),
                    html.Th("Closed", className="text-center",
                            style={"fontSize": "10px", "background": color, "color": "#fff"}),
                ])),
                html.Tbody(hrows),
            ], bordered=False, hover=True, responsive=True, size="sm",
                style={"marginTop": "0", "fontSize": "11px"}),
        ])
    else:
        history_table = html.Div(
            "No financial year has been closed yet, so the statutory reserve has "
            "never been appropriated from surplus.",
            style={"fontSize": "10.5px", "color": _FIN_NIL, "fontStyle": "italic",
                   "marginTop": "14px"})

    return html.Div([
        html.Div([
            html.I(className="fas fa-coins me-2", style={"color": color, "fontSize": "14px"}),
            html.Strong("Statutory Reserve Appropriation"),
        ], style={"fontSize": "13px", "fontWeight": "700", "color": color,
                  "marginBottom": "10px"}),
        tiles,
        banner,
        html.Div([
            html.Div([html.Label("Appropriation share", style={"fontSize": "10.5px",
                                                               "color": "#555",
                                                               "marginBottom": "3px"}),
                      pct_input], style={"marginRight": "10px"}),
            submit,
        ], style={"display": "flex", "alignItems": "flex-end", "flexWrap": "wrap"}),
        pct_note,
        toast,
        history_table,
    ], style={"margin": "0 16px 16px", "padding": "14px 16px",
              "background": "#f8f9fb", "borderRadius": "10px",
              "border": f"1px solid {color}1a"})


def render_fy_lock_panel(state: dict | None, fy, can_lock: bool = False) -> html.Div:
    """
    The financial-year lock panel. Locking is irreversible: once a year is locked, no entry can be posted into it or
    any earlier year (fy_locks is append-only; corrections are reversals dated in an open period).

    `state` is fy_lock_service.get_lock_state(): the read-only fn_fy_lock_preview row, the locks to date, this
    year's lock (if any) and the signed ledger anchor taken for it. `can_lock` is the role gate (the Treasurer holds
    finance.period.close); the callback re-checks it, and the database re-checks the hard conditions, so this only
    keeps the card honest about who may press the button.
    """
    color = "#7a4b00"
    pv = (state or {}).get("preview") or {}
    this_lock = (state or {}).get("this_lock")
    anchor = (state or {}).get("anchor")
    label = _fin_fy_label(fy)

    def _title(icon="fa-lock"):
        return html.Div([html.I(className=f"fas {icon} me-2", style={"color": color, "fontSize": "14px"}),
                         html.Strong(f"Lock FY {label}")],
                        style={"fontSize": "13px", "fontWeight": "700", "color": color, "marginBottom": "10px"})

    wrap = {"margin": "0 16px 16px", "padding": "14px 16px", "background": "#fffaf2",
            "borderRadius": "10px", "border": f"1px solid {color}33"}

    if not pv:
        return html.Div([_title(), dbc.Alert("The lock status of this year could not be read.", color="secondary",
                                             style={"borderRadius": "8px", "fontSize": "11px"})], style=wrap)

    def _check(ok, text, warn=False):
        icon, c = (("fa-check-circle", _FIN_GREEN) if ok
                   else ("fa-exclamation-triangle", _FIN_AMBER) if warn else ("fa-times-circle", _FIN_DR))
        return html.Div([html.I(className=f"fas {icon} me-2", style={"color": c, "fontSize": "11px"}),
                         html.Span(text)], style={"fontSize": "11px", "color": "#444", "marginBottom": "3px"})

    ends = _fin_date(pv.get("ends_on")) if pv.get("ends_on") else "?"
    checks = html.Div([
        _check(bool(pv.get("year_ended")), f"The year has ended ({ends})"),
        _check(bool(pv.get("year_closed")), "The year is closed (reserve appropriation done)"),
        _check(not pv.get("unbalanced_journals"),
               "Every journal dated up to this year balances" if not pv.get("unbalanced_journals")
               else f"{pv.get('unbalanced_journals')} journal(s) are out of balance"),
        _check(not pv.get("chain_problems"),
               "The ledger hash chain verifies" if not pv.get("chain_problems")
               else f"The ledger hash chain has {pv.get('chain_problems')} problem(s)"),
        _check(not pv.get("pending_documents"),
               "No receipt or expense is waiting to be confirmed" if not pv.get("pending_documents")
               else (f"{pv.get('pending_documents')} receipt/expense(s) dated up to this year are still pending; "
                     "they cannot be confirmed once the year is locked, so confirm or cancel them first"),
               warn=True),
    ], style={"marginBottom": "10px"})

    history = (state or {}).get("locks") or []
    hist = html.Div()
    if history:
        hist = html.Div([
            html.Div("Locks to date", style={"fontSize": "11px", "fontWeight": "700", "color": "#444",
                                             "margin": "12px 0 4px"}),
            html.Ul([html.Li(f"Through FY {_fin_fy_label(h.get('locked_through'))}, locked "
                             f"{_fin_date(h.get('locked_at')) if h.get('locked_at') else '?'}"
                             f"{' by ' + h['locked_by_name'] if h.get('locked_by_name') else ''}",
                             style={"fontSize": "10.5px", "color": "#555"}) for h in history],
                    style={"paddingLeft": "18px", "marginBottom": "0"}),
        ])

    toast = html.Div(id="fy-lock-toast", style={"marginTop": "10px"})

    if this_lock or pv.get("already_locked"):
        when = ""
        if this_lock and this_lock.get("locked_at"):
            who = f", by {this_lock['locked_by_name']}" if this_lock.get("locked_by_name") else ""
            when = f" ({_fin_date(this_lock['locked_at'])}{who})"
        parts = [_title(), dbc.Alert(
            [html.I(className="fas fa-lock me-2"),
             (f"FY {label} is locked{when}. No entry can be posted into it; a correction is a reversal "
             "dated in an open period.")], color="success", style={"borderRadius": "8px", "fontSize": "11px"})]
        if this_lock and this_lock.get("notes"):
            parts.append(html.Div(f"Reason recorded: {this_lock['notes']}",
                                  style={"fontSize": "10.5px", "color": "#555", "marginBottom": "6px"}))
        if anchor:
            from app.security import ledger_anchor
            parts.append(html.Details([
                html.Summary("Ledger anchor taken for this lock (print, sign and file with the CA)",
                             style={"fontSize": "11px", "fontWeight": "600", "cursor": "pointer"}),
                html.Pre(ledger_anchor.certificate_text(anchor),
                         style={"fontSize": "10px", "whiteSpace": "pre-wrap", "background": "#fff", "padding": "8px",
                                "border": "1px solid #ddd", "borderRadius": "6px"}),
            ], style={"marginTop": "6px"}))
        elif this_lock:
            parts.append(html.Div("No ledger anchor was recorded for this lock.",
                                  style={"fontSize": "10.5px", "color": _FIN_NIL, "fontStyle": "italic"}))
        parts += [hist, toast]
        return html.Div(parts, style=wrap)

    parts = [_title(), checks]
    n_earlier = int(pv.get("earlier_unlocked_years") or 0)
    if n_earlier:
        parts.append(dbc.Alert(f"Locking this year also locks the {n_earlier} earlier year(s) that are not yet locked.",
                               color="warning", style={"borderRadius": "8px", "fontSize": "11px"}))
    if not pv.get("can_lock"):
        parts.append(dbc.Alert([html.I(className="fas fa-ban me-2"), f"Cannot be locked yet: {pv.get('blockers')}."],
                               color="secondary", style={"borderRadius": "8px", "fontSize": "11px"}))
    if not can_lock:
        parts.append(html.Div("Only the Treasurer can lock a financial year.",
                              style={"fontSize": "10.5px", "color": _FIN_NIL, "fontStyle": "italic"}))
    open_ = bool(pv.get("can_lock")) and bool(can_lock)
    parts += [
        dbc.Textarea(id="fy-lock-reason", rows=2, size="sm", disabled=not open_,
                     placeholder="Why the year is being locked now (kept in the audit trail)",
                     style={"fontSize": "11px", "marginBottom": "6px"}),
        dbc.Input(id="fy-lock-resolution", type="number", min=1, step=1, size="sm", disabled=not open_,
                  placeholder="Resolution no. (optional; must be a passed resolution)",
                  style={"fontSize": "11px", "maxWidth": "320px", "marginBottom": "8px"}),
        dbc.Checkbox(id="fy-lock-understood", value=False, disabled=not open_,
                     label="I understand that a locked year can never be reopened.",
                     style={"fontSize": "11px", "marginBottom": "8px"}),
        dbc.Button([html.I(className="fas fa-lock me-2"), f"Lock FY {label}"], id="fy-lock-submit", n_clicks=0,
                   color="danger", outline=True, disabled=not open_,
                   style={"borderRadius": "8px", "fontWeight": "600", "fontSize": "11px"}),
        html.Div("A signed ledger anchor is taken first, so the society holds evidence of what the ledger contained "
                 "when the year was frozen.",
                 style={"fontSize": "9.5px", "color": _FIN_NIL, "fontStyle": "italic", "marginTop": "6px"}),
        toast, hist,
    ]
    return html.Div(parts, style=wrap)


def _fin_fy_label(fy):
    """'2026-27' from the FY start year, matching the card's existing pills."""
    if fy in (None, ""):
        return "—"
    try:
        f = int(fy)
    except (TypeError, ValueError):
        return "—"
    return f"{f}-{str(f + 1)[-2:]}"


# ════════════════════════════════════════════════════════════════════════════
# FINANCIAL STATEMENTS CARD — Three-statement report (P2 Item 1)
# ════════════════════════════════════════════════════════════════════════════

# ════════════════════════════════════════════════════════════════════════════
# 6 Statements CARD — Depreciation, Income & Expenditure, Capital Account, Balance Sheet
# ════════════════════════════════════════════════════════════════════════════

def render_financial_statements_card(
    *args,
    error: str | None = None,
    fy_options: list | None = None, selected_fy = None,
    society_name: str = "Society",
    society_id: int | None = None,
    society_row: dict | None = None,
    **kwargs
) -> html.Div:
    """
    Read-only 6 Statements Financial Report card with export buttons.
    Displays:
    1. ALL Holdings — the complete tangible fixed-asset register (every
       asset ever purchased, active or already disposed, sorted by sell/
       disposal date): Name, SN#, Purchase Date, Disposed Date,
       Purchase Price, Sell Price, STCG, LTCG
    2. ALL Deposits (intangible) — investment register: Name, ISIN#,
       Purchase Date, Sell Date, Purchase Price, Sell Price, STCG, LTCG
    3. Depreciation Account (Fixed Assets WDV Schedule)
    4. Income & Expenditure Account (Accrual Basis)
    5. ALL Equity — Corpus Fund, Capital Account, Sinking Fund, Repair &
       Maintenance: Opening B/F, Additions, Deductions, Closing C/F
    6. Balance Sheet (Position Statement - 2 column format with nodes grouped by parent_account hierarchy)

    The standalone Capital Account & Equity Schedule (which only covered
    the Capital Account subtree) is superseded by ALL Equity above and is
    not shown here, but remains available via loaders.get_capital_account_fy
    / financial_statements_export.export_capital_account for other callers.
    Income & Expenditure was dropped from an earlier revision of this card
    and has now been reinstated per request.

    Coloring is uniform with NOC / Receipt / Agreement cards: #15304f
    (the letterhead header navy). Previously #2c3e50 which clashed with the
    rest of the portal palette.
    """
    from app.dash_apps.callbacks.document_actions import document_action_buttons, document_store
    from app.services import document_spec as ds
    color = "#15304f"

    # Extract datasets flexibly for 3-arg or 4-arg calls
    holdings_rows = kwargs.get("holdings_rows") or []
    ie_rows = kwargs.get("ie_rows")
    deposits_rows = kwargs.get("deposits_rows") or []
    funds_rows = kwargs.get("funds_rows") or []
    dep_rows = kwargs.get("dep_rows")
    bs_rows = kwargs.get("bs_rows")
    rp_rows = kwargs.get("rp_rows")

    # Legacy positional-arg call shapes: the old signature was
    # (dep_rows, ie_rows, cap_rows, bs_rows) — cap_rows (the old standalone
    # Capital Account schedule, now superseded by ALL Equity) is accepted
    # here for backward compatibility with any old caller but discarded,
    # while ie_rows is kept since Income & Expenditure is back in the card.
    # (dep_rows, ie_rows, cap_rows, bs_rows) — cap_rows (the old standalone
    # Capital Account schedule, now superseded by ALL Equity) is accepted
    # here for backward compatibility with any old caller but discarded,
    # while ie_rows is kept since Income & Expenditure is back in the card.
    if dep_rows is None and len(args) >= 4:
        dep_rows, ie_rows, _legacy_cap_rows, bs_rows = args[0], args[1], args[2], args[3]
    elif dep_rows is None and len(args) == 3:
        rp_rows, ie_rows, bs_rows = args[0], args[1], args[2]

    if dep_rows is None:
        dep_rows = rp_rows or []

    # Normalise every dataset to a list at this boundary so the six section
    # builders only ever receive a list. A missing dataset (None) is
    # "not supplied", which is not the same thing as a query that failed: a
    # caller that hit a load error should pass `error=...` (surfaced earlier in
    # this function) rather than silently collapsing the failure into an empty
    # list that reads as "this financial year has no rows".
    holdings_rows = list(holdings_rows or [])
    deposits_rows = list(deposits_rows or [])
    dep_rows = list(dep_rows or [])
    ie_rows = list(ie_rows or [])
    funds_rows = list(funds_rows or [])
    bs_rows = list(bs_rows or [])

    fy_options = fy_options or []

    def _fy_label(fy):
        return f"{fy}-{str(fy + 1)[-2:]}"

    pills = html.Div([
        html.Div(
            _fy_label(fy),
            id={"type": "kpi-card-div", "card_id": f"kpi_financial_statements__{fy}"},
            n_clicks=0,
            style={
                "padding": "6px 14px", "borderRadius": "20px", "fontSize": "12px",
                "fontWeight": "700", "cursor": "pointer", "display": "inline-block",
                "marginRight": "8px", "marginBottom": "8px",
                "background": color if fy == selected_fy else "#fff",
                "color": "#fff" if fy == selected_fy else "#555",
                "border": f"1px solid {color}" if fy == selected_fy else "1px solid #e0e0e0",
            },
        )
        for fy in fy_options
    ], style={"marginBottom": "12px"})

    header = html.Div([
        html.Div([
            html.Div(html.I(className="fas fa-file-invoice-dollar",
                            style={"color": "#fff", "fontSize": "16px"}),
                     style={"width": "38px", "height": "38px", "borderRadius": "10px",
                            "background": f"linear-gradient(135deg,{color},{color}aa)",
                            "display": "flex", "alignItems": "center",
                            "justifyContent": "center", "marginRight": "12px"}),
            html.Div([
html.Strong("6 Statements", style={"fontSize": "14px"}),
                html.Div(f"FY {_fy_label(selected_fy)}" if selected_fy else "—",
                         style={"fontSize": "11px", "color": "#999"}),
                html.Div(society_name, style={"fontSize": "10px", "color": "#888"}),
            ]),
        ], style={"display": "flex", "alignItems": "center", "marginBottom": "12px"}),
        html.Div([
            pills,
            html.Div([
                dbc.Button(
                    [html.I(className="fas fa-file-excel me-2"), "Export All 6 Statements"],
                    id={"type": "btn-fy-export", "entity": "financial_statements"},
                    size="sm", color="success", outline=True,
                    style={"borderRadius": "10px", "fontWeight": "600", "fontSize": "11px",
                           "marginBottom": "12px", "marginRight": "8px"},
                ),
                dcc.Download(id={"type": "fy-export-trigger", "entity": "financial_statements"}),
                dbc.Button(
                    [html.I(className="fas fa-file-excel me-2"), "Export Holdings"],
                    id={"type": "btn-fy-export", "entity": "asset_holdings"},
                    size="sm", color="info", outline=True,
                    style={"borderRadius": "10px", "fontWeight": "600", "fontSize": "11px",
                           "marginBottom": "12px", "marginRight": "8px"},
                ),
                dcc.Download(id={"type": "fy-export-trigger", "entity": "asset_holdings"}),
                dbc.Button(
                    [html.I(className="fas fa-file-excel me-2"), "Export Deposits"],
                    id={"type": "btn-fy-export", "entity": "deposit_holdings"},
                    size="sm", color="info", outline=True,
                    style={"borderRadius": "10px", "fontWeight": "600", "fontSize": "11px",
                           "marginBottom": "12px", "marginRight": "8px"},
                ),
                dcc.Download(id={"type": "fy-export-trigger", "entity": "deposit_holdings"}),
                dbc.Button(
                    [html.I(className="fas fa-file-excel me-2"), "Export Depreciation Account"],
                    id={"type": "btn-fy-export", "entity": "depreciation_account"},
                    size="sm", color="info", outline=True,
                    style={"borderRadius": "10px", "fontWeight": "600", "fontSize": "11px",
                           "marginBottom": "12px", "marginRight": "8px"},
                ),
                dcc.Download(id={"type": "fy-export-trigger", "entity": "depreciation_account"}),
                dbc.Button(
                    [html.I(className="fas fa-file-excel me-2"), "Export Equity (Funds Account)"],
                    id={"type": "btn-fy-export", "entity": "funds_account"},
                    size="sm", color="info", outline=True,
                    style={"borderRadius": "10px", "fontWeight": "600", "fontSize": "11px",
                           "marginBottom": "12px", "marginRight": "8px"},
                ),
                dcc.Download(id={"type": "fy-export-trigger", "entity": "funds_account"}),
                dbc.Button(
                    [html.I(className="fas fa-file-excel me-2"), "Export Balance Sheet"],
                    id={"type": "btn-fy-export", "entity": "balance_sheet"},
                    size="sm", color="info", outline=True,
                    style={"borderRadius": "10px", "fontWeight": "600", "fontSize": "11px",
                           "marginBottom": "12px"},
                ),
                dcc.Download(id={"type": "fy-export-trigger", "entity": "balance_sheet"}),
                # ── Print / PDF / Email (2026-09) ──
                # Reuses the shared letterhead (print_letterhead.py) so the
                # printed 6 Statements carry the same society logo, watermark
                # background, secretary signature and verification QR as every
                # other document.
                #
                # NOTE: the "PDF password (optional)" field that used to sit
                # here was removed. It never protected anything — the
                # encryption path referenced pdf-lib, which has no encryption
                # API at all, and the surrounding JS was a hard syntax error
                # (a stray `def`), so the whole PDF export was broken. Rather
                # than keep a field that collects a secret and silently throws
                # it away, it is gone. Real encryption needs a server-side
                # step (pikepdf/qpdf) on a route that streams the PDF, which
                # the browser-side html2pdf pipeline cannot provide.
                document_action_buttons("fin-stmt", "Email", size="sm", bordered=False, margin_top="0", disabled=bool(error)),
            ]) if selected_fy else None,
        ], style={"display": "flex", "justifyContent": "space-between", "alignItems": "flex-start", "flexWrap": "wrap"}),
    ], style={"padding": "12px 16px",
              "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"})

    if error:
        return html.Div([
            header,
            html.Div(
                dbc.Alert([html.I(className="fas fa-exclamation-triangle me-2"), error],
                          color="warning", style={"borderRadius": "10px"}),
                style={"padding": "16px"},
            ),
        ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
                  "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})

    _FIELD_MAP = {
        "account": "account_name",
        "section": "statement_section",
        "account_code": "account_code",
        "mutuality": "mutuality_nature",
        "mutual/non-mutual": "mutuality_nature",
        "opening_wdv": "opening_wdv",
        "additions_(1st_half)": "additions_first_half",
        "additions_(2nd_half)": "additions_second_half",
        "deductions": "deductions",
        "rate_%": "depreciation_percent",
        "rate_(%)": "depreciation_percent",
        "rate": "depreciation_percent",
        "depreciation": "depreciation_charge",
        "closing_wdv": "closing_wdv",
        "opening_b/f": "own_bf",
        "movement": "own_movement",
        "additions": "additions",
        "closing_c/f": "own_closing",
        "closing_balance": "own_closing",
        # ALL Holdings / ALL Deposits register — fn_asset_holdings_fy /
        # fn_deposit_holdings_fy return columns named (name, ref_no,
        # purchase_date, exit_date, purchase_value, sale_value, stcg,
        # ltcg, closing_wdv), so the display columns (SN#, ISIN#,
        # Disposed Date, Sell Date, Purchase Price, Sell Price) need
        # explicit remaps — without them _make_preview_table looked up
        # "snnum"/"isinnum"/"disposed_date"/"purchase_price"/"sell_price"
        # directly and rendered empty for every row. Note _make_preview_table
        # computes key = col.lower().replace(" ", "_"), so "SN#"/"ISIN#"
        # become "sn#"/"isin#" — both spellings are mapped below.
        "snnum": "ref_no", "sn#": "ref_no",
        "isinnum": "ref_no", "isin#": "ref_no",
        "disposed_date": "exit_date",
        "sell_date": "exit_date",
        "purchase_price": "purchase_value",
        "sell_price": "sale_value",
        "stcg": "stcg",
        "ltcg": "ltcg",
    }

    def _resolve_cell(row, spec):
        """Pull the raw value for one column spec out of a loader row."""
        key = spec.get("key") or spec["label"].lower().replace(" ", "_")
        field = spec.get("field") or _FIELD_MAP.get(key, key)
        val = row.get(field)
        if val is None:
            for alt in spec.get("alt_fields", ()):
                val = row.get(alt)
                if val is not None:
                    break
        if val is None and spec.get("kind") == "text":
            val = row.get(spec.get("label", "").lower().replace(" ", "_"))
        return val

    def _render_cell(val, spec, row, align=None):
        """
        Render one value under the uniform 6-Statements rules.

        kind: text | currency | date | pct | mutuality
        nature: fixed "Dr"/"Cr" for a column whose nature is fixed by
                construction (an asset register's cost column is always a
                debit balance; a disposal gain is always a credit one),
                otherwise resolved per row from the row itself.
        """
        kind = spec.get("kind", "text")

        if kind == "mutuality":
            return html.Td(_fin_mutuality_cell(val),
                          style=_fin_cell(align="center"))

        if kind == "date":
            return html.Td(_fin_date(val),
                          style=_fin_cell(align="center", color=_FIN_TEXT))

        if kind == "pct":
            return html.Td(_fin_pct(val), style=_fin_cell(
                align="right", color=_FIN_TEXT, weight="600"))

        if kind == "currency":
            nature = spec.get("nature") or _fin_nature_of(row)
            color = _fin_value_color(val, nature)
            weight = "600" if spec.get("emphasis") else None
            return html.Td(_fin_money(val), style=_fin_cell(
                align=align or "right", color=color, weight=weight))

        # plain text
        text = "" if val is None else str(val)
        color = _FIN_TEXT
        weight = None
        if text in ("Surplus", "Income", "Cr", "Credit"):
            color, weight = _FIN_CR, "700"
        elif text in ("Deficit", "Expenditure", "Dr", "Debit"):
            color, weight = _FIN_DR, "700"
        elif not text:
            color = _FIN_NIL
        return html.Td(text, style={
            # account / asset names are the one column that genuinely runs
            # long, so let labels wrap instead of forcing a nowrap that would
            # blow the table out sideways
            **_fin_cell(align=align or "left", color=color, weight=weight),
            "whiteSpace": "normal",
        })

    def _make_preview_table(rows, columns, title, max_rows=None, note=None):
        """
        Uniform preview table used by statements 1, 2, 3 and 5.

        `columns` is a list of specs:
            {"label": "Closing WDV", "kind": "currency", "nature": "Dr"}
        Keeping the type and nature on the column spec — instead of inferring
        them from the column's text at render time — is what makes all six
        statements agree on dates, currency and Dr/Cr colouring.
        """
        if not rows:
            heading = _fin_section_title(*title) if isinstance(title, tuple) else title
            return html.Div([
                heading,
                dbc.Alert("No data for this financial year.", color="secondary",
                          style={"borderRadius": "8px", "marginTop": "0",
                                 "fontSize": "11px"}),
            ])

        def _align_of(spec):
            if spec.get("align"):
                return spec["align"]
            return "right" if spec.get("kind") in ("currency", "pct") else "left"

        head = html.Thead(html.Tr(
            [_fin_th(c["label"], align=_align_of(c), width=c.get("width"))
             for c in columns]))

        display_rows = rows[:max_rows] if max_rows else rows
        body_rows = []
        for idx, r in enumerate(display_rows):
            zebra = _FIN_ZEBRA if idx % 2 else None
            cells = []
            for c in columns:
                td = _render_cell(_resolve_cell(r, c), c, r, align=_align_of(c))
                if zebra:
                    td.style = dict(td.style, background=zebra)
                cells.append(td)
            body_rows.append(html.Tr(cells))

        table = dbc.Table(
            [head, html.Tbody(body_rows)],
            bordered=False, hover=True, responsive=True, size="sm",
            striped=False,
            style={"marginTop": "0", "marginBottom": "6px",
                   "border": f"1px solid {_FIN_RULE}",
                   "borderRadius": "8px", "overflow": "hidden",
                   "fontVariantNumeric": "tabular-nums"},
        )

        row_count = len(rows)
        cap_note = None
        if max_rows and row_count > max_rows:
            cap_note = html.Div(
                f"Showing {max_rows} of {row_count:,} rows — "
                f"export for the complete register.",
                style={"fontSize": "10px", "color": _FIN_NIL,
                       "fontStyle": "italic", "marginBottom": "8px"})

        return html.Div([
            _fin_section_title(*title) if isinstance(title, tuple) else title,
            table,
            note,
            cap_note,
        ])

    def _make_balance_sheet_preview(rows, title):
        """
        Balance Sheet preview in two-column format with level 2 depth
        hierarchy (L1 Category -> L2 Child Group -> L3 Grandchild Leaf).

        Every side entry carries the Dr/Cr nature of the account it came
        from (taken from fn_fy_closing_report's drcr_account) so that
        asset-side values print in red and liability/equity-side values in
        green, exactly like the other five statements.
        """
        if not rows:
            heading = _fin_section_title(*title) if isinstance(title, tuple) else title
            return html.Div([
                heading,
                dbc.Alert("No data for this financial year.", color="secondary",
                          style={"borderRadius": "8px", "marginTop": "0",
                                 "fontSize": "11px"}),
            ])

        has_hierarchy = any(r.get("parent_account_id") is not None or r.get("sort_path") for r in rows)

        if has_hierarchy:
            children_by_parent = {}
            for r in rows:
                pid = r.get("parent_account_id")
                if pid is not None:
                    children_by_parent.setdefault(pid, []).append(r)

            root = next((r for r in rows if r.get("parent_account_id") is None), None)
            root_id = root.get("account_id") if root else None
            root_children = children_by_parent.get(root_id, []) if root_id else [r for r in rows if r.get("parent_account_id") is None or r.get("depth") == 1]

            if not root_children:
                root_children = [r for r in rows if not r.get("parent_account_id")]

            cap_ac = next((c for c in root_children if c.get("tab_name") == "CapAc"), None)

            liabilities_nodes = [c for c in root_children if c.get("drcr_account") == "Cr" and c is not cap_ac]
            assets_nodes = [c for c in root_children if c.get("drcr_account") == "Dr"]
            equity_nodes = [cap_ac] if cap_ac else [c for c in root_children if c.get("tab_name") == "CapAc" or "capital" in (c.get("account_name") or "").lower()]

            if not liabilities_nodes and not assets_nodes:
                assets_nodes = [r for r in rows if r.get("statement_section") == "Assets" or r.get("drcr_account") == "Dr"]
                liabilities_nodes = [r for r in rows if r.get("statement_section") == "Liabilities" or (r.get("drcr_account") == "Cr" and r.get("tab_name") != "CapAc")]
                equity_nodes = [r for r in rows if r.get("statement_section") == "Equity" or r.get("tab_name") == "CapAc"]

            def _amt(node):
                return float(node.get("display_amount") or node.get("amount")
                             or node.get("total_closing") or 0)

            total_assets = sum(_amt(r) for r in assets_nodes)
            total_liabilities = sum(_amt(r) for r in liabilities_nodes)
            total_equity = sum(_amt(r) for r in equity_nodes)

            def _build_hierarchical_side(nodes, section_title, default_nature):
                # (label, raw_amount_or_None, kind, indent, nature)
                side = [(section_title, None, "header", 0, None, None)]
                for n in nodes:
                    n_name = n.get("account_name") or n.get("name") or ""
                    n_amt = _amt(n)
                    n_nature = _fin_nature_of(n) or default_nature
                    kids = children_by_parent.get(n.get("account_id") or n.get("id"), [])
                    if kids:
                        side.append((n_name, n_amt, "parent_node", 0, n_nature,
                                     _fin_stat_of(n)))
                        for k in kids:
                            k_name = k.get("account_name") or k.get("name") or ""
                            k_amt = float(k.get("display_amount") or k.get("amount")
                                          or k.get("total_closing") or k.get("own_closing") or 0)
                            k_nature = _fin_nature_of(k) or n_nature
                            grandkids = children_by_parent.get(k.get("account_id") or k.get("id"), [])
                            if grandkids:
                                side.append((k_name, k_amt, "child_node", 1, k_nature,
                                             _fin_stat_of(k)))
                                for gk in grandkids:
                                    gk_name = gk.get("account_name") or gk.get("name") or ""
                                    gk_amt = float(gk.get("display_amount") or gk.get("amount")
                                                   or gk.get("own_closing") or 0)
                                    side.append((gk_name, gk_amt, "grandchild_node", 2,
                                                 _fin_nature_of(gk) or k_nature,
                                                 _fin_stat_of(gk)))
                            else:
                                side.append((k_name, k_amt, "child_node", 1, k_nature,
                                             _fin_stat_of(k)))
                    else:
                        side.append((n_name, n_amt, "item", 0, n_nature,
                                     _fin_stat_of(n)))
                return side

            left_side = _build_hierarchical_side(liabilities_nodes, "Liabilities", "Cr")
            if liabilities_nodes:
                left_side.append(("Total Liabilities", total_liabilities, "subtotal", 0, "Cr", None))
            if equity_nodes:
                left_side += _build_hierarchical_side(equity_nodes, "Equity", "Cr")
                left_side.append(("Total Equity", total_equity, "subtotal", 0, "Cr", None))
            left_side.append(("Total Liabilities + Equity", total_liabilities + total_equity, "total", 0, "Cr", None))

            right_side = _build_hierarchical_side(assets_nodes, "Assets", "Dr")
            right_side.append(("Total Assets", total_assets, "total", 0, "Dr", None))
        else:
            assets = [r for r in rows if r.get("statement_section") == "Assets" or r.get("drcr_account") == "Dr"]
            liabilities = [r for r in rows if r.get("statement_section") == "Liabilities" or (r.get("drcr_account") == "Cr" and r.get("tab_name") != "CapAc")]
            equity = [r for r in rows if r.get("statement_section") == "Equity" or r.get("tab_name") == "CapAc"]

            def _amt(r):
                return float(r.get("amount") or r.get("display_amount") or 0)

            total_assets = sum(_amt(r) for r in assets)
            total_liabilities = sum(_amt(r) for r in liabilities)
            total_equity = sum(_amt(r) for r in equity)

            def _build_side(section_rows, section_title, default_nature):
                side = [(section_title, None, "header", 0, None, None)]
                for r in section_rows:
                    side.append((r.get("account_name") or "", _amt(r), "item", 0,
                                 _fin_nature_of(r) or default_nature, _fin_stat_of(r)))
                return side

            left_side = _build_side(liabilities, "Liabilities", "Cr")
            if liabilities:
                left_side.append(("Total Liabilities", total_liabilities, "subtotal", 0, "Cr", None))
            left_side += _build_side(equity, "Equity", "Cr")
            if equity:
                left_side.append(("Total Equity", total_equity, "subtotal", 0, "Cr", None))
            left_side.append(("Total Liabilities + Equity", total_liabilities + total_equity, "total", 0, "Cr", None))

            right_side = _build_side(assets, "Assets", "Dr")
            right_side.append(("Total Assets", total_assets, "total", 0, "Dr", None))

        def _style_for(kind, align_right=False, indent=0):
            st = _fin_cell(align="right" if align_right else "left",
                           color=_FIN_TEXT, indent=indent)
            if kind == "header":
                st.update({"fontSize": "10px", "fontWeight": "700",
                           "color": "#ffffff", "background": _FIN_NAVY,
                           "textTransform": "uppercase", "letterSpacing": "0.5px",
                           "padding": "8px 10px", "whiteSpace": "normal",
                           "textAlign": "left"})
            elif kind == "parent_node":
                st.update({"fontWeight": "700", "color": _FIN_NAVY,
                           "background": "#eef2f7", "whiteSpace": "normal"})
            elif kind == "child_node":
                st.update({"fontWeight": "600", "background": "#f6f9fc",
                           "whiteSpace": "normal"})
            elif kind == "grandchild_node":
                st.update({"fontWeight": "400", "color": "#4a505a",
                           "whiteSpace": "normal"})
            elif kind == "subtotal":
                st.update({"fontWeight": "700", "background": "#eef2f7",
                           "borderTop": f"1px solid {_FIN_NAVY}33"})
            elif kind == "total":
                st.update({"fontWeight": "700", "background": "#e4ebf3",
                           "borderTop": f"2px solid {_FIN_NAVY}"})
            return st

        def _label_cell(label, kind, indent, stat):
            """
            Account name, plus the statutory head it is mapped to as a
            muted caption underneath.

            The caption is the fix for the screen/export vocabulary split:
            financial_statements_export.py groups the Balance Sheet by
            statutory_head_label and prints that as the group header, so a
            line reading "Sinking Fund Reserve" on the card was exported as
            "Interest-Free Maintenance Security Corpus". Showing both, in
            the same cell, means an auditor reading the screen and the
            workbook are looking at the same classification.
            """
            if not stat:
                return html.Td(label, style=_style_for(kind, indent=indent))
            code, stat_label = stat
            caption = f"{stat_label} · {code}" if code else stat_label
            return html.Td([
                html.Div(label),
                html.Div(caption, style={
                    "fontSize": "9px", "fontWeight": "400",
                    "color": _FIN_NIL, "fontStyle": "italic",
                    "marginTop": "1px", "whiteSpace": "normal",
                }),
            ], style=_style_for(kind, indent=indent))

        def _cells(label, amount, kind, indent, nature, stat=None):
            if kind == "header":
                return [html.Td(label, colSpan=2, style=_style_for("header"))]
            return [
                _label_cell(label, kind, indent, stat),
                html.Td(_fin_money(amount), style={
                    **_style_for(kind, align_right=True),
                    "color": _fin_value_color(amount, nature),
                    "fontWeight": "700" if kind in ("parent_node", "subtotal", "total") else None,
                }),
            ]

        n_rows = max(len(left_side), len(right_side))
        body_rows = []
        for i in range(n_rows):
            l = left_side[i] if i < len(left_side) else ("", None, "item", 0, "Cr", None)
            r = right_side[i] if i < len(right_side) else ("", None, "item", 0, "Dr", None)

            row_cells = _cells(*l)
            row_cells.append(html.Td("", style={"width": "18px", "padding": "0",
                                                "background": "transparent"}))
            row_cells.extend(_cells(*r))
            body_rows.append(html.Tr(row_cells))

        head = html.Thead(html.Tr([
            _fin_th("Liabilities & Equity", width="30%"),
            _fin_th("Amount (₹)", align="right", width="20%"),
            html.Th("", style={"width": "18px", "padding": "0", "border": "none"}),
            _fin_th("Assets", width="26%"),
            _fin_th("Amount (₹)", align="right", width="20%"),
        ]))

        table = dbc.Table(
            [head, html.Tbody(body_rows)],
            bordered=False, hover=True, responsive=True, size="sm",
            striped=False,
            style={"marginTop": "0", "marginBottom": "6px",
                   "border": f"1px solid {_FIN_RULE}",
                   "borderRadius": "8px", "overflow": "hidden",
                   "fontVariantNumeric": "tabular-nums"},
        )

        diff = total_assets - (total_liabilities + total_equity)
        balance_note = None
        if abs(diff) > 0.01:
            balance_note = html.Div(
                "\u26a0 Out of balance by " + _fin_money(abs(diff)),
                style={"fontSize": "11px", "color": _FIN_DR,
                       "fontWeight": "600", "fontStyle": "italic",
                       "marginTop": "8px"})
        else:
            balance_note = _fin_footnote(
                "Balance sheet agrees: Total Assets = Total Liabilities + "
                "Total Equity.  Cr-natured balances print in green, "
                "Dr-natured balances in red.")

        return html.Div([
            _fin_section_title(*title) if isinstance(title, tuple) else title,
            table,
            balance_note,
        ])

    def _make_ie_preview(rows, title):
        """
        Income & Expenditure Account (accrual basis): section header rows,
        individual account rows with a plain-text Mutual / Non-Mutual
        indicator, section sub-totals and a final Surplus/Deficit row.

        Income is Cr-natured and prints green, Expenditure is Dr-natured and
        prints red — the same rule the other five statements follow.
        """
        if not rows:
            heading = _fin_section_title(*title) if isinstance(title, tuple) else title
            return html.Div([
                heading,
                dbc.Alert("No data for this financial year.", color="secondary",
                          style={"borderRadius": "8px", "marginTop": "0",
                                 "fontSize": "11px"}),
            ])

        income_rows = [r for r in rows if r.get("statement_section") == "Income"]
        expense_rows = [r for r in rows if r.get("statement_section") == "Expenditure"]

        income_total = sum((D(r.get("amount")) for r in income_rows), Decimal(0))
        expense_total = sum((D(r.get("amount")) for r in expense_rows), Decimal(0))
        surplus = income_total - expense_total
        sd_label = "Surplus" if surplus >= 0 else "Deficit"

        body_rows = []

        def _section_header(label):
            return html.Tr([
                html.Td(label, colSpan=4, style={
                    **_fin_cell(),
                    "fontSize": "10px", "fontWeight": "700", "color": "#ffffff",
                    "background": _FIN_NAVY, "textTransform": "uppercase",
                    "letterSpacing": "0.5px", "padding": "8px 10px",
                }),
            ])

        def _section_subtotal(label, val, nature):
            return html.Tr([
                html.Td("", style={"width": "1%", "border": "none"}),
                html.Td(label, colSpan=2, style={
                    **_fin_cell(color=_FIN_NAVY, weight="700"),
                    "background": "#eef2f7",
                    "borderTop": f"1px solid {_FIN_NAVY}33",
                }),
                html.Td(_fin_money(val), style={
                    **_fin_cell(align="right", color=_fin_value_color(val, nature),
                                weight="700"),
                    "background": "#eef2f7",
                    "borderTop": f"1px solid {_FIN_NAVY}33",
                }),
            ])

        def _account_row(r, nature, zebra):
            code = r.get("account_code")
            name = r.get("account_name") or ""
            amount = r.get("amount")
            return html.Tr([
                html.Td(str(code) if code else "",
                        style=_fin_cell(color=_FIN_NIL, weight="500", background=zebra)),
                html.Td(name, style=_fin_cell(color=_FIN_TEXT, background=zebra)),
                html.Td(_fin_mutuality_cell(r.get("mutuality_nature")),
                        style=_fin_cell(align="center", background=zebra)),
                html.Td(_fin_money(amount), style={
                    **_fin_cell(align="right",
                                color=_fin_value_color(amount, nature),
                                weight="600", background=zebra),
                }),
            ])

        def _section_block(label, section_rows, nature, total_label, total):
            out = [_section_header(label)]
            for i, r in enumerate(section_rows):
                out.append(_account_row(r, nature, _FIN_ZEBRA if i % 2 else None))
            out.append(_section_subtotal(total_label, total, nature))
            return out

        if income_rows:
            body_rows += _section_block("Income", income_rows, "Cr",
                                        "Total Income", income_total)
        if expense_rows:
            body_rows += _section_block("Expenditure", expense_rows, "Dr",
                                        "Total Expenditure", expense_total)

        # Surplus / Deficit — the result line, not a nature-coloured balance
        body_rows.append(html.Tr([
            html.Td("", style={"border": "none"}),
            html.Td(f"Excess of Income over Expenditure ({sd_label})", colSpan=2, style={
                **_fin_cell(color=_FIN_NAVY, weight="700"),
                "background": "#e4ebf3",
                "borderTop": f"2px solid {_FIN_NAVY}",
            }),
            html.Td(_fin_money(abs(surplus)), style={
                **_fin_cell(align="right", weight="700",
                            color=_FIN_CR if surplus >= 0 else _FIN_DR),
                "background": "#e4ebf3",
                "borderTop": f"2px solid {_FIN_NAVY}",
            }),
        ]))

        head = html.Thead(html.Tr([
            _fin_th("Code", width="8%"),
            _fin_th("Particulars"),
            _fin_th("Mutual / Non-Mutual", align="center", width="18%"),
            _fin_th("Amount (₹)", align="right", width="22%"),
        ]))

        table = dbc.Table(
            [head, html.Tbody(body_rows)],
            bordered=False, hover=True, responsive=True, size="sm",
            striped=False,
            style={"marginTop": "0", "marginBottom": "6px",
                   "border": f"1px solid {_FIN_RULE}",
                   "borderRadius": "8px", "overflow": "hidden",
                   "fontVariantNumeric": "tabular-nums"},
        )

        return html.Div([
            _fin_section_title(*title) if isinstance(title, tuple) else title,
            table,
            _fin_footnote(
                "Prepared on accrual basis. Income accounts are Cr-natured "
                "(green) and expenditure accounts Dr-natured (red). "
                "Mutual income is exempt from tax; Non-Mutual is taxable. "
                "Surplus / Deficit = Total Income \u2212 Total Expenditure."),
        ])

    # All six named sections are always rendered. The previous short-circuit
    # replaced the entire report with one generic "No data found" alert, which
    # removed the section headings exactly when a first-year or newly-created
    # society most needs to see what the six statements are. Each section
    # already carries its own empty state, so an overall banner is placed above
    # them instead of replacing them.
    if not any((holdings_rows, deposits_rows, dep_rows,
                ie_rows, funds_rows, bs_rows)):
        no_data_banner = dbc.Alert(
            "No data for this financial year \u2014 each statement is shown below.",
            color="secondary",
            style={"borderRadius": "10px", "marginBottom": "12px"},
        )
    else:
        no_data_banner = None

    # ── Uniform column specs for every statement ─────────────────────────
    # Each spec carries its own value kind (text / currency / date / pct)
    # and, for currency columns, the Dr/Cr nature of the balance — so the
    # on-screen tables and the printed/PDF/emailed tables (which reuse
    # these very same specs below) cannot drift apart in how they format
    # a value.
    #
    # Register statements (1 & 2) have no drcr_account column, but their
    # nature is fixed by construction: an asset/deposit carried at cost
    # or written-down value is a Dr balance, while the disposal proceeds
    # and the capital gain recognised on disposal are Cr balances.
    _REGISTER_NAME = [{"label": "Name", "kind": "text"}]
    _REGISTER_MONEY = [
        {"label": "Purchase Price", "kind": "currency", "nature": "Dr",
         "field": "purchase_value"},
        {"label": "Closing WDV", "kind": "currency", "nature": "Dr",
         "field": "closing_wdv", "emphasis": True},
        {"label": "Sell Price", "kind": "currency", "nature": "Cr",
         "field": "sale_value"},
        {"label": "STCG", "kind": "currency", "nature": "Cr", "field": "stcg"},
        {"label": "LTCG", "kind": "currency", "nature": "Cr", "field": "ltcg"},
    ]

    def _register_cols(ref_label, ref_field, exit_label):
        return (_REGISTER_NAME
                + [{"label": ref_label, "kind": "text", "field": ref_field}]
                + [{"label": "Purchase Date", "kind": "date", "field": "purchase_date"},
                   {"label": exit_label, "kind": "date", "field": "exit_date"}]
                + _REGISTER_MONEY)

    HOLDINGS_COLS = _register_cols("SN#", "ref_no", "Disposed Date")
    DEPOSITS_COLS = _register_cols("ISIN#", "ref_no", "Sell Date")

    # Section 3 is a written-down-value schedule over depreciable asset
    # blocks, so every money column there is a Dr balance.
    DEP_COLS = (
        [{"label": "Account", "kind": "text", "field": "account_name"}]
        + [{"label": lab, "kind": "currency", "nature": "Dr", "field": fld,
            "emphasis": fld == "closing_wdv"}
           for lab, fld in (
               ("Opening WDV", "opening_wdv"),
               ("Additions (1st Half)", "additions_first_half"),
               ("Additions (2nd Half)", "additions_second_half"),
               ("Deductions", "deductions"),
           )]
        + [{"label": "Rate %", "kind": "pct", "field": "depreciation_percent",
            "alt_fields": ("depreciation_rate", "dep_rate", "rate")}]
        + [{"label": lab, "kind": "currency", "nature": "Dr", "field": fld,
            "emphasis": fld == "closing_wdv"}
           for lab, fld in (
               ("Depreciation", "depreciation_charge"),
               ("Closing WDV", "closing_wdv"),
           )]
    )

    # Section 5 covers Corpus Fund / Capital Account / Sinking Fund /
    # Repair & Maintenance — all of them Cr-natured fund balances.
    FUNDS_COLS = (
        [{"label": "Account", "kind": "text", "field": "account_name"}]
        + [{"label": lab, "kind": "currency", "nature": "Cr", "field": fld,
            "emphasis": fld == "own_closing"}
           for lab, fld in (
               ("Opening B/F", "own_bf"),
               ("Additions", "additions"),
               ("Deductions", "deductions"),
               ("Closing C/F", "own_closing"),
           )]
    )

    holdings_preview = _make_preview_table(
        holdings_rows, HOLDINGS_COLS,
        (1, "ALL Holdings",
         "Tangible fixed assets — complete register (active and disposed)"),
    )
    deposits_preview = _make_preview_table(
        deposits_rows, DEPOSITS_COLS,
        (2, "ALL Deposits",
         "Intangible investments — complete register"),
    )
    dep_preview = _make_preview_table(
        dep_rows, DEP_COLS,
        (3, "Depreciation Account",
         "Fixed assets — written-down value schedule (WDV method)"),
    )
    ie_preview = _make_ie_preview(
        ie_rows,
        (4, "Income & Expenditure Account", "Accrual basis"),
    )
    funds_preview = _make_preview_table(
        funds_rows, FUNDS_COLS,
        (5, "ALL Equity",
         "Corpus Fund · Capital Account · Sinking Fund · Repair & Maintenance"),
    )
    bs_preview = _make_balance_sheet_preview(
        bs_rows,
        (6, "Balance Sheet",
         "Two-column format — parent account hierarchy"),
    )
    
    # Verification QR code stamp & Authorised Signatory Footer
    qr_img = None
    qr_payload_text = ""
    try:
        from app.services.qr_service import generate_qr_code
        qr_img, qr_payload_text = generate_qr_code(1, "FIN", selected_fy or 2026)
    except Exception:  # noqa: BLE001, S110
        pass

    import hashlib
    payload_hash = hashlib.sha256(f"FIN-CERT-{selected_fy or 2026}-{society_name}".encode()).hexdigest()[:16].upper()

    # ── Letterhead data for Print / Password-Protected PDF / Email ──
    # Reuses the shared letterhead (print_letterhead.py) so the printed
    # 6 Statements carry the same society logo, watermark background,
    # secretary signature and verification QR as every other document.
    # The optional password field on the card locks the PDF via
    # pdf-lib.js — no server-side PDF library required.
    from app.dash_apps.callbacks.print_letterhead import (
        QR_CAPTION,
        get_letterhead_assets,
    )
    # society_row lets a caller supply the societies row it already has, which
    # keeps this renderer free of an ambient database round-trip (it is
    # otherwise a pure function of its arguments). Only fall back to a query
    # when the caller could not supply the row.
    _society_row = society_row
    if _society_row is None and society_id:
        try:
            from database.db_manager import db as _db
            _society_row = _db._execute(
                "SELECT * FROM societies WHERE id=%s", (society_id,), fetch_one=True
            )
        except Exception:  # noqa: BLE001
            _society_row = None
    _society_row = _society_row or {"name": society_name, "address": ""}
    _letterhead = get_letterhead_assets(_society_row, society_id)
    _fin_qr_url = ""
    try:
        if society_id:
            from app.services.qr_service import generate_qr_code
            _qr_img, _ = generate_qr_code(society_id, "FIN", selected_fy or 2026)
            _fin_qr_url = _qr_img or ""
    except Exception:  # noqa: BLE001, S110
        pass

    # ──────────────────────────────────────────────────────────────────
    # Build printable HTML body from the 6 Statements data
    # ──────────────────────────────────────────────────────────────────
    # The print / password-protected-PDF / email path renders plain HTML
    # strings, so it cannot share the dash components above — but it DOES
    # share their column specs (HOLDINGS_COLS … FUNDS_COLS) and the same
    # _fin_* value formatters, so dd/mm/yyyy dates, ₹ currency, green Cr
    # / red Dr values and the plain-text mutuality indicator all come out
    # identical on screen and on paper.
    def _html_th(label, align="left"):
        return (f'<th style="padding:7px 8px;background:{_FIN_NAVY};'
                f'color:#fff;font-size:9.5px;font-weight:700;'
                f'text-transform:uppercase;letter-spacing:0.5px;'
                f'text-align:{align};white-space:nowrap;'
                f'border:1px solid {_FIN_NAVY}">{label}</th>')

    def _html_td(text, align="left", color=_FIN_TEXT, weight=None,
                 bg=None, indent=0, border_top=None):
        style = (f'padding:5px 8px;font-size:11px;text-align:{align};'
                 f'color:{color};white-space:nowrap;'
                 f'font-variant-numeric:tabular-nums;'
                 f'border:1px solid #e3e8ef;')
        if weight:
            style += f'font-weight:{weight};'
        if bg:
            style += f'background:{bg};'
        if indent:
            style += f'padding-left:{8 + indent * 14}px;'
        if border_top:
            style += border_top
        return f'<td style="{style}">{text}</td>'

    def _html_label(name, stat, indent=0, **kw):
        """
        Account name plus its statutory head as a muted italic caption —
        the print/PDF twin of _label_cell on the card, so the letterhead
        carries the same statutory vocabulary as both the screen and the
        Excel export.
        """
        if not stat:
            return _html_td(name, "left", indent=indent, **kw)
        code, stat_label = stat
        caption = f"{stat_label} · {code}" if code else stat_label
        return _html_td(
            f'<div>{name}</div>'
            f'<div style="font-size:8.5px;color:{_FIN_NIL};'
            f'font-style:italic;margin-top:1px">{caption}</div>',
            "left", indent=indent, **kw)

    def _fin_mutuality_html(nature):
        if not nature:
            return "—"
        if "non" in str(nature).lower():
            return f'<span style="color:{_FIN_DR};font-weight:600">Non-Mutual</span>'
        return f'<span style="color:{_FIN_CR};font-weight:600">Mutual</span>'

    def _html_section(num, title, note=None):
        note_html = (f'<span style="font-size:10px;color:{_FIN_NIL};'
                     f'font-style:italic;margin-left:8px">{note}</span>'
                     ) if note else ""
        return (
            f'<div style="margin:22px 0 8px;padding-bottom:5px;'
            f'border-bottom:2px solid {_FIN_NAVY}22">'
            f'<span style="display:inline-block;background:{_FIN_NAVY};'
            f'color:#fff;border-radius:4px;padding:1px 6px;'
            f'font-size:9.5px;font-weight:700;margin-right:8px">{num}</span>'
            f'<span style="font-size:12.5px;font-weight:700;'
            f'color:{_FIN_NAVY}">{title}</span>{note_html}</div>'
        )

    def _html_table(num, title, rows, columns, note=None, subtitle=None):
        if not rows:
            return (_html_section(num, title, subtitle)
                    + f'<p style="font-size:10px;color:{_FIN_NIL};'
                      f'font-style:italic;margin:0 0 14px">No data for this '
                      f'financial year.</p>')
        head = "".join(
            _html_th(c["label"],
                     "right" if c.get("kind") in ("currency", "pct")
                     else ("center" if c.get("kind") == "date" else "left"))
            for c in columns)
        body_rows = []
        for idx, r in enumerate(rows):
            bg = _FIN_ZEBRA if idx % 2 else None
            cells = []
            for c in columns:
                val = _resolve_cell(r, c)
                kind = c.get("kind", "text")
                if kind == "date":
                    cells.append(_html_td(_fin_date(val), "center", bg=bg))
                elif kind == "pct":
                    cells.append(_html_td(_fin_pct(val), "right", weight="600", bg=bg))
                elif kind == "currency":
                    nature = c.get("nature") or _fin_nature_of(r)
                    cells.append(_html_td(
                        _fin_money(val), "right",
                        color=_fin_value_color(val, nature),
                        weight="600" if c.get("emphasis") else None, bg=bg))
                elif kind == "mutuality":
                    cells.append(_html_td(
                        _fin_mutuality_html(
                            val.get("mutuality_nature")
                            if isinstance(val, dict) else val),
                        "center", bg=bg))
                else:
                    text = "" if val is None else str(val)
                    cells.append(_html_td(
                        text, "left",
                        color=_FIN_NIL if not text else _FIN_TEXT, bg=bg))
            body_rows.append("<tr>" + "".join(cells) + "</tr>")
        foot = (f'<div style="font-size:9.5px;color:{_FIN_NIL};'
                f'font-style:italic;margin-top:4px">{note}</div>') if note else ""
        return (
            _html_section(num, title, subtitle)
            + f'<table style="width:100%;border-collapse:collapse;'
              f'margin-bottom:14px;font-family:Arial,Helvetica,sans-serif">'
              f'<thead><tr>{head}</tr></thead>'
              f'<tbody>{"".join(body_rows)}</tbody></table>{foot}'
        )

    def _build_ie_html():
        income_rows = [r for r in ie_rows if r.get("statement_section") == "Income"]
        expense_rows = [r for r in ie_rows if r.get("statement_section") == "Expenditure"]
        income_total = sum((D(r.get("amount")) for r in income_rows), Decimal(0))
        expense_total = sum((D(r.get("amount")) for r in expense_rows), Decimal(0))
        surplus = income_total - expense_total
        sd_label = "Surplus" if surplus >= 0 else "Deficit"

        head = (_html_th("Code", "left") + _html_th("Particulars", "left")
                + _html_th("Mutual / Non-Mutual", "center")
                + _html_th("Amount (₹)", "right"))

        def _band(label):
            return (f'<tr><td colspan="4" style="padding:7px 8px;'
                    f'background:{_FIN_NAVY};color:#fff;font-size:9.5px;'
                    f'font-weight:700;text-transform:uppercase;'
                    f'letter-spacing:0.5px">{label}</td></tr>')

        def _block(label, section_rows, nature, total_label, total):
            out = [_band(label)]
            for idx, r in enumerate(section_rows):
                bg = _FIN_ZEBRA if idx % 2 else None
                amt = r.get("amount")
                out.append("<tr>"
                           + _html_td(r.get("account_code") or "", "left",
                                      color=_FIN_NIL, bg=bg)
                           + _html_td(r.get("account_name") or "", "left", bg=bg)
                           + _html_td(_fin_mutuality_html(r.get("mutuality_nature")),
                                      "center", bg=bg)
                           + _html_td(_fin_money(amt), "right",
                                      color=_fin_value_color(amt, nature),
                                      weight="600", bg=bg)
                           + "</tr>")
            out.append(
                "<tr>"
                + _html_td("", "left", bg="#eef2f7")
                + _html_td(total_label, "left", color=_FIN_NAVY,
                           weight="700", bg="#eef2f7")
                + _html_td("", "left", bg="#eef2f7")
                + _html_td(_fin_money(total), "right",
                           color=_fin_value_color(total, nature),
                           weight="700", bg="#eef2f7")
                + "</tr>")
            return "".join(out)

        body = ""
        if income_rows:
            body += _block("Income", income_rows, "Cr",
                           "Total Income", income_total)
        if expense_rows:
            body += _block("Expenditure", expense_rows, "Dr",
                           "Total Expenditure", expense_total)
        body += (
            "<tr>"
            + _html_td("", "left", bg="#e4ebf3")
            + _html_td(f"Excess of Income over Expenditure ({sd_label})",
                       "left", color=_FIN_NAVY, weight="700", bg="#e4ebf3")
            + _html_td("", "left", bg="#e4ebf3")
            + _html_td(_fin_money(abs(surplus)), "right", weight="700",
                       color=_FIN_CR if surplus >= 0 else _FIN_DR,
                       bg="#e4ebf3")
            + "</tr>"
        )

        return (
            _html_section(4, "Income & Expenditure Account", "Accrual basis")
            + f'<table style="width:100%;border-collapse:collapse;'
              f'margin-bottom:14px;font-family:Arial,Helvetica,sans-serif">'
              f'<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'
            + f'<div style="font-size:9.5px;color:{_FIN_NIL};'
              f'font-style:italic;margin-top:4px">Prepared on accrual basis. '
              f'Income accounts are Cr-natured (green) and expenditure accounts '
              f'Dr-natured (red). Mutual income is exempt from tax; Non-Mutual '
              f'is taxable. Surplus / Deficit = Total Income &#8722; Total '
              f'Expenditure.</div>'
        )

    def _build_fin_stmts_body_html():
        """Build HTML string of the 6 Statements for print/PDF/email."""
        parts = [
            _html_table(
                1, "ALL Holdings", holdings_rows, HOLDINGS_COLS,
                note="Dates shown dd/mm/yyyy. Cost and written-down value are "
                     "Dr-natured (red); disposal proceeds and capital gains are "
                     "Cr-natured (green).",
                subtitle="Tangible fixed assets — complete register "
                         "(active and disposed)"),
            _html_table(
                2, "ALL Deposits", deposits_rows, DEPOSITS_COLS,
                note="Dates shown dd/mm/yyyy. Carrying value is Dr-natured "
                     "(red); sale proceeds and capital gains are Cr-natured "
                     "(green).",
                subtitle="Intangible investments — complete register"),
            _html_table(
                3, "Depreciation Account", dep_rows, DEP_COLS,
                subtitle="Fixed assets — written-down value schedule (WDV method)"),
        ]
        if ie_rows:
            parts.append(_build_ie_html())
        if funds_rows:
            parts.append(_html_table(
                5, "ALL Equity", funds_rows, FUNDS_COLS,
                subtitle="Corpus Fund · Capital Account · Sinking Fund · "
                         "Repair & Maintenance"))
        if bs_rows:
            parts.append(_build_bs_html(bs_rows))

        # Footer
        parts.append(
            f'<div style="margin-top:30px;padding-top:12px;border-top:1px solid #e0e0e0;font-size:11px;color:#555">'
            f'<div style="display:flex;justify-content:space-between">'
            f'<div><strong>VERIFIED FINANCIAL STATEMENT</strong><br>For {society_name}</div>'
            f'<div style="text-align:right">Authorised Signatory / Hon. Treasurer<br>Apex Estate Hub System Generated</div>'
            f'</div></div>'
        )

        return ''.join(parts)

    def _build_bs_html(rows):
        """Balance Sheet HTML, two-column format, Dr/Cr coloured by nature."""
        color = _FIN_NAVY
        any(r.get("parent_account_id") is not None or r.get("sort_path") for r in rows)
        children_by_parent = {}
        for r in rows:
            pid = r.get("parent_account_id")
            if pid is not None:
                children_by_parent.setdefault(pid, []).append(r)

        root = next((r for r in rows if r.get("parent_account_id") is None), None)
        root_id = root.get("account_id") if root else None
        root_children = children_by_parent.get(root_id, []) if root_id else [r for r in rows if r.get("parent_account_id") is None or r.get("depth") == 1]

        if not root_children:
            root_children = [r for r in rows if not r.get("parent_account_id")]

        cap_ac = next((c for c in root_children if c.get("tab_name") == "CapAc"), None)

        liabilities_nodes = [c for c in root_children if c.get("drcr_account") == "Cr" and c is not cap_ac]
        assets_nodes = [c for c in root_children if c.get("drcr_account") == "Dr"]
        equity_nodes = [cap_ac] if cap_ac else [c for c in root_children if c.get("tab_name") == "CapAc" or "capital" in (c.get("account_name") or "").lower()]

        if not liabilities_nodes and not assets_nodes:
            assets_nodes = [r for r in rows if r.get("statement_section") == "Assets" or r.get("drcr_account") == "Dr"]
            liabilities_nodes = [r for r in rows if r.get("statement_section") == "Liabilities" or (r.get("drcr_account") == "Cr" and r.get("tab_name") != "CapAc")]
            equity_nodes = [r for r in rows if r.get("statement_section") == "Equity" or r.get("tab_name") == "CapAc"]

        def _amt(node):
            return float(node.get("display_amount") or node.get("amount")
                         or node.get("total_closing") or 0)

        def _build_side(nodes, section_title, default_nature):
            out = [(f'<tr><th colspan="2" style="padding:7px 8px;background:{color};'
                   f'color:#fff;font-size:9.5px;font-weight:700;'
                   f'text-transform:uppercase;letter-spacing:0.5px;'
                   f'border:1px solid {color}">{section_title}</th></tr>')]
            for n in nodes:
                n_name = n.get("account_name") or n.get("name") or ""
                n_amt = _amt(n)
                n_nature = _fin_nature_of(n) or default_nature
                kids = children_by_parent.get(n.get("account_id") or n.get("id"), [])
                if kids:
                    out.append(
                        "<tr>"
                        + _html_label(n_name, _fin_stat_of(n), color=color,
                                      weight="700", bg="#eef2f7")
                        + _html_td(_fin_money(n_amt), "right",
                                   color=_fin_value_color(n_amt, n_nature),
                                   weight="700", bg="#eef2f7")
                        + "</tr>")
                    for k in kids:
                        k_name = k.get("account_name") or k.get("name") or ""
                        k_amt = float(k.get("display_amount") or k.get("amount")
                                      or k.get("total_closing") or k.get("own_closing") or 0)
                        k_nature = _fin_nature_of(k) or n_nature
                        grandkids = children_by_parent.get(k.get("account_id") or k.get("id"), [])
                        if grandkids:
                            out.append("<tr>" + _html_label("↳ " + k_name, _fin_stat_of(k),
                                                            weight="600", indent=1, bg="#f6f9fc")
                                       + _html_td(_fin_money(k_amt), "right",
                                                  color=_fin_value_color(k_amt, k_nature),
                                                  weight="600", bg="#f6f9fc") + "</tr>")
                            for gk in grandkids:
                                gk_name = gk.get("account_name") or gk.get("name") or ""
                                gk_amt = float(gk.get("display_amount") or gk.get("amount")
                                               or gk.get("own_closing") or 0)
                                gk_nature = _fin_nature_of(gk) or k_nature
                                out.append("<tr>" + _html_label("• " + gk_name, _fin_stat_of(gk),
                                                            color="#4a505a", indent=2)
                                           + _html_td(_fin_money(gk_amt), "right",
                                                      color=_fin_value_color(gk_amt, gk_nature)) + "</tr>")
                        else:
                            out.append("<tr>" + _html_label("↳ " + k_name, _fin_stat_of(k),
                                                            weight="600", indent=1)
                                       + _html_td(_fin_money(k_amt), "right",
                                                  color=_fin_value_color(k_amt, k_nature),
                                                  weight="600") + "</tr>")
                else:
                    out.append("<tr>" + _html_label(n_name, _fin_stat_of(n))
                               + _html_td(_fin_money(n_amt), "right",
                                          color=_fin_value_color(n_amt, n_nature)) + "</tr>")
            return out

        total_assets = sum(_amt(r) for r in assets_nodes)
        total_liabilities = sum(_amt(r) for r in liabilities_nodes)
        total_equity = sum(_amt(r) for r in equity_nodes)

        def _total_row(label, value, nature, heavy):
            rule = (f'border-top:3px solid {color};' if heavy
                    else f'border-top:2px solid {color};')
            return ("<tr>"
                    + _html_td(label, "left", color=color, weight="700",
                               bg="#e4ebf3", border_top=rule)
                    + _html_td(_fin_money(value), "right",
                               color=_fin_value_color(value, nature),
                               weight="700", bg="#e4ebf3", border_top=rule)
                    + "</tr>")

        left_rows = _build_side(liabilities_nodes, "Liabilities", "Cr")
        if liabilities_nodes:
            left_rows.append(_total_row("Total Liabilities", total_liabilities, "Cr", False))
        left_rows += _build_side(equity_nodes, "Equity", "Cr")
        if equity_nodes:
            left_rows.append(_total_row("Total Equity", total_equity, "Cr", False))
        left_rows.append(_total_row("Total Liabilities + Equity",
                                    total_liabilities + total_equity, "Cr", True))

        right_rows = _build_side(assets_nodes, "Assets", "Dr")
        right_rows.append(_total_row("Total Assets", total_assets, "Dr", True))

        n = max(len(left_rows), len(right_rows))
        blank = '<tr><td style="padding:5px 8px;border:1px solid #e3e8ef"></td><td style="padding:5px 8px;border:1px solid #e3e8ef"></td></tr>'
        while len(left_rows) < n:
            left_rows.append(blank)
        while len(right_rows) < n:
            right_rows.append(blank)

        combined = []
        for i in range(n):
            combined.append('<tr>' + left_rows[i].replace('</tr>', '')
                            + right_rows[i].replace('<tr>', '').replace('</tr>', '')
                            + '</tr>')

        diff = total_assets - (total_liabilities + total_equity)
        if abs(diff) > 0.01:
            balance_note = (f'<div style="font-size:10px;color:{_FIN_DR};'
                            f'font-weight:600;font-style:italic;margin-top:6px">'
                            f'&#9888; Out of balance by {_fin_money(abs(diff))}</div>')
        else:
            balance_note = (f'<div style="font-size:9.5px;color:{_FIN_NIL};'
                            f'font-style:italic;margin-top:6px">'
                            f'Balance sheet agrees: Total Assets = Total '
                            f'Liabilities + Total Equity. Cr-natured balances '
                            f'print in green, Dr-natured balances in red.</div>')

        return (
            _html_section(6, "Balance Sheet",
                          "Two-column format — parent account hierarchy")
            + f'<table style="width:100%;border-collapse:collapse;'
              f'margin-bottom:14px;font-family:Arial,Helvetica,sans-serif">'
              f'<thead><tr>'
              f'{_html_th("Liabilities & Equity", "left")}'
              f'{_html_th("Amount (₹)", "right")}'
              f'<th style="width:16px;padding:0;border:none"></th>'
              f'{_html_th("Assets", "left")}'
              f'{_html_th("Amount (₹)", "right")}'
              f'</tr></thead>'
              f'<tbody>{"".join(combined)}</tbody></table>'
            f'{balance_note}'
        )

    fin_spec = ds.new_spec(
        kind="fin-stmt", title=f"6 Statements — FY {selected_fy or ''}",
        filename=f"4Statements_FY{selected_fy}-{(selected_fy or 2026)+1}", society_id=society_id,
        letterhead=dict(_letterhead, society_name=society_name, society_address=_society_row.get("address", "")),
        blocks=ds.html_to_blocks(_build_fin_stmts_body_html()), qr_url=_fin_qr_url, qr_caption=QR_CAPTION,
        orientation="landscape", width="1000px", subject=f"6 Statements — FY {selected_fy or ''} - {society_name}")

    auth_block = html.Div([
        html.Div([
            html.Div([
                html.Img(src=qr_img, style={"width": "64px", "height": "64px", "borderRadius": "6px", "border": "1px solid #ddd"}) if qr_img else html.Div([
                    html.I(className="fas fa-qrcode", style={"fontSize": "28px", "color": "#15304f"}),
                ], style={"width": "64px", "height": "64px", "display": "flex", "alignItems": "center", "justifyContent": "center", "background": "#f8f9fa", "borderRadius": "6px", "border": "1px solid #ddd"}),
                html.Div([
                    html.Div("VERIFIED FINANCIAL STATEMENT", style={"fontSize": "10px", "fontWeight": "700", "color": "#1e7e34"}),
                    # A failed generation returns (None, error_text). Showing that
                    # error text here would present a fault as if it were a
                    # scannable code, so the payload is only named when an image
                    # was really produced.
                    html.Div(
                        f"QR Payload: {qr_payload_text}"
                        if (qr_img and qr_payload_text)
                        else "QR unavailable — verification code could not be generated",
                        style={"fontSize": "9px", "color": "#666"}),
                    html.Div(f"SHA-256 Stamp: FIN-CERT-{selected_fy or 2026}-{payload_hash}", style={"fontSize": "9px", "color": "#888", "fontFamily": "monospace"}),
                ], style={"marginLeft": "12px"}),
            ], style={"display": "flex", "alignItems": "center"}),
            html.Div([
                html.Div("For " + society_name, style={"fontSize": "11px", "fontWeight": "700", "color": "#15304f"}),
                html.Div(style={"height": "28px", "borderBottom": "1px dashed #aaa", "margin": "6px 0 4px 0", "width": "180px"}),
                html.Div("Authorised Signatory / Hon. Treasurer", style={"fontSize": "10px", "fontWeight": "600", "color": "#555"}),
                html.Div("Apex Estate Hub System Generated", style={"fontSize": "9px", "color": "#999", "fontStyle": "italic"}),
            ], style={"textAlign": "right"}),
        ], style={"display": "flex", "justifyContent": "space-between", "alignItems": "center", "marginTop": "20px", "paddingTop": "12px", "borderTop": "1px solid #e0e0e0"}),
    ])

    body = html.Div([
        no_data_banner,
        holdings_preview, deposits_preview, dep_preview, ie_preview, funds_preview, bs_preview, auth_block,
        document_store("fin-stmt", fin_spec),
    ], style={"padding": "16px"})

    return html.Div([
        header,
        body,
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
              "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})


# ════════════════════════════════════════════════════════════════════════════
# MY TRANSACTIONS CARD — member-facing Sundry Debtors passbook
# ════════════════════════════════════════════════════════════════════════════

def render_member_ledger_card(
    rows: list, total_count: int, error: str | None,
    member_label: str, color: str = "#18794e",
    page: int = 1, page_size: int = 50,
    fy_options: list[int] | None = None, selected_fy: int | None = None,
    entity_id: int | None = None
) -> html.Div:
    """
    Read-only "My Transactions" passbook (loaders.get_member_ledger) —
    every entry posted against this member's Sundry Debtors balance:
    Dr = billed, Cr = paid, with a running "amount currently owed"
    balance. member_label is the display name for the header, e.g. a
    flat number ("Flat A-101") — generic across apartment/vendor/
    security since the loader itself is role-agnostic.
    """
    header = html.Div([
        html.Div(html.I(className="fas fa-receipt",
                        style={"color": "#fff", "fontSize": "16px"}),
                 style={"width": "38px", "height": "38px", "borderRadius": "10px",
                        "background": f"linear-gradient(135deg,{color},{color}aa)",
                        "display": "flex", "alignItems": "center",
                        "justifyContent": "center", "marginRight": "12px"}),
        html.Div([
            html.Strong("My Transactions", style={"fontSize": "14px"}),
            html.Div(member_label or "", style={"fontSize": "11px", "color": "#999"}),
        ]),
    ], style={"padding": "12px 16px", "display": "flex", "alignItems": "center",
              "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"})

    if error:
        return html.Div([
            header,
            html.Div(
                dbc.Alert([html.I(className="fas fa-exclamation-triangle me-2"), error],
                          color="warning", style={"borderRadius": "10px"}),
                style={"padding": "16px"},
            ),
        ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
                  "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})

    if not rows:
        body = dbc.Alert("No transactions yet.", color="secondary",
                          style={"borderRadius": "10px"})
    else:
        head = html.Thead(html.Tr([
            html.Th("Date"), html.Th("Particulars"), html.Th("Breakdown"),
            html.Th("Billed (Dr)", className="text-end"),
            html.Th("Paid (Cr)", className="text-end"),
            html.Th("Balance Owed", className="text-end"),
        ], style={"fontSize": "11px"}))

        def _row(r):
            is_dr = r.get("entry_side") == "Dr"
            amt = float(r.get("amount") or 0)
            bal = float(r.get("running_balance") or 0)
            breakdown_str = r.get("breakdown") or ""
            
            return html.Tr([
                html.Td(str(r.get("trx_date") or ""), style={"whiteSpace": "nowrap"}),
                html.Td(r.get("acc_particulars", "")),
                html.Td(breakdown_str, style={"fontSize": "11px", "color": "#7d8ea3"}),
                html.Td(f"{amt:,.2f}" if is_dr else "",
                        className="text-end", style={"color": "#c0392b"}),
                html.Td(f"{amt:,.2f}" if not is_dr else "",
                        className="text-end", style={"color": "#17976e"}),
                html.Td(f"{bal:,.2f}", className="text-end", style={"fontWeight": "700"}),
            ], style={"fontSize": "12px"})

        body = dbc.Table(
            [head, html.Tbody([_row(r) for r in rows])],
            bordered=False, hover=True, responsive=True, size="sm",
            style={"marginTop": "4px"},
        )

    # ── Toolbar: FY Filter, Export, Pagination ──
    fy_opts = fy_options or []
    
    # Calculate final balance using the first row if available (since DESC order)
    # Wait, the SQL is ordered DESC, so rows[0] is the newest entry on the current page.
    if rows and page == 1:
        float(rows[0].get("running_balance") or 0)

    html.Div([
        html.Div([
            dbc.Select(
                id={"type": "drill-filter", "field": "financial_year"},
                options=[{"label": f"FY {y}-{y+1}", "value": str(y)} for y in fy_opts]
                        + [{"label": "All Time", "value": ""}],
                value=str(selected_fy) if selected_fy else "",
                size="sm", style={"width": "140px", "fontSize": "12px", "borderRadius": "8px"}
            ) if fy_opts else None,
            dbc.Button(
                [html.I(className="fas fa-file-excel me-1"), "Export"],
                id={"type": "btn-fy-export", "entity": "member_ledger"},
                size="sm", color="light", outline=True,
                style={"fontSize": "12px", "borderRadius": "8px", "marginLeft": "8px",
                       "border": "1px solid #dce4ec", "color": "#15304f"}
            )
        ], style={"display": "flex", "alignItems": "center"}),
        
        html.Div([
            dbc.Button(
                "Pay Now", id={"type": "profile-action", "entity": "apartment", "pk": str(entity_id) if entity_id else "", "action": "pay_dues"},
                size="sm", color="success",
                style={"fontSize": "12px", "borderRadius": "8px", "marginRight": "16px",
                       "fontWeight": "600"}
            ),
            
            dbc.ButtonGroup([
                dbc.Button(
                    html.I(className="fas fa-chevron-left"),
                    id={"type": "ledger-page-btn", "dir": "prev"},
                    disabled=(page <= 1), size="sm", outline=True, color="secondary"
                ),
                dbc.Button(
                    f"{page} / {max(1, (total_count + page_size - 1) // page_size)}",
                    disabled=True, size="sm", outline=True, color="secondary",
                    style={"fontSize": "12px", "color": "#555"}
                ),
                dbc.Button(
                    html.I(className="fas fa-chevron-right"),
                    id={"type": "ledger-page-btn", "dir": "next"},
                    disabled=(page * page_size >= total_count), size="sm", outline=True, color="secondary"
                ),
            ], size="sm")
        ], style={"display": "flex", "alignItems": "center"})
    ], style={"display": "flex", "justifyContent": "space-between", "alignItems": "center",
              "padding": "12px 16px", "borderBottom": "1px solid #f0f3f8",
              "background": "#fbfcfd"})

    return html.Div([
        header,
        html.Div(body, style={"padding": "16px"}),
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
              "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})


# ════════════════════════════════════════════════════════════════════════════
# VERIFY RECEIVABLE CARD — amount-entry form (single-row confirm)
# ════════════════════════════════════════════════════════════════════════════

def render_verify_receivable_card(
    receivable_id,
    description: str,
    residual: float,
    prefill_amount: float,
    prefill_mode: str = "cash",
    society_id=None,
) -> html.Div:
    color = "#17976e"
    return html.Div([
        html.Div(
            html.Div([
                html.Div(html.I(className="fas fa-check-double",
                                style={"color": "#fff", "fontSize": "16px"}),
                         style={"width": "38px", "height": "38px", "borderRadius": "10px",
                                "background": f"linear-gradient(135deg,{color},{color}aa)",
                                "display": "flex", "alignItems": "center",
                                "justifyContent": "center", "marginRight": "12px"}),
                html.Div([
                    html.Strong("Verify Receivable", style={"fontSize": "14px"}),
                    html.Div(description, style={"fontSize": "11px", "color": "#999"}),
                ]),
            ], style={"display": "flex", "alignItems": "center"}),
            style={"padding": "12px 16px",
                   "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
        ),
        html.Div([
            dbc.Card([
                html.Div("Outstanding", style={"fontSize": "10px", "color": "#7d8ea3",
                                                "fontWeight": "600", "textTransform": "uppercase"}),
                html.Div(f"₹{residual:,.2f}", style={"fontSize": "20px", "fontWeight": "800",
                                                      "color": "#15304f"}),
            ], body=True, style={"borderRadius": "10px", "border": "1px solid #e8edf5",
                                  "textAlign": "center", "padding": "10px", "marginBottom": "12px"}),
            dbc.Alert([
                html.I(className="fas fa-info-circle me-2"),
                ("Enter the amount actually received. Leave as-is to confirm in full — "
                "a lower amount leaves the balance outstanding as 'partial'."),
            ], color="info", style={"fontSize": "12px", "padding": "8px 14px",
                                    "borderRadius": "10px", "marginBottom": "12px"}),
            dcc.Input(id={"type": "form-field", "entity": "verify_receivable_amt", "field": "entity_id"},
                      type="hidden", value=str(receivable_id or "")),
            dbc.Row([
                dbc.Col(dbc.Label("Amount Received (₹) *",
                                  style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                        width=5, style={"paddingTop": "6px"}),
                dbc.Col(dbc.Input(
                    id={"type": "form-field", "entity": "verify_receivable_amt", "field": "amount"},
                    type="number", value=str(prefill_amount) if prefill_amount else "",
                    min=0.01, max=residual if residual else None, step=0.01,
                    style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=7),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("Payment Mode *",
                                  style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                        width=5, style={"paddingTop": "6px"}),
                dbc.Col(dcc.Dropdown(
                    id={"type": "form-field", "entity": "verify_receivable_amt", "field": "mode"},
                    options=[
                        {"label": "Cash",          "value": "cash"},
                        {"label": "Bank Transfer", "value": "bank"},
                        {"label": "UPI",           "value": "upi"},
                        {"label": "Cheque",        "value": "cheque"},
                        {"label": "Other",         "value": "other"},
                    ],
                    value=prefill_mode, clearable=False,
                    style={"fontSize": "13px"},
                ), width=7),
            ], className="mb-2"),
            dcc.Input(
                id={"type": "form-field-hidden", "entity": "verify_receivable_amt", "field": "acc_id"},
                type="hidden", value="",
            ),
            dbc.Row([
                dbc.Col(dbc.Label("Income Account *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=5, style={"paddingTop": "6px"}),
                dbc.Col(html.Div([
                    html.I(className="fas fa-hand-pointer me-2", style={"color": "#7d8ea3"}),
                    html.Span("Receivable Account", style={"flex": "1", "color": "#2a3b52", "fontWeight": "600"}),
                    html.I(className="fas fa-chevron-right", style={"color": "#c2cdda", "fontSize": "11px"}),
                ], id={"type": "drillin-trigger", "entity": "verify_receivable_amt", "field": "acc_id"}, n_clicks=0,
                style={"display": "flex", "alignItems": "center", "padding": "10px 12px", "borderRadius": "10px", "border": "1px solid #dbe3ee", "background": "#fff", "cursor": "pointer", "fontSize": "13px"}), width=7),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("Particulars", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=5, style={"paddingTop": "6px"}),
                dbc.Col(dbc.Textarea(
                    id={"type": "form-field", "entity": "verify_receivable_amt", "field": "particulars"},
                    value="", rows=2, style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=7),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("Bounce Penalty (if rejecting) ₹",
                                  style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                        width=5, style={"paddingTop": "6px"}),
                dbc.Col(dbc.Input(
                    id={"type": "form-field", "entity": "verify_receivable_amt", "field": "penalty_amount"},
                    type="number", value="", min=0, step=0.01,
                    style={"fontSize": "13px", "borderRadius": "10px"},
                    placeholder="Penalty amount",
                ), width=7),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Button(
                    [html.I(className="fas fa-times me-2"), "Reject Payment"],
                    id={"type": "form-submit", "entity": "reject_receivable_amt", "card_id": "form_verify_receivable"},
                    n_clicks=0, color="danger", className="mt-3 w-100",
                    style={"borderRadius": "12px", "fontWeight": "700"},
                ), width=6),
                dbc.Col(dbc.Button(
                    [html.I(className="fas fa-check me-2"), "Confirm Receipt"],
                    id={"type": "form-submit", "entity": "verify_receivable_amt", "card_id": "form_verify_receivable"},
                    n_clicks=0, color="success", className="mt-3 w-100",
                    style={"borderRadius": "12px", "fontWeight": "700"},
                ), width=6),
            ]),
        ], style={"padding": "16px", "flex": "1", "minWidth": "260px"}),
        render_payment_qr_widget(society_id),
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
              "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden", "display": "flex", "flexWrap": "wrap", "gap": "16px", "alignItems": "flex-start"})


# ════════════════════════════════════════════════════════════════════════════
# RE-ISSUE QR CARD — Settings tab, admin-only. Resolve an entity (manual
# role+id lookup or a pasted QR string), confirm with the society's own
# SIGNING_SECRET, and call qr_service.revoke_and_reissue. Replaces the old
# in-modal "Revoke & Reissue" button that used to live inside the Gate Pass
# QR viewer (qr-modal) — see qr_reissue_callbacks.py for the callbacks.
# ════════════════════════════════════════════════════════════════════════════

_QR_REISSUE_ROLE_OPTIONS = [
    {"label": "Apartment / Owner", "value": "APT"},
    {"label": "Vendor",            "value": "VND"},
    {"label": "Security Staff",    "value": "SEC"},
    {"label": "Accountant",        "value": "ACC"},
    {"label": "Supervisor",        "value": "SPV"},
    {"label": "Staff",             "value": "STF"},
    {"label": "Admin",             "value": "ADM"},
    {"label": "Patrol Location",   "value": "PTL"},
    {"label": "Concern",           "value": "CON"},
    {"label": "Receipt",           "value": "RPT"},
    {"label": "Expense",           "value": "EXP"},
    {"label": "Asset",             "value": "AST"},
    {"label": "NOC",               "value": "NOC"},
]


def _qr_reissue_log_rows(log_rows: list) -> list:
    rows = [
        html.Tr([
            html.Td(str(r.get("created_at") or "")[:16]),
            html.Td(r.get("role_code", "")),
            html.Td(r.get("entity_label") or f"#{r.get('entity_id')}"),
            html.Td(f"…{r.get('old_nonce_tail') or '--'} → …{r.get('new_nonce_tail') or '--'}"),
            html.Td(r.get("reason", "")),
            html.Td(r.get("actor_name") or "—"),
        ])
        for r in log_rows
    ]
    return rows or [html.Tr(html.Td("No re-issues yet.", colSpan=6, className="text-muted text-center"))]


def render_qr_reissue_card(log_rows: list) -> html.Div:
    """
    log_rows come from loaders.get_qr_reissue_log — already masked to the
    last 2 digits of each nonce (see that function's docstring); nothing
    here needs to re-mask them.
    """
    color = "#de5c52"

    entity_picker = html.Div([
        html.H6("1. Find the entity", style={"fontWeight": "700", "marginBottom": "10px"}),
        html.Div(
            "Manual lookup requires the entity's exact date of issue (visible "
            "on the printed pass / in its record) — this is what stops a "
            "role+ID guess alone from finding a real entity to revoke.",
            className="text-muted mb-2", style={"fontSize": "12px"},
        ),
        dbc.Row([
            dbc.Col(dcc.Dropdown(
                id="qr-reissue-role-select",
                options=_QR_REISSUE_ROLE_OPTIONS,
                placeholder="Role...", clearable=False,
            ), width=4),
            dbc.Col(dbc.Input(
                id="qr-reissue-entity-id-input", type="number",
                placeholder="Entity ID", min=1,
            ), width=3),
            dbc.Col(dcc.DatePickerSingle(
                id="qr-reissue-issue-date", placeholder="Date of issue",
                display_format="YYYY-MM-DD", style={"width": "100%"},
            ), width=3),
            dbc.Col(dbc.Button(
                "Look Up", id="qr-reissue-lookup-btn", n_clicks=0,
                color="secondary", style={"width": "100%"},
            ), width=2),
        ], className="g-2"),
        html.Div("— or scan/paste the entity's existing, currently-valid QR —",
                  className="text-center text-muted my-2", style={"fontSize": "12px"}),
        dbc.Row([
            dbc.Col(dbc.Textarea(
                id="qr-reissue-qr-paste",
                placeholder="Paste/scan the printed QR string, e.g. 1-APT-42-1234-abcd1234ef",
                style={"minHeight": "44px", "fontFamily": "monospace", "fontSize": "13px"},
            ), width=9),
            dbc.Col(dbc.Button(
                "Parse QR", id="qr-reissue-parse-btn", n_clicks=0,
                color="secondary", style={"width": "100%"},
            ), width=3),
        ], className="g-2"),
        html.Div(id="qr-reissue-resolved-display", className="mt-2"),
        dcc.Store(id="qr-reissue-resolved-store"),
    ], style={"padding": "16px", "borderBottom": "1px solid #eee"})

    confirm_section = html.Div([
        html.H6("2. Confirm the re-issue", style={"fontWeight": "700", "marginBottom": "10px"}),
        dbc.Row([
            dbc.Col([
                dbc.Label("Reason", style={"fontSize": "12px"}),
                dcc.Dropdown(
                    id="qr-reissue-reason",
                    options=[
                        {"label": "Lost",      "value": "lost"},
                        {"label": "Theft",     "value": "theft"},
                        {"label": "Mutilated", "value": "mutilated"},
                        {"label": "Requested", "value": "request"},
                        {"label": "Other",     "value": "other"},
                    ],
                    placeholder="Select a reason...", clearable=False,
                ),
            ], width=6),
            dbc.Col([
                dbc.Label("This society's Signing Secret", style={"fontSize": "12px"}),
                dbc.Input(id="qr-reissue-secret-input", type="password",
                          placeholder="Required to confirm"),
            ], width=6),
        ], className="g-2 mb-2"),
        dbc.Button(
            [html.I(className="fas fa-rotate me-2"), "Confirm Re-issue"],
            id="qr-reissue-confirm-btn", n_clicks=0,
            color="danger", style={"width": "100%"},
        ),
        html.Div(id="qr-reissue-result", className="mt-3"),
    ], style={"padding": "16px", "borderBottom": "1px solid #eee"})

    log_section = html.Div([
        html.H6("Recent re-issues", style={"fontWeight": "700", "marginBottom": "10px"}),
        dbc.Table(
            [
                html.Thead(html.Tr([html.Th(h) for h in
                            ["When", "Role", "Entity", "Old→New", "Reason", "By"]])),
                html.Tbody(_qr_reissue_log_rows(log_rows), id="qr-reissue-log-tbody"),
            ],
            bordered=False, hover=True, size="sm", responsive=True,
        ),
    ], style={"padding": "16px"})

    return html.Div([
        html.Div([
            html.I(className="fas fa-rotate", style={"color": "#fff", "fontSize": "16px"}),
        ], style={"width": "36px", "height": "36px", "borderRadius": "10px",
                   "background": color, "display": "flex", "alignItems": "center",
                   "justifyContent": "center", "margin": "16px"}),
        entity_picker,
        confirm_section,
        log_section,
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
              "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})


# ════════════════════════════════════════════════════════════════════════════
# PAY DUES CARD  — FIFO payment form prefilled from apartment dues
# ════════════════════════════════════════════════════════════════════════════

def render_pay_dues_card(
    entity_id,
    flat_number: str,
    owner_name: str,
    pending_dues: float,
    overdue_dues: float,
    prefill_amount: float,
    prefill_mode: str = "cash",
    prefill_particulars: str = "",
    society_id=None,
    bill_groups=None,
) -> html.Div:
    if bill_groups is None: bill_groups = []
    color = "#17976e"
    overdue_color = "#de5c52" if overdue_dues > 0 else "#17976e"

    dues_summary = dbc.Row([
        dbc.Col(dbc.Card([
            html.Div("Pending Dues", style={"fontSize": "10px", "color": "#7d8ea3",
                                            "fontWeight": "600", "textTransform": "uppercase"}),
            html.Div(f"₹{pending_dues:,.2f}", style={"fontSize": "20px", "fontWeight": "800",
                                                      "color": "#15304f"}),
        ], body=True, style={"borderRadius": "10px", "border": "1px solid #e8edf5",
                              "textAlign": "center", "padding": "10px"}), width=6),
        dbc.Col(dbc.Card([
            html.Div("Overdue Dues", style={"fontSize": "10px", "color": "#7d8ea3",
                                            "fontWeight": "600", "textTransform": "uppercase"}),
            html.Div(f"₹{overdue_dues:,.2f}", style={"fontSize": "20px", "fontWeight": "800",
                                                       "color": overdue_color}),
        ], body=True, style={"borderRadius": "10px", "border": f"1px solid {overdue_color}33",
                              "textAlign": "center", "padding": "10px"}), width=6),
    ], className="mb-3")

    fifo_tab = dbc.Tab(label="FIFO Pay", tab_id="fifo", children=[
        html.Div([
            dues_summary,
            dbc.Alert([
                html.I(className="fas fa-info-circle me-2"),
                (f"Payment applied FIFO — oldest dues first. "
                f"Excess beyond ₹{pending_dues:,.2f} credited as advance. "),
                html.Br(), html.Br(),
                html.Strong("Note: "),
                "Interest on overdue amounts is calculated on a daily pro-rata basis using a standard 30-day banking month."
            ], color="info", style={"fontSize": "12px", "padding": "8px 14px",
                                    "borderRadius": "10px", "marginBottom": "12px"}),
            # Hidden fields
            dcc.Input(id={"type": "form-field", "entity": "pay_due", "field": "entity_id"},
                      type="hidden", value=str(entity_id or "")),
            dcc.Input(id={"type": "form-field", "entity": "pay_due", "field": "role"},
                      type="hidden", value="apartment"),
            dcc.Input(id={"type": "form-entity-pk", "entity": "pay_due"},
                      type="hidden", value=str(entity_id or "")),
            # Amount
            dbc.Row([
                dbc.Col(dbc.Label("Amount (₹) *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dbc.Input(
                    id={"type": "form-field", "entity": "pay_due", "field": "amount"},
                    type="number", value=str(prefill_amount) if prefill_amount else "",
                    min=1, step=0.01, style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8),
            ], className="mb-2"),
            # Mode
            dbc.Row([
                dbc.Col(dbc.Label("Payment Mode *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dcc.Dropdown(
                    id={"type": "form-field", "entity": "pay_due", "field": "mode"},
                    options=[
                        {"label": "Cash",          "value": "cash"},
                        {"label": "Bank Transfer", "value": "bank"},
                        {"label": "UPI",           "value": "upi"},
                        {"label": "Cheque",        "value": "cheque"},
                    ],
                    value=prefill_mode, clearable=False, style={"fontSize": "13px"},
                ), width=8),
            ], className="mb-2"),
            # Particulars
            dbc.Row([
                dbc.Col(dbc.Label("Particulars", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dbc.Textarea(
                    id={"type": "form-field", "entity": "pay_due", "field": "particulars"},
                    value=prefill_particulars, rows=2, style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8),
            ], className="mb-2"),
            html.Div([
                dbc.Row([
                    dbc.Col(dbc.Label("Cheque No.",
                                      style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                            width=4, style={"paddingTop": "6px"}),
                    dbc.Col(dbc.Input(
                        id={"type": "form-field", "entity": "pay_due", "field": "cheque_no"},
                        type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                    ), width=8),
                ], className="mb-2"),
            ], id={"type": "mode-conditional-row", "entity": "pay_due", "field": "cheque_no"},
               style={} if prefill_mode == "cheque" else {"display": "none"}),
            html.Div([
                dbc.Row([
                    dbc.Col(dbc.Label("Payment Gateway ID",
                                      style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                            width=4, style={"paddingTop": "6px"}),
                    dbc.Col(dbc.Input(
                        id={"type": "form-field", "entity": "pay_due", "field": "transaction_id"},
                        type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                    ), width=8),
                ], className="mb-2"),
            ], id={"type": "mode-conditional-row", "entity": "pay_due", "field": "transaction_id"},
               style={} if prefill_mode in ("upi", "bank", "card", "crypto") else {"display": "none"}),
            dbc.Button(
                [html.I(className="fas fa-check me-2"), "Apply Payment (FIFO)"],
                id={"type": "form-submit", "entity": "pay_due", "card_id": "form_pay_dues_new"},
                n_clicks=0, color="success", className="mt-3 w-100",
                style={"borderRadius": "12px", "fontWeight": "700"},
            ),
        ], style={"paddingTop": "15px"})
    ])

    bill_group_tab = dbc.Tab(label="Bill Group Pay", tab_id="bill_group", children=[
        html.Div([
            dbc.Row([
                dbc.Col(dbc.Label("Select Bill", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4),
                dbc.Col([
                    dcc.Input(id={"type": "form-field-hidden", "entity": "pay_due_bg", "field": "bill_group_id"},
                              type="hidden", value=""),
                    html.Div([
                        html.I(className="fas fa-hand-pointer me-2", style={"color": "#7d8ea3"}),
                        html.Span("Tap to select bill…",
                                  style={"flex": "1", "color": "#9aa7b8", "fontWeight": "400"}),
                        html.I(className="fas fa-chevron-right", style={"color": "#c2cdda", "fontSize": "11px"}),
                    ], id={"type": "drillin-trigger", "entity": "pay_due_bg", "field": "bill_group_id"},
                       n_clicks=0,
                       className="form-select-trigger",
                       style={
                           "display": "flex", "alignItems": "center",
                           "padding": "10px 12px", "borderRadius": "10px",
                           "border": "1px solid #dbe3ee", "background": "#fff",
                           "cursor": "pointer", "fontSize": "13px",
                       }),
                ], width=8)
            ], className="mb-2"),
            html.Small(
                id={"type": "form-feedback", "entity": "pay_due_bg", "field": "bill_group_id"},
                className="invalid-feedback d-block",
                style={"fontSize": "11px", "marginBottom": "8px"},
            ),
            dbc.Row([
                dbc.Col(dbc.Label("Amount (₹) *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4),
                dbc.Col(dbc.Input(
                    id={"type": "form-field", "entity": "pay_due_bg", "field": "amount"},
                    type="number", min=1, step=0.01, style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8)
            ], className="mb-2"),
            html.Small(
                id={"type": "form-feedback", "entity": "pay_due_bg", "field": "amount"},
                className="invalid-feedback d-block",
                style={"fontSize": "11px", "marginBottom": "8px"},
            ),
            dbc.Row([
                dbc.Col(dbc.Label("Mode *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4),
                dbc.Col(dcc.Dropdown(
                    id={"type": "form-field", "entity": "pay_due_bg", "field": "mode"},
                    options=[
                        {"label": "Cash",          "value": "cash"},
                        {"label": "Bank Transfer", "value": "bank"},
                        {"label": "UPI",           "value": "upi"},
                        {"label": "Cheque",        "value": "cheque"},
                        {"label": "Other",         "value": "other"},
                    ], value=prefill_mode, clearable=False, style={"fontSize": "13px"},
                ), width=8),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("Reference", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dbc.Input(
                    id={"type": "form-field", "entity": "pay_due_bg", "field": "reference"},
                    type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8)
            ], className="mb-2"),
            html.Div([
                dbc.Row([
                    dbc.Col(dbc.Label("Cheque No.",
                                      style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                            width=4, style={"paddingTop": "6px"}),
                    dbc.Col(dbc.Input(
                        id={"type": "form-field", "entity": "pay_due_bg", "field": "cheque_no"},
                        type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                    ), width=8),
                ], className="mb-2"),
            ], id={"type": "mode-conditional-row", "entity": "pay_due_bg", "field": "cheque_no"},
               style={} if prefill_mode == "cheque" else {"display": "none"}),
            html.Div([
                dbc.Row([
                    dbc.Col(dbc.Label("Payment Gateway ID",
                                      style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                            width=4, style={"paddingTop": "6px"}),
                    dbc.Col(dbc.Input(
                        id={"type": "form-field", "entity": "pay_due_bg", "field": "transaction_id"},
                        type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                    ), width=8),
                ], className="mb-2"),
            ], id={"type": "mode-conditional-row", "entity": "pay_due_bg", "field": "transaction_id"},
               style={} if prefill_mode in ("upi", "bank", "card", "crypto") else {"display": "none"}),
            
            dcc.Input(id={"type": "form-field", "entity": "pay_due_bg", "field": "role"}, type="hidden", value="apartment"),
            dcc.Input(id={"type": "form-field", "entity": "pay_due_bg", "field": "entity_id"}, type="hidden", value=str(entity_id or "")),
            
            dbc.Button(
                [html.I(className="fas fa-check me-2"), "Report Payment (Bill Group)"],
                id={"type": "form-submit", "entity": "pay_due_bg", "card_id": "form_pay_dues_new"},
                n_clicks=0, color="success", className="mt-3 w-100",
                style={"borderRadius": "12px", "fontWeight": "700"},
            ),
        ], style={"paddingTop": "15px"})
    ])

    selective_tab = dbc.Tab(label="Selective Pay", tab_id="selective", children=[
        html.Div([
            dbc.Row([
                dbc.Col(dbc.Label("Receivable IDs (Comma sep)", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4),
                dbc.Col(dbc.Input(
                    id={"type": "form-field", "entity": "pay_due_selective", "field": "receivable_ids"},
                    type="text", placeholder="e.g. 101,102", style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8)
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("Amount (₹) *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4),
                dbc.Col(dbc.Input(
                    id={"type": "form-field", "entity": "pay_due_selective", "field": "amount"},
                    type="number", min=1, step=0.01, style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8)
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("Mode *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4),
                dbc.Col(dcc.Dropdown(
                    id={"type": "form-field", "entity": "pay_due_selective", "field": "mode"},
                    options=[
                        {"label": "Cash",          "value": "cash"},
                        {"label": "Bank Transfer", "value": "bank"},
                        {"label": "UPI",           "value": "upi"},
                        {"label": "Cheque",        "value": "cheque"},
                        {"label": "Other",         "value": "other"},
                    ], value=prefill_mode, clearable=False, style={"fontSize": "13px"},
                ), width=8),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("Reference", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dbc.Input(
                    id={"type": "form-field", "entity": "pay_due_selective", "field": "reference"},
                    type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8)
            ], className="mb-2"),
            html.Div([
                dbc.Row([
                    dbc.Col(dbc.Label("Cheque No.",
                                      style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                            width=4, style={"paddingTop": "6px"}),
                    dbc.Col(dbc.Input(
                        id={"type": "form-field", "entity": "pay_due_selective", "field": "cheque_no"},
                        type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                    ), width=8),
                ], className="mb-2"),
            ], id={"type": "mode-conditional-row", "entity": "pay_due_selective", "field": "cheque_no"},
               style={} if prefill_mode == "cheque" else {"display": "none"}),
            html.Div([
                dbc.Row([
                    dbc.Col(dbc.Label("Payment Gateway ID",
                                      style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                            width=4, style={"paddingTop": "6px"}),
                    dbc.Col(dbc.Input(
                        id={"type": "form-field", "entity": "pay_due_selective", "field": "transaction_id"},
                        type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                    ), width=8),
                ], className="mb-2"),
            ], id={"type": "mode-conditional-row", "entity": "pay_due_selective", "field": "transaction_id"},
               style={} if prefill_mode in ("upi", "bank", "card", "crypto") else {"display": "none"}),
            
            dcc.Input(id={"type": "form-field", "entity": "pay_due_selective", "field": "role"}, type="hidden", value="apartment"),
            dcc.Input(id={"type": "form-field", "entity": "pay_due_selective", "field": "entity_id"}, type="hidden", value=str(entity_id or "")),
            
            dbc.Button(
                [html.I(className="fas fa-check me-2"), "Apply Payment (Selective)"],
                id={"type": "form-submit", "entity": "pay_due_selective", "card_id": "form_pay_dues_new"},
                n_clicks=0, color="success", className="mt-3 w-100",
                style={"borderRadius": "12px", "fontWeight": "700"},
            ),
        ], style={"paddingTop": "15px"})
    ])

    return html.Div([
        html.Div(
            html.Div([
                html.Div(html.I(className="fas fa-rupee-sign", style={"color": "#fff", "fontSize": "16px"}),
                         style={"width": "38px", "height": "38px", "borderRadius": "10px",
                                "background": f"linear-gradient(135deg,{color},{color}aa)",
                                "display": "flex", "alignItems": "center",
                                "justifyContent": "center", "marginRight": "12px"}),
                html.Div([
                    html.Strong("Pay Dues", style={"fontSize": "14px"}),
                    html.Div(f"Flat {flat_number}" + (f" — {owner_name}" if owner_name else ""),
                             style={"fontSize": "11px", "color": "#999"}),
                ]),
            ], style={"display": "flex", "alignItems": "center"}),
            style={"padding": "12px 16px", "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
        ),
        html.Div([
            html.Div([
                dbc.Tabs([fifo_tab, bill_group_tab, selective_tab], active_tab="fifo", style={"borderBottom": f"2px solid {color}33"}),
            ], style={"flex": "1", "minWidth": "260px"}),
            render_payment_qr_widget(society_id),
        ], style={"padding": "16px", "display": "flex", "flexWrap": "wrap", "gap": "16px", "alignItems": "flex-start"}),
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22", "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})



# ════════════════════════════════════════════════════════════════════════════
# VENDOR PASS CARD — Sell Pass (admin) / Buy Pass (vendor)
# ════════════════════════════════════════════════════════════════════════════

def render_vendor_pass_card(
    user_id,
    vendor_name: str,
    service_type: str,
    pass_expiry,
    active_passes: int,
    rates: dict,           # {"1day": float, "7day": float, "1mth": float}
    society_id=None,
    prefill_mode: str = "cash",
    caller_role: str = "admin",   # "admin" → Sell Pass, "vendor" → Buy Pass
) -> html.Div:
    """
    Dedicated form card for Sell Vendor Pass (admin) / Buy Vendor Pass (vendor).
 
    entity name on all IDs = "vendor_pass" — matches _resolve_entity_singular guard
    and _save_entity("vendor_pass") → _save_vendor_pass() routing.
 
    Pass flow recorded in DB:
      vendor_passes  → one row per pass (society_id, user_id, pass_type, valid_until)
      receipts       → status='confirmed' (immediate) — acc_id = ven_pass_acc_id
      transactions   → source_table='receipts', source_id=receipt.id
    """
    import dash_bootstrap_components as dbc
    from dash import dcc, html
  
    color        = "#17976e"
    action_label = "Sell Pass" if caller_role in ("admin", "master") else "Buy Pass"
    entity_name  = "vendor_pass"   # MUST match _resolve_entity_singular guard
 
    # ── Pass status banner ────────────────────────────────────────────────
    if active_passes and int(active_passes) > 0:
        expiry_str = (
            pass_expiry.strftime("%d %b %Y")
            if hasattr(pass_expiry, "strftime")
            else str(pass_expiry or "")
        )
        banner = dbc.Alert([
            html.I(className="fas fa-id-card me-2"),
            f"Active pass — valid until {expiry_str}. Selling a new pass extends validity.",
        ], color="success", style={"fontSize": "12px", "borderRadius": "10px",
                                    "padding": "8px 14px", "marginBottom": "12px"})
    else:
        banner = dbc.Alert([
            html.I(className="fas fa-exclamation-triangle me-2"),
            "No active pass — this vendor will be denied at the gate.",
        ], color="warning", style={"fontSize": "12px", "borderRadius": "10px",
                                    "padding": "8px 14px", "marginBottom": "12px"})
 
    # ── Rate summary cards (clickable) ───────────────────────────────────
    rate_items = [("1day", "1-Day"), ("7day", "7-Day"), ("1mth", "Monthly"), ("free_1mth", "Free (1 Month)")]
    rate_cols  = []
    for pt, label in rate_items:
        rate = rates.get(pt, 0)
        if pt == "free_1mth":
            rate_display = "FREE"
            rate_color = "#17976e"
        else:
            rate_display = f"₹{float(rate):,.0f}" if rate else "—"
            rate_color = "#15304f" if rate else "#bbb"
        rate_cols.append(dbc.Col(
            html.Button([
                html.Div(f"{label} Pass",
                         style={"fontSize": "10px", "color": "#7d8ea3",
                                "fontWeight": "600", "textTransform": "uppercase",
                                "marginBottom": "4px"}),
                html.Div(
                    rate_display,
                    style={"fontSize": "20px", "fontWeight": "800",
                           "color": rate_color},
                ),
            ],
            id={"type": "pass-type-card", "entity": "vendor_pass", "field": "pass_type", "value": pt},
            n_clicks=0,
            style={
                "width": "100%", "height": "100%", "minHeight": "80px",
                "border": "2px solid #e8edf5",
                "borderRadius": "10px",
                "background": "white",
                "textAlign": "center",
                "padding": "10px",
                "cursor": "pointer",
                "display": "flex",
                "flexDirection": "column",
                "justifyContent": "center",
                "alignItems": "center",
            },
        ), width=3))
  
    # ── Pass type dropdown — shows rate inline ────────────────────────────
    pass_options = []
    for pt, label in rate_items:
        rate = rates.get(pt, 0)
        if pt == "free_1mth":
            rate_str = "  FREE"
        else:
            rate_str = f"  ₹{float(rate):,.0f}" if rate else "  (rate not set)"
        pass_options.append({"label": f"{label} Pass  {rate_str}", "value": pt})
 
    return html.Div([
        html.Div(
            html.Div([
                html.Div(
                    html.I(className="fas fa-id-card",
                           style={"color": "#fff", "fontSize": "16px"}),
                    style={"width": "38px", "height": "38px", "borderRadius": "10px",
                           "background": f"linear-gradient(135deg,{color},{color}aa)",
                           "display": "flex", "alignItems": "center",
                           "justifyContent": "center", "marginRight": "12px"},
                ),
                html.Div([
                    html.Strong(f"{action_label} — {vendor_name}",
                                style={"fontSize": "14px"}),
                    html.Div(service_type or "",
                             style={"fontSize": "11px", "color": "#999"}),
                ]),
            ], style={"display": "flex", "alignItems": "center"}),
            style={"padding": "12px 16px",
                   "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
        ),
        html.Div([
          html.Div([
            banner,
            dbc.Row(rate_cols, className="g-3"),
 
            dcc.Input(
                id={"type": "form-field", "entity": entity_name, "field": "pass_type"},
                type="hidden", value="",
            ),
            dcc.Input(
                id={"type": "form-field-hidden", "entity": entity_name, "field": "acc_id"},
                type="hidden", value="4230", #SocC
            ),
            dbc.Row([
                dbc.Col(dbc.Label("Income Account *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(html.Div([
                    html.I(className="fas fa-hand-pointer me-2", style={"color": "#7d8ea3"}),
                    html.Span("Society Charge", style={"flex": "1", "color": "#2a3b52", "fontWeight": "600"}),
                    html.I(className="fas fa-chevron-right", style={"color": "#c2cdda", "fontSize": "11px"}),
                ], id={"type": "drillin-trigger", "entity": entity_name, "field": "acc_id"}, n_clicks=0,
                style={"display": "flex", "alignItems": "center", "padding": "10px 12px", "borderRadius": "10px", "border": "1px solid #dbe3ee", "background": "#fff", "cursor": "pointer", "fontSize": "13px"}), width=8),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("Particulars", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dbc.Textarea(
                    id={"type": "form-field", "entity": entity_name, "field": "particulars"},
                    value="", rows=2, style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8),
            ], className="mb-2"),
            # Mode
            dbc.Row([
                dbc.Col(dbc.Label("Payment Mode *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dcc.Dropdown(
                    id={"type": "form-field", "entity": entity_name, "field": "mode"},
                    options=[
                        {"label": "Cash",          "value": "cash"},
                        {"label": "Bank Transfer", "value": "bank"},
                        {"label": "UPI",           "value": "upi"},
                        {"label": "Cheque",        "value": "cheque"},
                        {"label": "Other",         "value": "other"},
                    ],
                    value=prefill_mode, clearable=False, style={"fontSize": "13px"},
                ), width=8),
            ], className="mb-2"),
            html.Div([
                dbc.Row([
                    dbc.Col(dbc.Label("Cheque No.",
                                      style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                            width=4, style={"paddingTop": "6px"}),
                    dbc.Col(dbc.Input(
                        id={"type": "form-field", "entity": entity_name, "field": "cheque_no"},
                        type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                    ), width=8),
                ], className="mb-2"),
            ], id={"type": "mode-conditional-row", "entity": entity_name, "field": "cheque_no"},
               style={} if prefill_mode == "cheque" else {"display": "none"}),
            html.Div([
                dbc.Row([
                    dbc.Col(dbc.Label("Payment Gateway ID",
                                      style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                            width=4, style={"paddingTop": "6px"}),
                    dbc.Col(dbc.Input(
                        id={"type": "form-field", "entity": entity_name, "field": "transaction_id"},
                        type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                    ), width=8),
                ], className="mb-2"),
            ], id={"type": "mode-conditional-row", "entity": entity_name, "field": "transaction_id"},
               style={} if prefill_mode in ("upi", "bank", "card", "crypto") else {"display": "none"}),
            # ── Submit ────────────────────────────────────────────────────
            dbc.Button(
                [html.I(className="fas fa-id-card me-2"), action_label],
                id={"type": "form-submit", "entity": entity_name,
                    "card_id": "form_vendor_pass_new"},
                n_clicks=0, color="success", className="mt-3 w-100",
                style={"borderRadius": "12px", "fontWeight": "700"},
            ),
 
            # ── Pass recording info box ───────────────────────────────────
            html.Hr(style={"margin": "16px 0 10px", "opacity": "0.15"}),
            html.Div([
                html.I(className="fas fa-info-circle me-2",
                       style={"color": "#7d8ea3", "fontSize": "11px"}),
                html.Span(
                    "On submit: vendor_passes row created → receipt confirmed → "
                    "transaction posted to cashbook.",
                    style={"fontSize": "10px", "color": "#aaa"},
                ),
            ]),
          ], style={"flex": "1", "minWidth": "260px"}),
          render_payment_qr_widget(society_id),
        ], style={"padding": "16px", "display": "flex", "flexWrap": "wrap",
                  "gap": "16px", "alignItems": "flex-start"}),
    ], style={
        "borderRadius": "16px",
        "border":       f"1px solid {color}22",
        "boxShadow":    f"0 10px 30px {color}18",
        "overflow":     "hidden",
    })
 

# ════════════════════════════════════════════════════════════════════════════
# ASSET DISPOSE CARD — Sell / Dispose Asset
# ════════════════════════════════════════════════════════════════════════════

def render_asset_dispose_card(asset: dict, society_id=None) -> html.Div:
    """
    Dedicated form card for Sell / Dispose Asset (admin only).

    entity name on all IDs = "asset_dispose" — matches _resolve_entity_singular
    guard and _save_entity("asset_dispose") → _save_asset_dispose() routing.

    Asset disposal flow recorded in DB:
      assets      → marked disposed=TRUE
      receipts    → sale proceeds receipt (confirmed)
      transactions → double-entry (Dr cash/bank, Cr asset class, gain/loss)
    """
    from datetime import date as _date

    import dash_bootstrap_components as dbc
    from dash import dcc, html

    color        = "#de5c52"
    asset_id     = asset.get("id", "")
    asset_name   = asset.get("asset_name", "—")
    asset_sno    = asset.get("asset_SNo", "—")
    purchase_val = float(asset.get("purchase_value") or 0)
    sale_value   = asset.get("sale_value") or ""
    sale_date    = asset.get("disposed_at") or _date.today().isoformat()  # noqa: DTZ011
    mode         = asset.get("mode", "cash") or "cash"
    particulars  = asset.get("particulars") or ""
    acc_id       = asset.get("acc_id") or ""
    acc_name     = asset.get("acc_name") or "Tap to select…"
    acc_color    = "#2a3b52" if acc_id else "#9aa7b8"

    _date.today().isoformat()  # noqa: DTZ011

    return dbc.Card([
        dbc.CardHeader(
            html.Div([
                html.Div(html.I(className="fas fa-sign-out-alt",
                                style={"color": "#fff", "fontSize": "16px"}),
                         style={"width": "38px", "height": "38px", "borderRadius": "10px",
                                "background": f"linear-gradient(135deg,{color},{color}aa)",
                                "display": "flex", "alignItems": "center",
                                "justifyContent": "center", "marginRight": "12px"}),
                html.Div([
                    html.Strong("Sell / Dispose Asset", style={"fontSize": "14px"}),
                    html.Div(f"{asset_name} (S/N: {asset_sno})",
                             style={"fontSize": "11px", "color": "#999"}),
                ]),
            ], style={"display": "flex", "alignItems": "center"}),
            style={"padding": "12px 16px",
                   "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
        ),
        dbc.CardBody([
            html.Div([
                html.Small("Asset", style={"color": "#7d8ea3", "fontWeight": "600"}),
                html.Span(f"{asset_name} (S/N: {asset_sno})", style={"fontWeight": "500"}),
            ], className="mb-2", style={"fontSize": "12px"}),
            html.Div([
                html.Small("Purchase Value", style={"color": "#7d8ea3", "fontWeight": "600"}),
                html.Span(f"₹{purchase_val:,.2f}", style={"fontWeight": "500"}),
            ], className="mb-3", style={"fontSize": "12px"}),
            dcc.Input(id={"type": "form-field-hidden", "entity": "asset_dispose", "field": "asset_id"},
                      type="hidden", value=str(asset_id)),
            dcc.Input(id={"type": "form-field-hidden", "entity": "asset_dispose", "field": "role"},
                      type="hidden", value="assets"),
            dcc.Input(id={"type": "form-field-hidden", "entity": "asset_dispose", "field": "acc_id"},
                      type="hidden", value=str(acc_id)),
            dbc.Row([
                dbc.Col(dbc.Label("Income Account *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(html.Div([
                    html.I(className="fas fa-hand-pointer me-2", style={"color": "#7d8ea3"}),
                    html.Span(acc_name, style={"flex": "1", "color": acc_color, "fontWeight": "400" if not acc_id else "600"}),
                    html.I(className="fas fa-chevron-right", style={"color": "#c2cdda", "fontSize": "11px"}),
                ], id={"type": "drillin-trigger", "entity": "asset_dispose", "field": "acc_id"}, n_clicks=0,
                style={"display": "flex", "alignItems": "center", "padding": "10px 12px", "borderRadius": "10px", "border": "1px solid #dbe3ee", "background": "#fff", "cursor": "pointer", "fontSize": "13px"}), width=8),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("Sale Value (₹) *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dcc.Input(
                    id={"type": "form-field", "entity": "asset_dispose", "field": "sale_value"},
                    type="number", value=sale_value, min=0.01, step=0.01,
                    required=True, style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("TDS Deducted (₹)", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dcc.Input(
                    id={"type": "form-field", "entity": "asset_dispose", "field": "tds_amount"},
                    type="number", value="", min=0, step=0.01,
                    style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("Sale Date *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dcc.Input(
                    id={"type": "form-field", "entity": "asset_dispose", "field": "sale_date"},
                    type="text", value=sale_date, placeholder="YYYY-MM-DD",
                    style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("Mode *", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dcc.Dropdown(
                    id={"type": "form-field", "entity": "asset_dispose", "field": "mode"},
                    options=[
                        {"label": "Cash", "value": "cash"},
                        {"label": "Bank Transfer", "value": "bank"},
                        {"label": "UPI", "value": "upi"},
                        {"label": "Cheque", "value": "cheque"},
                        {"label": "Card", "value": "card"},
                    ],
                    value=mode, clearable=False, style={"fontSize": "13px"},
                ), width=8),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col(dbc.Label("Particulars", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dbc.Textarea(
                    id={"type": "form-field", "entity": "asset_dispose", "field": "particulars"},
                    value=particulars, rows=2, style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8),
            ], className="mb-2"),
            html.Div([
                dbc.Row([
                    dbc.Col(dbc.Label("Cheque No.",
                                      style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                            width=4, style={"paddingTop": "6px"}),
                    dbc.Col(dbc.Input(
                        id={"type": "form-field", "entity": "asset_dispose", "field": "cheque_no"},
                        type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                    ), width=8),
                ], className="mb-2"),
            ], id={"type": "mode-conditional-row", "entity": "asset_dispose", "field": "cheque_no"},
               style={} if mode == "cheque" else {"display": "none"}),
            html.Div([
                dbc.Row([
                    dbc.Col(dbc.Label("Payment Gateway ID",
                                      style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                            width=4, style={"paddingTop": "6px"}),
                    dbc.Col(dbc.Input(
                        id={"type": "form-field", "entity": "asset_dispose", "field": "transaction_id"},
                        type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                    ), width=8),
                ], className="mb-2"),
            ], id={"type": "mode-conditional-row", "entity": "asset_dispose", "field": "transaction_id"},
               style={} if mode in ("upi", "bank", "card", "crypto") else {"display": "none"}),
            dbc.Button(
                [html.I(className="fas fa-check me-2"), "Confirm Sale & Generate Receipt"],
                id={"type": "form-submit", "entity": "asset_dispose", "card_id": "form_asset_dispose_new"},
                n_clicks=0, color="danger", className="mt-3 w-100",
                style={"borderRadius": "12px", "fontWeight": "700"},
            ),
        ], style={"padding": "16px", "flex": "1", "minWidth": "260px"}),
        render_payment_qr_widget(society_id),
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
              "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden", "display": "flex", "flexWrap": "wrap", "gap": "16px", "alignItems": "flex-start"})


# ════════════════════════════════════════════════════════════════════════════
# EVENT TICKET CARD  — Sell Tickets (admin) / Buy Tickets (apartment)
# ════════════════════════════════════════════════════════════════════════════

def _qty_stepper_row(entity_name: str, field_id: str, label: str, initial: int, min_val: int = 0):
    """
    Touch-friendly '−  [qty]  +' quantity control (Tweak 2, 2026-08) —
    replaces a bare dbc.Input(type='number') for Adult/Child Qty. Buttons
    use the {"type":"qty-step","entity","field","dir"} id shape driven by
    qty_stepper_callbacks.py's generic clientside callback, so this same
    row shape is reusable for any other numeric field, not just event
    tickets.
    """
    import dash_bootstrap_components as dbc
    btn_style = {
        "width": "34px", "height": "34px", "padding": "0",
        "borderRadius": "8px", "fontWeight": "700", "fontSize": "16px",
        "lineHeight": "1",
        "backgroundColor": "#ADD8E6", "color": "#15304f", "borderColor": "#ADD8E6", "border": "none",
    }
    return dbc.Row([
        dbc.Col(dbc.Label(label, style={"fontSize": "12px", "fontWeight": "500",
                                         "color": "#555"}),
                width=4, style={"paddingTop": "6px"}),
        dbc.Col(html.Div([
            dbc.Button("−", id={"type": "qty-step", "entity": entity_name,
                                 "field": field_id, "dir": "down"},
                       n_clicks=0, size="sm",
                       style=btn_style),
            dbc.Input(
                id={"type": "form-field", "entity": entity_name, "field": field_id},
                type="number", value=str(initial), min=min_val, step=1,
                style={"fontSize": "13px", "borderRadius": "10px",
                       "textAlign": "center", "width": "56px",
                       "margin": "0 6px"},
            ),
            dbc.Button("+", id={"type": "qty-step", "entity": entity_name,
                                 "field": field_id, "dir": "up"},
                       n_clicks=0, size="sm",
                       style=btn_style),
        ], style={"display": "flex", "alignItems": "center"}), width=8),
    ], className="mb-2")


def render_event_ticket_card(
    event_id,
    event_title: str,
    event_date,
    ticket_name: str = "",
    ticket_name2: str = "",
    ticket_price: float = 0.0,
    ticket_price2: float = 0.0,
    society_id=None,
    apt_user_id=None,
    flat_number: str = "",
    owner_name: str = "",
    buyer_label: str = "",
    open_to: str = "all",
    prefill_mode: str = "cash",
    caller_role: str = "admin",   # "admin" -> Sell Tickets, "apartment"/"vendor"/"security" -> Buy Tickets
) -> html.Div:
    """
    Dedicated form card for Sell Event Ticket (admin) / Buy Event Ticket
    (apartment/vendor/security) -- mirrors render_vendor_pass_card's
    Sell/Buy Pass shape.

    entity name on all IDs = "event_ticket" -- matches _resolve_entity_singular
    guard and _save_entity("event_ticket") -> _save_event_ticket() routing.

    Ticket flow recorded in DB:
      event_tickets  -> one row per purchase (society_id, event_id, user_id, quantity_adult, quantity_child, amount)
      receipts       -> status='confirmed' (immediate) -- acc_id = events.account_id
      transactions   -> source_table='receipts', source_id=receipt.id

    2026-08: buyer side generalized from apartment-only to
    apartment/vendor/security (gated per-event by events.open_to --
    enforced in fn_sell_event_ticket, not here). `flat_number`/`owner_name`
    stay as the apartment-specific display fields; `buyer_label` is the
    generic one-line identity string used for vendor/security instead.

    2026-08 Tweak 1: admin's buyer field is now the entity_id/role
    drill-in (DRILLIN_CONFIG[("event_tickets","entity_id")]) instead of a
    flat apartment-only dropdown — which roles it offers is narrowed to
    this event's own open_to at the moment the picker is opened (see
    drillin_callbacks.py's drillin_navigate special-case), not computed
    here; `open_to` is only used below for the small caption under the
    picker button.
    """
    import dash_bootstrap_components as dbc
    from dash import dcc, html

    color        = "#c8781f"
    is_admin     = caller_role in ("admin", "master")
    action_label = "Sell Tickets" if is_admin else "Buy Tickets"
    entity_name  = "event_ticket"   # MUST match _resolve_entity_singular guard

    date_str = (
        event_date.strftime("%d %b %Y")
        if hasattr(event_date, "strftime")
        else str(event_date or "")
    )
    price_display = f"{float(ticket_price or 0):,.2f}"
    price_display2 = f"{float(ticket_price2 or 0):,.2f}"

    if ticket_price2 and float(ticket_price2 or 0) > 0:
        price_line = (
            f"{date_str} — {ticket_name}: Rs.{price_display}, "
            f"{ticket_name2}: Rs.{price_display2} per ticket"
        )
    elif ticket_price and float(ticket_price or 0) > 0:
        price_line = f"{date_str} — Rs.{price_display} ({ticket_name}) per ticket"
    else:
        price_line = f"{date_str} — Free entry, no payment required"

    banner = dbc.Alert([
        html.I(className="fas fa-ticket-alt me-2"),
        price_line,
    ], color="info", style={"fontSize": "12px", "borderRadius": "10px",
                             "padding": "8px 14px", "marginBottom": "12px"})

    _OPEN_TO_CAPTIONS = {
        "all": "Open to all society members (incl. visitors)",
        "resident_only": "Open to residents only (owners, family, tenants)",
        "resident_and_staff": "Open to residents and staff (accountant, auditor, CA, adviser, security)",
    }

    # -- Buyer field: admin drills in to any eligible apartment/vendor/
    #    security (Tweak 1); apartment/vendor/security see their own
    #    identity --
    if is_admin:
        buyer_field = html.Div([
            dcc.Input(
                id={"type": "form-field-hidden", "entity": entity_name, "field": "entity_id"},
                type="hidden", value="",
            ),
            dcc.Input(
                id={"type": "form-field-hidden", "entity": entity_name, "field": "role"},
                type="hidden", value="",
            ),
            dbc.Label("Buyer *", style={"fontSize": "12px", "fontWeight": "500",
                                         "color": "#555", "marginBottom": "4px",
                                         "display": "block"}),
            html.Div([
                html.I(className="fas fa-hand-pointer me-2", style={"color": "#7d8ea3"}),
                html.Span("Tap to select…", style={"flex": "1", "color": "#9aa7b8"}),
                html.I(className="fas fa-chevron-right",
                       style={"color": "#c2cdda", "fontSize": "11px"}),
            ], id={"type": "drillin-trigger", "entity": entity_name, "field": "entity_id"},
               n_clicks=0,
               style={
                   "display": "flex", "alignItems": "center",
                   "padding": "10px 12px", "borderRadius": "10px",
                   "border": "1px solid #dbe3ee", "background": "#fff",
                   "cursor": "pointer", "fontSize": "13px",
               }),
            html.Small(_OPEN_TO_CAPTIONS.get(open_to, _OPEN_TO_CAPTIONS["all"]),
                       style={"color": "#9aa7b8", "fontSize": "10px",
                              "marginTop": "4px", "display": "block"}),
        ], style={"marginBottom": "10px"})
        pk_for_wrap = str(event_id)
    else:
        own_label = f"Flat {flat_number} — {owner_name}" if caller_role == "apartment" else buyer_label
        buyer_field = html.Div([
            dcc.Input(
                # NOTE: _save_event_ticket() never reads "role" — fn_sell_
                # event_ticket resolves the buyer's actual role server-side
                # from p_user_id via the users table. This is display-only.
                id={"type": "form-field", "entity": entity_name, "field": "role"},
                type="hidden", value=caller_role,
            ),
            html.Div(own_label, style={"fontSize": "13px", "fontWeight": "600",
                                        "color": "#15304f", "marginBottom": "10px"}),
        ])
        pk_for_wrap = str(apt_user_id or event_id)

    return html.Div([
        html.Div(
            html.Div([
                html.Div(
                    html.I(className="fas fa-ticket-alt",
                           style={"color": "#fff", "fontSize": "16px"}),
                    style={"width": "38px", "height": "38px", "borderRadius": "10px",
                           "background": f"linear-gradient(135deg,{color},{color}aa)",
                           "display": "flex", "alignItems": "center",
                           "justifyContent": "center", "marginRight": "12px"},
                ),
                html.Div([
                    html.Strong(f"{action_label} — {event_title}",
                                style={"fontSize": "14px"}),
                    html.Div(date_str, style={"fontSize": "11px", "color": "#999"}),
                ]),
            ], style={"display": "flex", "alignItems": "center"}),
            style={"padding": "12px 16px",
                   "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
        ),
        html.Div([
          html.Div([
            banner,

            # -- Hidden identity fields --------------------------------------
            dcc.Input(
                id={"type": "form-field", "entity": entity_name, "field": "event_id"},
                type="hidden", value=str(event_id or ""),
            ),
            dcc.Input(
                id={"type": "form-entity-pk", "entity": entity_name},
                type="hidden", value=pk_for_wrap,
            ),
            # buyer's own user id -- hidden when buying for themselves.
            # Admin's equivalent (entity_id/role) comes from the drill-in's
            # own hidden fields, rendered inside buyer_field above.
            (dcc.Input(
                id={"type": "form-field", "entity": entity_name, "field": "apt_user_id"},
                type="hidden", value=str(apt_user_id or ""),
            ) if not is_admin else None),

            buyer_field,

            # -- Quantity (Adult / Child split) --
            _qty_stepper_row(entity_name, "quantity_adult", "Adult Qty *", 1, min_val=0),
            html.Div(
                _qty_stepper_row(entity_name, "quantity_child", "Child Qty", 0, min_val=0),
                style={"display": "block"} if ticket_price2 and float(ticket_price2 or 0) > 0 else {"display": "none"}
            ),
            dcc.Store(
                id={"type": "event-ticket-prices", "entity": entity_name},
                data={"p1": float(ticket_price or 0), "p2": float(ticket_price2 or 0)}
            ),
            dbc.Row([
                dbc.Col(dbc.Label("Total Amount", style={"fontSize": "12px", "fontWeight": "600", "color": "#15304f"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(html.Div(f"Rs. {float(ticket_price or 0):,.2f}", id={"type": "event-ticket-total-amt", "entity": entity_name}, style={"fontSize": "14px", "fontWeight": "bold", "paddingTop": "4px", "color": "#c8781f"}), width=8),
            ], className="mb-2"),

            # -- Payment mode ---------------------------------------------------
            dbc.Row([
                dbc.Col(dbc.Label("Payment Mode *",
                                  style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                        width=4, style={"paddingTop": "6px"}),
                dbc.Col(dcc.Dropdown(
                    id={"type": "form-field", "entity": entity_name, "field": "mode"},
                    options=[
                        {"label": "Cash",          "value": "cash"},
                        {"label": "UPI",           "value": "upi"},
                        {"label": "Bank Transfer", "value": "bank"},
                        {"label": "Cheque",        "value": "cheque"},
                    ],
                    value=prefill_mode,
                    clearable=False,
                    style={"fontSize": "13px"},
                ), width=8),
            ], className="mb-2"),

            dbc.Row([
                dbc.Col(dbc.Label("Particulars", style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=4, style={"paddingTop": "6px"}),
                dbc.Col(dbc.Textarea(
                    id={"type": "form-field", "entity": entity_name, "field": "particulars"},
                    value="", rows=2, style={"fontSize": "13px", "borderRadius": "10px"},
                ), width=8),
            ], className="mb-2"),
            # -- Tweak 3 (2026-08): Cash -> neither field. Cheque -> Cheque
            #    No. only. Anything else (UPI/Bank/Card) -> Payment Gateway
            #    ID only. Reuses the SAME generic mode-conditional-row /
            #    MATCH clientside callback (mode_conditional_callbacks.py)
            #    that already drives Receipts/Expenses — this card just
            #    needed to wrap these two rows with the same id shape
            #    (entity="event_ticket") to plug in automatically; the
            #    bespoke "et-noncash-wrap" toggle this replaced showed both
            #    fields together for every non-cash mode instead of
            #    splitting them, and is now removed (see qr_callbacks.py).
            html.Div([
                dbc.Row([
                    dbc.Col(dbc.Label("Cheque No.",
                                      style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                            width=4, style={"paddingTop": "6px"}),
                    dbc.Col(dbc.Input(
                        id={"type": "form-field", "entity": entity_name, "field": "cheque_no"},
                        type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                    ), width=8),
                ], className="mb-2"),
            ], id={"type": "mode-conditional-row", "entity": entity_name, "field": "cheque_no"},
               style={} if prefill_mode == "cheque" else {"display": "none"}),
            html.Div([
                dbc.Row([
                    dbc.Col(dbc.Label("Payment Gateway ID",
                                      style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}),
                            width=4, style={"paddingTop": "6px"}),
                    dbc.Col(dbc.Input(
                        id={"type": "form-field", "entity": entity_name, "field": "transaction_id"},
                        type="text", style={"fontSize": "13px", "borderRadius": "10px"},
                    ), width=8),
                ], className="mb-2"),
            ], id={"type": "mode-conditional-row", "entity": entity_name, "field": "transaction_id"},
               style={} if prefill_mode in ("upi", "bank", "card", "crypto") else {"display": "none"}),
            # -- Submit -----------------------------------------------------------
            dbc.Button(
                [html.I(className="fas fa-ticket-alt me-2"), action_label],
                id={"type": "form-submit", "entity": entity_name,
                    "card_id": "form_event_ticket_new"},
                n_clicks=0, color="success", className="mt-3 w-100",
                style={"borderRadius": "12px", "fontWeight": "700"},
            ),

            html.Hr(style={"margin": "16px 0 10px", "opacity": "0.15"}),
            html.Div([
                html.I(className="fas fa-info-circle me-2",
                       style={"color": "#7d8ea3", "fontSize": "11px"}),
                html.Span(
                    "On submit: event_tickets row created — receipt confirmed — "
                    "transaction posted to cashbook.",
                    style={"fontSize": "10px", "color": "#aaa"},
                ),
            ]),
          ], style={"flex": "1", "minWidth": "260px"}),
          render_payment_qr_widget(society_id),
        ], style={"padding": "16px", "display": "flex", "flexWrap": "wrap",
                  "gap": "16px", "alignItems": "flex-start"}),
    ], style={
        "borderRadius": "16px",
        "border":       f"1px solid {color}22",
        "boxShadow":    f"0 10px 30px {color}18",
        "overflow":     "hidden",
    })


# ════════════════════════════════════════════════════════════════════════════
# NOC CARD  — rich-text editor with eligibility banner + Print/PDF/Email
# ════════════════════════════════════════════════════════════════════════════

def render_noc_card(apt: dict, society: dict,
                    eligible: bool = True, reason: str = "",
                    outstanding: float = 0, noc_record: dict | None = None) -> html.Div:
    from datetime import date as _date
    color     = "#15304f"
    flat_no   = apt.get("flat_number", "____")
    owner     = apt.get("owner_name", "____")
    society_nm = society.get("name", "____")
    sec_name  = society.get("secretary_name") or society.get("contact_person", "____")
    today     = _date.today().strftime("%d %B %Y")  # noqa: DTZ011
    cert_no   = (noc_record or {}).get("certificate_no") or "PREVIEW — not yet issued"

    # A reused (previously issued, still-valid) NOC keeps its original
    # wording rather than being regenerated with today's date — that's
    # what "certificate" means. A freshly-created record (body_text still
    # empty, written as '' by _get_or_create_active_noc) gets the text
    # below generated once and persisted back to that row.
    existing_text = (noc_record or {}).get("body_text") or ""
    if existing_text:
        noc_text = existing_text
    else:
        valid_until_dt = (noc_record or {}).get("valid_until")
        if isinstance(valid_until_dt, str):
            valid_until_dt = _date.fromisoformat(valid_until_dt)
        valid_until_str = valid_until_dt.strftime("%d %B %Y") if valid_until_dt else "the last day of the current month"
        
        noc_text = (
            f"NO OBJECTION CERTIFICATE\n"
            f"Certificate No: {cert_no}\n"
            f"{society_nm}\n\n"
            f"Date: {today}\n\n"
            f"To Whom It May Concern,\n\n"
            f"This is to certify that {owner}, resident of Flat No. {flat_no}, "
            f"{society_nm}, has cleared all outstanding dues and has no pending "
            f"liabilities towards the Society as of the date of this certificate.\n\n"
            f"The Society has no objection to the above-named member undertaking any "
            f"legal, financial, or administrative transactions related to the said property.\n\n"
            f"This certificate is issued upon request and is valid until {valid_until_str}.\n\n\n"
            f"Authorised Signatory\n\n"
            f"{sec_name}\n"
            f"Secretary / Authorised Representative\n"
            f"{society_nm}"
        )
        if noc_record and noc_record.get("id"):
            try:
                db._execute(
                    "UPDATE nocs SET body_text=%s WHERE id=%s",
                    (noc_text, noc_record["id"]),
                )
            except Exception as e:  # noqa: BLE001
                print(f"⚠️  NOC body_text persist failed: {e}")

    # Letterhead branding + verification QR (NOC role) — same shared
    # helper used by receipts; see print_letterhead.py. No QR is rendered
    # for a not-yet-eligible preview since there's no noc_record yet.
    from app.dash_apps.callbacks.print_letterhead import (
        QR_CAPTION,
        get_letterhead_assets,
    )
    society_id = apt.get("society_id") or society.get("id")
    letterhead = get_letterhead_assets(society, society_id)
    qr_url = ""
    if noc_record and noc_record.get("id") and society_id:
        try:
            from app.services.qr_service import generate_qr_code
            qr_img, _payload = generate_qr_code(society_id, "NOC", noc_record["id"])
            qr_url = qr_img or ""
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  NOC QR render failed: {e}")
    from app.dash_apps.callbacks.document_actions import document_actions
    from app.services import document_spec as ds
    noc_id = (noc_record or {}).get("id")
    flat_no_safe = flat_no.replace(" ", "_")
    # Not eligible (dues outstanding): the preview is shown, but the document may not be printed / saved / e-mailed.
    # `blocked` is signed into the spec, so the server refuses it too, not just the disabled buttons.
    doc_store, doc_buttons = document_actions(
        "noc",
        ds.new_spec(
            kind="noc", title=f"NOC {cert_no}", filename=f"NOC_{flat_no_safe}", society_id=society_id,
            letterhead=dict(letterhead, society_name=society_nm, society_address=society.get("address", "")),
            blocks=[ds.text(noc_text, editable=True, title="NO OBJECTION CERTIFICATE", title_size=24, size=11)],
            qr_url=qr_url, qr_caption=QR_CAPTION, subject=f"No Objection Certificate {cert_no} - {society_nm}",
            stamp={"table": "nocs", "id": noc_id} if noc_id else None,
            archive={"kind": "noc", "id": noc_id} if noc_id else None,
            blocked="" if eligible else "This apartment has outstanding dues. Clear them before printing the NOC."),
        email_label="Email NOC", disabled=not eligible, margin_top="10px")

    # Eligibility banner
    if not eligible:
        elig_banner = dbc.Alert([
            html.I(className="fas fa-exclamation-triangle me-2"),
            html.Strong("Outstanding dues detected. "),
            f"₹{float(outstanding):,.2f} pending — {reason}. ",
            "NOC issued below is for preview only. Clear dues before printing.",
        ], color="warning", style={"fontSize": "12px", "borderRadius": "10px",
                                   "padding": "8px 14px", "marginBottom": "12px"})
    else:
        elig_banner = dbc.Alert([
            html.I(className="fas fa-check-circle me-2"),
            "All dues cleared — this apartment is eligible for NOC.",
        ], color="success", style={"fontSize": "12px", "borderRadius": "10px",
                                   "padding": "8px 14px", "marginBottom": "12px"})

    return dbc.Card([
        dcc.Store(id="noc-flat-store", data=flat_no_safe, storage_type="memory"),
        doc_store,
        dbc.CardHeader(
            html.Div([
                html.Div(html.I(className="fas fa-certificate",
                                style={"color": "#fff", "fontSize": "16px"}),
                         style={"width": "38px", "height": "38px", "borderRadius": "10px",
                                "background": f"linear-gradient(135deg,{color},{color}aa)",
                                "display": "flex", "alignItems": "center",
                                "justifyContent": "center", "marginRight": "12px"}),
                html.Div([
                    html.Strong("No Objection Certificate", style={"fontSize": "14px"}),
                    html.Div(f"Flat {flat_no} — {owner} — {cert_no}",
                             style={"fontSize": "11px", "color": "#999"}),
                ]),
            ], style={"display": "flex", "alignItems": "center"}),
            style={"padding": "12px 16px",
                   "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
        ),
        dbc.CardBody([
            html.Div(elig_banner, style={"marginBottom": "8px"}),
            dbc.Label("Edit NOC text below before printing:",
                      style={"fontSize": "11px", "color": "#7d8ea3",
                             "fontWeight": "600", "marginBottom": "4px"}),
            dbc.Textarea(
                id="noc-textarea",
                value=noc_text,
                className="noc-editor-ta",
                style={
                    "width": "100%",
                    "minHeight": "220px",
                    "maxHeight": "360px",
                    "border": "1px solid #d0dae8",
                    "borderRadius": "10px",
                    "padding": "14px 16px",
                    "fontSize": "12px",
                    "lineHeight": "1.7",
                    "fontFamily": "Georgia, 'Times New Roman', serif",
                    "background": "#fff",
                    "resize": "vertical",
                    "boxShadow": "inset 0 1px 4px rgba(0,0,0,0.04)",
                },
            ),
            doc_buttons,
            _signature_panel_for("noc", (noc_record or {}).get("id")),
        ], style={"padding": "14px 16px"}),
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
              "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})


# ════════════════════════════════════════════════════════════════════════════
# AGREEMENT CARD — society onboarding license agreement, execution page
# ════════════════════════════════════════════════════════════════════════════

def _signature_panel_for(kind, subject_id):
    """The Sign / Decline panel; never lets a signing problem break the card it sits in."""
    try:
        from app.dash_apps.callbacks.signature_callbacks import signature_panel
        return signature_panel(kind, subject_id)
    except Exception as exc:  # noqa: BLE001
        print(f"signature panel unavailable: {exc}")
        return html.Div()


def render_agreement_card(society: dict, agreement_record: dict) -> html.Div:
    """
    Auto-shown once, right after a society completes the Setup Wizard
    (submit_setup_wizard), and reachable again later for reprint. Same
    editable-textarea + Print/PDF/Email pattern as render_noc_card (see
    agreement_callbacks.py) — persisted body_text means a later edit to
    the society's profile (secretary changed, address changed) never
    rewrites what was actually agreed to at onboarding.

    Unlike render_noc_card, this isn't scoped to one apartment — it's one
    record per society (society_agreements.society_id is UNIQUE) — and
    carries a two-party execution block (society vs "Authorised
    Signatory, EstateHub, LLC") built into the body text itself, rather
    than the shared letterhead's single-signatory footer.
    """
    color = "#5b3ea6"
    society_nm = society.get("name") or "____"
    society_addr = society.get("address") or "____"
    reg_no = society.get("registration_number") or "____"
    sec_name = society.get("secretary_name") or "____"
    sec_email = society.get("secretary_email") or "____"
    from datetime import date as _date
    today_str = _date.today().strftime("%d %B %Y")  # noqa: DTZ011
    agreement_no = (agreement_record or {}).get("agreement_no") or "PREVIEW — not yet issued"

    # A reused (already-generated) agreement keeps its original wording —
    # same reasoning as NOC's body_text reuse (see render_noc_card).
    existing_text = (agreement_record or {}).get("body_text") or ""
    if existing_text:
        agreement_text = existing_text
    else:
        agreement_text = (
            "ESTATEHUB SOFTWARE LICENSE AND TERMS OF SERVICE AGREEMENT\n"
            f"Agreement No: {agreement_no}\n"
            f"Date: {today_str}\n\n"
            "IMPORTANT — READ CAREFULLY: This Software License and Terms of "
            "Service Agreement (the \"Agreement\") is a legal agreement "
            f"between {society_nm} (the \"Licensee\") and EstateHub, LLC, "
            "the owner of the EstateHub Society Management Software (the "
            "\"Licensor\"). By configuring, accessing, or using the "
            "EstateHub software (the \"Software\"), Licensee agrees to be "
            "bound by the terms of this Agreement.\n\n"
            "1. GRANT OF LICENSE\n"
            "Subject to the terms and conditions of this Agreement, "
            "Licensor grants Licensee a non-exclusive, non-transferable "
            "license to use the Software for the purpose of managing the "
            "residential or commercial society for which it has been "
            "deployed.\n\n"
            "2. NO LIABILITY\n"
            "To the maximum extent permitted by applicable law, in no "
            "event shall the Licensor, its associates, partners, heirs, "
            "employees, or affiliates be liable for any special, "
            "incidental, indirect, punitive, or consequential damages "
            "whatsoever arising out of or in any way related to the use "
            "of or inability to use the Software. The Software is "
            "provided \"as is\" and \"as available\" with all faults and "
            "without warranty of any kind.\n\n"
            "3. DATA AND COMPLIANCE\n"
            "The Licensee holds all responsibility for the data entered, "
            "managed, and exported from the Software. The Licensor "
            "accepts no liability for non-compliance with local, state, "
            "or federal laws, tax discrepancies, or data loss. The "
            "Licensee is solely responsible for ensuring that accounting, "
            "taxes (including GST and TDS), and compliance reports "
            "generated by the Software are accurate and legally sound.\n\n"
            "4. INDEMNIFICATION\n"
            "The Licensee agrees to indemnify, defend, and hold harmless "
            "the Licensor, its associates, partners, and heirs from any "
            "claims, liabilities, damages, losses, and expenses arising "
            "out of or in any way connected with the Licensee's access to "
            "or use of the Software or violation of this Agreement.\n\n"
            "5. SEVERABILITY\n"
            "If any provision of this Agreement is held to be void, "
            "invalid, unenforceable or illegal, the other provisions "
            "shall continue in full force and effect.\n\n\n"
            "IN WITNESS WHEREOF, the parties have executed this Agreement "
            f"as of {today_str}.\n\n"
            f"For {society_nm}\n"
            f"{society_addr}\n"
            f"Registration No: {reg_no}\n\n"
            "_________________________\n"
            f"{sec_name}\n"
            "Secretary\n"
            f"{sec_email}\n\n"
            "vs\n\n"
            "For EstateHub, LLC\n\n"
            "_________________________\n"
            "Authorised Signatory\n"
            "EstateHub, LLC"
        )
        if agreement_record and agreement_record.get("id"):
            try:
                db._execute(
                    "UPDATE society_agreements SET body_text=%s WHERE id=%s",
                    (agreement_text, agreement_record["id"]),
                )
            except Exception as e:  # noqa: BLE001
                print(f"⚠️  Agreement body_text persist failed: {e}")

    from app.dash_apps.callbacks.print_letterhead import get_letterhead_assets
    society_id = society.get("id")
    letterhead = get_letterhead_assets(society, society_id)
    from app.dash_apps.callbacks.document_actions import document_actions
    from app.services import document_spec as ds
    agreement_id = (agreement_record or {}).get("id")
    # The two-party execution block is inside the text, so there is no single-signatory / QR footer. Save as PDF and Email
    # deliver the sealed archive copy with all annexes (document_archive.archive_agreement) once annexes A-E are sealed, and a
    # plain PDF of this text before that.
    doc_store, doc_buttons = document_actions(
        "agreement",
        ds.new_spec(
            kind="agreement", title=f"Agreement - {agreement_no}", filename=f"Agreement_{agreement_no}", society_id=society_id,
            letterhead=dict(letterhead, society_name=society_nm, society_address=society_addr),
            blocks=[ds.text(agreement_text, editable=True, title="ESTATEHUB SOFTWARE LICENSE", title_starts=True, title_size=18, size=11)],
            footer=False, width="720px", email_to=society.get("secretary_email") or "",
            subject=f"EstateHub Agreement {agreement_no} - {society_nm}",
            stamp={"table": "society_agreements", "id": agreement_id} if agreement_id else None,
            archive={"kind": "agreement", "id": agreement_id} if agreement_id else None),
        email_label="Email Agreement", margin_top="10px")

    return dbc.Card([
        doc_store,
        dbc.CardHeader(
            html.Div([
                html.Div(html.I(className="fas fa-file-signature",
                                style={"color": "#fff", "fontSize": "16px"}),
                         style={"width": "38px", "height": "38px", "borderRadius": "10px",
                                "background": f"linear-gradient(135deg,{color},{color}aa)",
                                "display": "flex", "alignItems": "center",
                                "justifyContent": "center", "marginRight": "12px"}),
                html.Div([
                    html.Strong("Society Onboarding Agreement", style={"fontSize": "14px"}),
                    html.Div(f"{society_nm} — {agreement_no}",
                             style={"fontSize": "11px", "color": "#999"}),
                ]),
            ], style={"display": "flex", "alignItems": "center"}),
            style={"padding": "12px 16px",
                   "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
        ),
        dbc.CardBody([
            dbc.Alert([
                html.I(className="fas fa-check-circle me-2"),
                "Society setup completed — review and print this Agreement for your records.",
            ], color="success", style={"fontSize": "12px", "borderRadius": "10px",
                                       "padding": "8px 14px", "marginBottom": "12px"}),
            dbc.Label("Agreement text (read-only — the PDF and e-mail carry the issued wording):",
                      style={"fontSize": "11px", "color": "#7d8ea3",
                             "fontWeight": "600", "marginBottom": "4px"}),
            dbc.Textarea(
                id="agreement-textarea",
                value=agreement_text,
                readonly=True,
                style={
                    "width": "100%",
                    "minHeight": "320px",
                    "maxHeight": "420px",
                    "border": "1px solid #d0dae8",
                    "borderRadius": "10px",
                    "padding": "14px 16px",
                    "fontSize": "12px",
                    "lineHeight": "1.7",
                    "fontFamily": "Georgia, 'Times New Roman', serif",
                    "background": "#fff",
                    "resize": "vertical",
                    "boxShadow": "inset 0 1px 4px rgba(0,0,0,0.04)",
                },
            ),
            doc_buttons,
            _signature_panel_for("agreement", (agreement_record or {}).get("id")),
        ], style={"padding": "14px 16px"}),
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
              "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})


# ════════════════════════════════════════════════════════════════════════════
# RECEIPT CARD — formatted receipt preview + Print/Save/Email
# ════════════════════════════════════════════════════════════════════════════

def render_bill_document_card(card_id: str, db_, society_id, receivable_id, apartment_id) -> html.Div:
    """Invoice (one bill) or demand letter (all open bills of the flat) with Print / Save as PDF / Email."""
    from app.dash_apps.callbacks.document_actions import document_actions
    from app.dash_apps.callbacks.print_letterhead import get_letterhead_assets
    from app.services import bill_documents as bd
    from app.utils import today_ist

    soc = bd._society(db_, society_id)
    letterhead = get_letterhead_assets(soc, society_id)
    if card_id == "form_invoice_print":
        inv = bd.load_invoice(db_, society_id, receivable_id)
        if not inv:
            return html.Div("Bill not found.", style={"color": "#de5c52", "padding": "20px"})
        auth = ""
        try:
            auth = (db_._execute("SELECT fn_gst_exemption_authority(%s) AS a", (society_id,), fetch_one=True) or {}).get("a") or ""
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  GST authority lookup failed: {e}")
        spec, prefix, label = bd.invoice_spec(inv, letterhead, auth), "invoice", "Email Invoice"
    else:
        dem = bd.load_demand(db_, society_id, apartment_id)
        if not dem or not dem["items"]:
            return html.Div("No dues are outstanding for this flat.", style={"padding": "20px"})
        spec, prefix, label = bd.demand_spec(dem, letterhead, today_ist()), "demand", "Email Demand Letter"
    doc_store, doc_buttons = document_actions(prefix, spec, email_label=label)
    return dbc.Card(dbc.CardBody([
        doc_store, html.H5(spec["title"], className="mb-3"),
        *[html.Div(b.get("text", ""), className="mb-2") for b in spec["blocks"] if b["k"] == "text"],
        html.Div("Use the buttons to print, save as PDF or e-mail this document.", className="text-muted mb-3"),
        doc_buttons]), className="shadow-sm")


def render_receipt_card(receipt: dict, society: dict) -> html.Div:
    """
    Read-only formatted receipt + Print / Save as PDF / Email buttons. The document is a
    signed spec (document_spec.py) in dcc.Store id="receipt-doc"; see document_actions.py.
    A receipt is a record of what was already collected, not something to edit here.
    """
    from datetime import date as _date

    color      = "#17976e"
    receipt_no = receipt.get("id", "—")
    r_date     = receipt.get("receipt_date") or _date.today().isoformat()  # noqa: DTZ011
    payer      = receipt.get("entity_name") or "—"
    role_lbl   = (receipt.get("role") or "").title() or "—"
    particulars = receipt.get("particulars", "—")
    account    = receipt.get("account_name", "—")
    amount     = float(receipt.get("amount") or 0)
    mode       = (receipt.get("mode") or "cash").title()
    ref        = receipt.get("transaction_id") or receipt.get("cheque_no") or ""
    status     = (receipt.get("status") or "confirmed").title()
    society_nm = society.get("name", "—")
    society_addr = society.get("address", "")
    society_id = receipt.get("society_id") or society.get("id")

    # Letterhead branding (logo / watermark background / secretary signature)
    # — shared with NOC and event-ticket prints, see print_letterhead.py.
    from app.dash_apps.callbacks.print_letterhead import (
        QR_CAPTION,
        get_letterhead_assets,
    )
    letterhead = get_letterhead_assets(society, society_id)

    # Verification QR — RPT role, points scanners at validate_receipt_qr()
    # (already implemented in qr_service.py; previously generated for
    # security-gate lookups only, never rendered onto the printed receipt).
    qr_url = ""
    if receipt_no and receipt_no != "—" and society_id:
        try:
            from app.services.qr_service import generate_qr_code
            qr_img, _payload = generate_qr_code(society_id, "RPT", int(receipt_no))
            qr_url = qr_img or ""
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  receipt QR render failed: {e}")
            
    # Task 1.6: a receipt/invoice that relies on the fund GST exemption names its authority (resolution, opinion, who gave it).
    gst_authority = ""
    try:
        # One wording, one source: fn_gst_exemption_authority (NULL when the society relies on no exemption).
        _a = db._execute("SELECT fn_gst_exemption_authority(%s) AS a", (society_id,), fetch_one=True) if society_id else None
        gst_authority = (_a or {}).get("a") or ""
    except Exception as e:  # noqa: BLE001
        print(f"⚠️  GST authority lookup failed: {e}")

    from app.dash_apps.callbacks.document_actions import document_actions
    from app.services import document_spec as ds

    is_prov = receipt.get("status") in ("pending", "unverified")
    body_rows = [("Date", r_date), ("Received From", f"{payer} ({role_lbl})"), ("Particulars", particulars), ("Account", account)]
    if gst_authority:
        body_rows.append(("GST exemption authority", gst_authority))
    body_rows += [("Amount", f"₹{amount:,.2f}"), ("Mode", mode + (f" — Ref: {ref}" if ref else "")), ("Status", status)]
    doc_store, doc_buttons = document_actions(
        "receipt",
        ds.new_spec(
            kind="receipt", title=f"Receipt #{receipt_no}", filename=f"Receipt_{receipt_no}", society_id=society_id,
            letterhead=dict(letterhead, society_name=society_nm, society_address=society_addr),
            blocks=[ds.heading(f"Receipt #{receipt_no}"),
                    *([ds.note("Provisional - Subject to realization of funds")] if is_prov else []),
                    ds.rows(body_rows)],
            qr_url=qr_url, qr_caption=QR_CAPTION, subject=f"Receipt #{receipt_no} - {society_nm}",
            stamp={"table": "receipts", "id": receipt_no}),
        email_label="Email Receipt")

    def _row(label, value, value_style=None):
        value_style = value_style or {}
        return dbc.Row([
            dbc.Col(html.Small(label, style={"color": "#7d8ea3", "fontWeight": "600"}), width=4),
            dbc.Col(html.Span(str(value), style={"fontWeight": "500", **value_style}), width=8),
        ], className="mb-2", style={"fontSize": "12px"})

    return dbc.Card([
        doc_store,
        dbc.CardHeader(
            html.Div([
                html.Div(html.I(className="fas fa-receipt",
                                style={"color": "#fff", "fontSize": "16px"}),
                         style={"width": "38px", "height": "38px", "borderRadius": "10px",
                                "background": f"linear-gradient(135deg,{color},{color}aa)",
                                "display": "flex", "alignItems": "center",
                                "justifyContent": "center", "marginRight": "12px"}),
                html.Div([
                    html.Strong(f"Receipt #{receipt_no}", style={"fontSize": "14px"}),
                    html.Div(f"{payer} — {role_lbl}",
                             style={"fontSize": "11px", "color": "#999"}),
                ]),
            ], style={"display": "flex", "alignItems": "center"}),
            style={"padding": "12px 16px",
                   "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
        ),
        dbc.CardBody([
            html.Div([
                html.Div(society_nm, style={"fontWeight": "800", "fontSize": "15px"}),
                html.Div(society_addr, style={"fontSize": "11px", "color": "#999"}),
            ], style={"textAlign": "center", "marginBottom": "14px",
                      "paddingBottom": "10px", "borderBottom": "1px dashed #d0dae8"}),
            _row("Date", r_date),
            _row("Received From", f"{payer} ({role_lbl})"),
            _row("Particulars", particulars),
            _row("Account", account),
            *([_row("GST exemption authority", gst_authority)] if gst_authority else []),
            _row("Amount", f"₹{amount:,.2f}"),
            _row("Mode", mode + (f" — Ref: {ref}" if ref else "")),
            _row(
                "Status",
                f"{status} (Provisional - Subject to realization of funds)" if receipt.get("status") in ("pending", "unverified") else status,
                value_style={
                    "color": "#dc3545" if receipt.get("status") in ("pending", "unverified") else
                             "#27ae60" if receipt.get("status") == "confirmed" else "#15304f",
                },
            ),
            doc_buttons,
        ], style={"padding": "16px"}),
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
              "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})


def render_expense_card(expense: dict, society: dict) -> html.Div:
    """
    Read-only formatted expense + Print / Save as PDF / Email buttons: the document is
    a signed spec (document_spec.py) in dcc.Store id="expense-doc"; see document_actions.py.
    """
    from datetime import date as _date

    color      = "#de5c52"
    expense_no = expense.get("id", "—")
    e_date     = expense.get("expense_date") or _date.today().isoformat()  # noqa: DTZ011
    payee      = expense.get("entity_name") or "—"
    role_lbl   = (expense.get("role") or "").title() or "—"
    particulars = expense.get("particulars", "—")
    account    = expense.get("account_name", "—")
    amount     = D(expense.get("amount"))
    mode       = (expense.get("mode") or "cash").title()
    ref        = expense.get("transaction_id") or expense.get("cheque_no") or ""
    status     = (expense.get("status") or "confirmed").title()
    society_nm = society.get("name", "—")
    society_addr = society.get("address", "")
    society_id = expense.get("society_id") or society.get("id")
    tds_pct    = expense.get("tds_pct")

    from app.dash_apps.callbacks.print_letterhead import (
        QR_CAPTION,
        get_letterhead_assets,
    )
    letterhead = get_letterhead_assets(society, society_id)

    qr_url = ""
    if expense_no and expense_no != "—" and society_id:
        try:
            from app.services.qr_service import generate_qr_code
            qr_img, _payload = generate_qr_code(society_id, "EXP", int(expense_no))
            qr_url = qr_img or ""
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  expense QR render failed: {e}")

    tds_pct = float(expense.get("tds_pct") or 0)                  # a percentage, shown and put in the JSON store
    tds_section = expense.get("tds_section") or ""
    # TDS is rounded to the whole rupee (database/money.py); the amount the books hold wins over a recomputation.
    tds_amount = D(expense.get("tds_amount")) if expense.get("tds_amount") is not None else (
        rupee(amount * D(expense.get("tds_pct")) / 100) if tds_pct else Decimal(0))
    net_amount = amount - tds_amount

    from app.dash_apps.callbacks.document_actions import document_actions
    from app.services import document_spec as ds

    is_prov = expense.get("status") in ("pending", "unverified")
    body_rows = [("Date", e_date), ("Paid To", f"{payee} ({role_lbl})"), ("Particulars", particulars), ("Account", account)]
    if tds_pct > 0:
        body_rows += [("Gross Amount", f"₹{amount:,.2f}"),
                      (f"TDS ({tds_pct}%{(' - ' + tds_section) if tds_section else ''})", f"- ₹{tds_amount:,.2f}"),
                      ("Net Amount", f"₹{net_amount:,.2f}")]
    else:
        body_rows.append(("Amount", f"₹{amount:,.2f}"))
    body_rows += [("Mode", mode + (f" — Ref: {ref}" if ref else "")), ("Status", status)]
    doc_store, doc_buttons = document_actions(
        "expense",
        ds.new_spec(
            kind="expense", title=f"Expense #{expense_no}", filename=f"Expense_{expense_no}", society_id=society_id,
            letterhead=dict(letterhead, society_name=society_nm, society_address=society_addr),
            blocks=[ds.heading(f"Expense #{expense_no}"),
                    *([ds.note("Provisional - Subject to verification")] if is_prov else []),
                    ds.rows(body_rows)],
            qr_url=qr_url, qr_caption=QR_CAPTION, subject=f"Expense #{expense_no} - {society_nm}",
            stamp={"table": "expenses", "id": expense_no}),
        email_label="Email Expense")

    def _row(label, value):
        return dbc.Row([
            dbc.Col(html.Small(label, style={"color": "#7d8ea3", "fontWeight": "600"}), width=4),
            dbc.Col(html.Span(str(value), style={"fontWeight": "500"}), width=8),
        ], className="mb-2", style={"fontSize": "12px"})

    return dbc.Card([
        doc_store,
        dbc.CardHeader(
            html.Div([
                html.Div(html.I(className="fas fa-file-invoice-dollar",
                                style={"color": "#fff", "fontSize": "16px"}),
                         style={"width": "38px", "height": "38px", "borderRadius": "10px",
                                "background": f"linear-gradient(135deg,{color},{color}aa)",
                                "display": "flex", "alignItems": "center",
                                "justifyContent": "center", "marginRight": "12px"}),
                html.Div([
                    html.Strong(f"Expense #{expense_no}", style={"fontSize": "14px"}),
                    html.Div(f"{payee} — {role_lbl}",
                             style={"fontSize": "11px", "color": "#999"}),
                ]),
            ], style={"display": "flex", "alignItems": "center"}),
            style={"padding": "12px 16px",
                   "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
        ),
        dbc.CardBody([
            html.Div([
                html.Div(society_nm, style={"fontWeight": "800", "fontSize": "15px"}),
                html.Div(society_addr, style={"fontSize": "11px", "color": "#999"}),
            ], style={"textAlign": "center", "marginBottom": "14px",
                      "paddingBottom": "10px", "borderBottom": "1px dashed #d0dae8"}),
            _row("Date", e_date),
            _row("Paid To", f"{payee} ({role_lbl})"),
            _row("Particulars", particulars),
            _row("Account", account),
            _row("Gross Amount", f"₹{amount:,.2f}") if tds_pct > 0 else _row("Amount", f"₹{amount:,.2f}"),
            _row(f"TDS ({tds_pct}%{(' - ' + tds_section) if tds_section else ''})", f"- ₹{tds_amount:,.2f}") if tds_pct > 0 else None,
            _row("Net Amount", f"₹{net_amount:,.2f}") if tds_pct > 0 else None,
            _row("Mode", mode + (f" — Ref: {ref}" if ref else "")),
            _row("Status", html.Span([status, html.Strong(" (Provisional - Subject to realization of funds)", style={"color": "#dc3545", "marginLeft": "5px"})]) if expense.get("status") in ("pending", "unverified") else status),
            doc_buttons,
            *([_signature_panel_for("expense", expense.get("id"), approve_label="Approve")]
              if (expense.get("status") or "") == "pending" else []),
        ], style={"padding": "16px"}),
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22",
              "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})


# ════════════════════════════════════════════════════════════════════════════
# EVENT MOBILE TICKET PASS VIEW & SUBSCRIBABLE ALERTS RENDERERS
# ════════════════════════════════════════════════════════════════════════════

def render_event_mobile_ticket_view(booking: dict) -> html.Div:
    """
    Renders an in-app, mobile-responsive view of an event booking ticket pass.
    Includes individual scannable QR ticket items (Adult & Child) for gate entry.
    """
    import dash_bootstrap_components as dbc
    from dash import html

    event_title = booking.get("event_title", "Event Pass")
    event_date = booking.get("event_date", "—")
    event_time = booking.get("event_time", "—")
    venue = booking.get("venue", "—")
    ref = booking.get("booking_reference", "—")
    total_amount = booking.get("total_amount", 0.0)
    items = booking.get("items", [])

    item_cards = []
    for idx, item in enumerate(items, start=1):
        ttype = item.get("ticket_type", "TICKET")
        status = (item.get("status") or "active").lower()
        qr_img = item.get("qr_img") or ""
        payload = item.get("qr_payload") or ""

        status_badge = (
            html.Span("USED", className="badge bg-secondary ms-2")
            if status == "used"
            else html.Span("VALID PASS", className="badge bg-success ms-2")
        )

        item_cards.append(
            dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.Strong(f"Pass #{idx}: {ttype} Ticket", style={"fontSize": "14px", "color": "#1d74d8"}),
                        status_badge,
                    ], className="d-flex justify-content-between align-items-center mb-2"),
                    html.Div([
                        html.Img(src=qr_img, style={"width": "160px", "height": "160px", "borderRadius": "8px", "border": "1px solid #ddd"})
                    ], className="text-center my-2") if qr_img else None,
                    html.Div(f"Payload: {payload}", style={"fontSize": "11px", "color": "#7d8ea3", "fontFamily": "monospace", "textAlign": "center"}),
                ], style={"padding": "12px"})
            ], className="mb-3", style={"borderRadius": "12px", "border": "1px dashed #1d74d855", "background": "#f8fafd"})
        )

    return dbc.Card([
        dbc.CardHeader([
            html.Div([
                html.I(className="fas fa-ticket-alt me-2", style={"fontSize": "20px", "color": "#1d74d8"}),
                html.Strong(event_title, style={"fontSize": "16px", "color": "#1e293b"}),
            ], className="d-flex align-items-center"),
            html.Span(f"Ref: {ref}", style={"fontSize": "12px", "color": "#64748b"}),
        ], className="d-flex justify-content-between align-items-center", style={"background": "#e0f2fe"}),
        dbc.CardBody([
            dbc.Row([
                dbc.Col([html.Small("Date & Time", className="text-muted d-block"), html.Span(f"{event_date} {event_time}", style={"fontWeight": "600"})], width=6),
                dbc.Col([html.Small("Venue", className="text-muted d-block"), html.Span(venue, style={"fontWeight": "600"})], width=6),
            ], className="mb-3"),
            dbc.Row([
                dbc.Col([html.Small("Total Amount Paid", className="text-muted d-block"), html.Span(f"₹{total_amount:,.2f}", style={"fontWeight": "700", "color": "#16a34a"})], width=12),
            ], className="mb-3 pb-2", style={"borderBottom": "1px solid #e2e8f0"}),
            html.H6("Individual Entry QR Tickets", style={"fontWeight": "700", "fontSize": "13px", "marginBottom": "12px"}),
            html.Div(item_cards),
        ]),
    ], style={"borderRadius": "16px", "boxShadow": "0 4px 16px rgba(0,0,0,0.08)"})


def render_subscribable_alert_manager(channels: list, active_alerts: list, is_admin: bool = False, apartment_id=None, society_id=None) -> html.Div:
    """
    Renders Subscribable Alert Manager + Gate KPI Alert Cards.
    Admin: active + inactive channels. Owner: active only + subscribe toggle.
    apartment_id: apartments.id of the logged-in owner.
    society_id: required (admin view) to populate the "Target Apartment"
    dropdown on the Create Channel form — Taxi/Visitor channels must be
    linked to a specific apartment_id so trigger_channel_alert() can resolve
    an owner to push-notify and respond_to_alert() can authorize that owner
    to approve/deny. Without this, apartment_id stays NULL forever and the
    alert is orphaned (no push, invisible on every owner's Channels page,
    rejected by the ownership check even if found). School Bus channels are
    broadcast-to-subscribers and don't need this field.
    """
    import dash_bootstrap_components as dbc
    from dash import html

    # For owner view, filter alerts to only show their apartment's alerts
    # plus any broadcast alerts (School Bus has no apartment_id).
    if not is_admin and apartment_id:
        apt_row = db._execute(
            "SELECT flat_number FROM apartments WHERE id=%s",
            (apartment_id,), fetch_one=True
        )
        owner_flat = (apt_row or {}).get("flat_number", "") if apt_row else ""
        filtered_alerts = [
            a for a in active_alerts
            if (a.get("flat_number") or "") == owner_flat
            or (a.get("type") == "school_bus")
        ]
        active_alerts = filtered_alerts

    kpi_cards = []
    for alert in active_alerts:
        color_map = {
            "yellow": {"bg": "#fef9c3", "border": "#eab308", "text": "#854d0e", "label": "PENDING"},
            "green":  {"bg": "#dcfce7", "border": "#22c55e", "text": "#15803d", "label": "PASS / ALLOWED"},
            "red":    {"bg": "#fee2e2", "border": "#ef4444", "text": "#b91c1c", "label": "DENIED"},
            "orange": {"bg": "#ffedd5", "border": "#f97316", "text": "#c2410c", "label": "CALLING OWNER"},
            "gray":   {"bg": "#f1f5f9", "border": "#94a3b8", "text": "#475569", "label": "INACTIVE"},
        }
        cstyle = color_map.get(alert["color"], color_map["gray"])
        phone = alert.get("owner_phone") or ""
        state_label = cstyle["label"]
        alert.get("type", "")
        alert_event_id = alert.get("alert_event_id")
        state = alert.get("state", "pending")

        # Owner action buttons (Approve / Deny) for pending alerts
        owner_actions = None
        if not is_admin and state in ("pending", "calling") and alert_event_id:
            owner_actions = html.Div([
                dbc.Button(
                    [html.I(className="fas fa-check me-1"), "PASS"],
                    id={"type": "owner-approve-alert-btn", "alert_event_id": alert_event_id},
                    color="success",
                    size="sm",
                    style={"borderRadius": "8px", "fontSize": "11px", "fontWeight": "700", "marginRight": "6px"},
                ),
                dbc.Button(
                    [html.I(className="fas fa-times me-1"), "Deny"],
                    id={"type": "owner-deny-alert-btn", "alert_event_id": alert_event_id},
                    color="danger",
                    size="sm",
                    style={"borderRadius": "8px", "fontSize": "11px"},
                ),
            ], className="mt-2")

        kpi_cards.append(
            dbc.Col([
                dbc.Card([
                    dbc.CardBody([
                        html.Div([
                            html.H6(alert["title"], style={"fontWeight": "700", "color": cstyle["text"], "margin": 0}),
                            html.Span(state_label, className="badge", style={"background": cstyle["border"], "color": "#fff", "fontSize": "11px"}),
                        ], className="d-flex justify-content-between align-items-center mb-2"),
                        html.Div(f"Identifier/Flat: {alert.get('identifier') or alert.get('flat_number') or '—'}", style={"fontSize": "12px", "color": "#475569"}),
                        html.Div(f"Owner: {alert.get('owner_name') or 'N/A'}", style={"fontSize": "12px", "color": "#64748b"}) if alert.get("owner_name") else None,
                        html.A(
                            [html.I(className="fas fa-phone-alt me-2"), f"Call Owner for Verbal Confirm ({phone})"],
                            href=f"tel:{phone}",
                            className="btn btn-sm btn-warning w-100 mt-2 text-dark",
                            style={"borderRadius": "8px", "fontWeight": "700"}
                        ) if phone and alert.get("state") in ("pending", "calling") else None,
                        owner_actions,
                    ], style={"padding": "12px"})
                ], style={"borderRadius": "12px", "background": cstyle["bg"], "border": f"2px solid {cstyle['border']}"}),
            ], width=12, md=6, lg=4, className="mb-3")
        )

    # Channel Record KPI Cards
    channel_kpi_cards = []
    for ch in channels:
        ch_id = ch["id"]
        ch_type = ch.get("channel_type", "").replace("_", " ").title()
        ch_name = ch.get("name", "")
        identifier = ch.get("identifier", "")
        is_rec = ch.get("is_recurring")
        is_inactive = ch.get("is_inactive", False)
        sub_count = ch.get("subscriber_count", 0)
        subscribed = ch.get("is_subscribed")

        border_color = "#94a3b8" if is_inactive else "#1d74d8"
        bg_color = "#f8fafc" if is_inactive else "#ffffff"

        channel_kpi_cards.append(
            dbc.Col([
                dbc.Card([
                    dbc.CardBody([
                        html.Div([
                            html.H6(ch_name, style={"fontWeight": "700", "color": "#1e293b", "margin": 0}),
                            dbc.Badge("Recurring" if is_rec else "One-Time", color="info" if is_rec else "warning", style={"fontSize": "10px"}),
                        ], className="d-flex justify-content-between align-items-center mb-2"),
                        html.Div(f"Type: {ch_type} | Ref: {identifier or '—'}", style={"fontSize": "12px", "color": "#64748b"}),
                        html.Div([
                            html.Span(f"👥 {sub_count} Subscribers", style={"fontWeight": "600", "fontSize": "12px", "color": "#1d74d8"}),
                            dbc.Button(
                                "Subscribed" if subscribed else "Subscribe",
                                id={"type": "alert-sub-btn", "channel_id": ch_id},
                                color="success" if subscribed else "outline-primary",
                                size="sm",
                                style={"fontSize": "11px", "borderRadius": "6px", "padding": "2px 8px"}
                            ) if not is_admin and not is_inactive else None,
                        ], className="d-flex justify-content-between align-items-center mt-3"),
                        dbc.Button(
                            [html.I(className="fas fa-users me-1"), "View Subscriber Profiles & Status"],
                            id={"type": "view-subscribers-btn", "channel_id": ch_id},
                            color="link",
                            className="p-0 mt-2 text-decoration-none",
                            style={"fontSize": "11px", "fontWeight": "600"}
                        ),
                    ], style={"padding": "14px"})
                ], style={"borderRadius": "12px", "background": bg_color, "border": f"2px solid {border_color}", "boxShadow": "0 2px 8px rgba(0,0,0,0.04)"})
            ], width=12, md=6, lg=4, className="mb-3")
        )

    return html.Div([
        html.H5("Gate Entry Pass Status (Yellow = Pending | Green = PASS | Red = Denied)",
                style={"fontWeight": "700", "marginBottom": "14px"}),
        dbc.Row(kpi_cards) if kpi_cards else html.Div("No active gate entries evaluating.", className="text-muted mb-4"),
        html.H5("Channel Records (Click to View Subscribers & Status Profiles)",
                style={"fontWeight": "700", "marginTop": "20px", "marginBottom": "14px"}),
        dbc.Row(channel_kpi_cards) if channel_kpi_cards else html.Div("No channel records found.", className="text-muted"),
        html.Div(id="subscribers-modal-container"),
    ])


def render_channel_subscriber_profiles(channel_name: str, subscribers: list) -> html.Div:
    """
    Renders subscriber profile cards for a channel.
    Border color indicates arrival status:
      Green (#22c55e): Approved / Arrived
      Yellow (#eab308): Pending
      Red (#ef4444): Denied
    """
    import dash_bootstrap_components as dbc
    from dash import html

    profile_cards = []
    for sub in subscribers:
        color = sub["border_color"]
        status_label = sub["status_label"]

        profile_cards.append(
            dbc.Col([
                dbc.Card([
                    dbc.CardBody([
                        html.Div([
                            html.Strong(f"Flat {sub['flat_number']}", style={"fontSize": "15px", "color": "#1e293b"}),
                            html.Span(status_label, className="badge", style={"background": color, "color": "#fff", "fontSize": "10px"}),
                        ], className="d-flex justify-content-between align-items-center mb-2"),
                        html.Div([
                            html.I(className="fas fa-user me-2", style={"color": "#64748b"}),
                            html.Span(sub["owner_name"], style={"fontWeight": "600"}),
                        ], className="mb-1", style={"fontSize": "13px"}),
                        html.Div([
                            html.I(className="fas fa-phone-alt me-2", style={"color": "#64748b"}),
                            html.A(sub["phone"], href=f"tel:{sub['phone']}", style={"color": "#1d74d8", "textDecoration": "none"}),
                        ], className="mb-1", style={"fontSize": "12px"}),
                        html.Div([
                            html.I(className="fas fa-envelope me-2", style={"color": "#64748b"}),
                            html.Span(sub["email"], style={"color": "#64748b"}),
                        ], style={"fontSize": "12px"}),
                    ], style={"padding": "14px"})
                ], style={
                    "borderRadius": "10px",
                    "borderLeft": f"6px solid {color}",
                    "borderTop": "1px solid #e2e8f0",
                    "borderRight": "1px solid #e2e8f0",
                    "borderBottom": "1px solid #e2e8f0",
                    "background": "#ffffff",
                    "boxShadow": "0 2px 6px rgba(0,0,0,0.04)"
                })
            ], width=12, md=6, className="mb-3")
        )

    return dbc.Card([
        dbc.CardHeader([
            html.Strong(f"Subscribers for Channel: {channel_name}", style={"fontSize": "16px"}),
            html.Span(f"Total: {len(subscribers)} subscribers", className="badge bg-secondary ms-2"),
        ], className="d-flex justify-content-between align-items-center", style={"background": "#f1f5f9"}),
        dbc.CardBody([
            dbc.Row(profile_cards) if profile_cards else html.Div("No subscribers found for this channel.", className="text-muted")
        ])
    ], className="mt-3", style={"borderRadius": "12px", "border": "1px solid #cbd5e1"})


def _render_channel_subscribers(record_dict: dict) -> list:
    subscribers = record_dict.get("_subscribers") or []
    if not subscribers:
        return []
    rows = []
    for sub in subscribers:
        flat = sub.get("flat_number") or "—"
        name = sub.get("owner_name") or "—"
        rows.append(
            html.Tr([
                html.Td(flat, style={"fontSize": "13px"}),
                html.Td(name, style={"fontSize": "13px"}),
            ])
        )
    return [
        html.Hr(style={"margin": "4px 0 12px", "opacity": "0.2"}),
        html.H6("Subscribers", style={"fontWeight": "700", "color": "#15304f", "fontSize": "14px", "marginBottom": "8px"}),
        dbc.Table([
            html.Thead(html.Tr([html.Th("Flat", style={"fontSize": "12px"}), html.Th("Owner", style={"fontSize": "12px"})])),
            html.Tbody(rows),
        ], bordered=False, striped=True, style={"fontSize": "13px"}),
        html.Small(f"{len(subscribers)} total subscriber(s)", style={"color": "#999", "fontSize": "12px"}),
    ]


def _render_channel_alert_events(record_dict: dict) -> list:
    events = record_dict.get("_alert_events") or []
    if not events:
        return []
    rows = []
    for ev in events:
        state = ev.get("state", "—")
        visitor = ev.get("visitor_name") or "—"
        created = ev.get("triggered_at", "")
        if isinstance(created, (datetime, date)):
            created = created.strftime("%d/%m/%Y %H:%M")
        rows.append(
            html.Tr([
                html.Td(html.Span(state.upper(), className="badge", style={
                    "background": "#e59620" if state == "pending" else "#17976e" if state == "resolved" else "#de5c52" if state == "denied" else "#64748b",
                    "color": "#fff", "fontSize": "10px"
                }), style={"fontSize": "13px"}),
                html.Td(visitor, style={"fontSize": "13px"}),
                html.Td(created, style={"fontSize": "13px"}),
            ])
        )
    return [
        html.Hr(style={"margin": "4px 0 12px", "opacity": "0.2"}),
        html.H6("Recent Alert Events", style={"fontWeight": "700", "color": "#15304f", "fontSize": "14px", "marginBottom": "8px"}),
        dbc.Table([
            html.Thead(html.Tr([
                html.Th("State", style={"fontSize": "12px"}),
                html.Th("Visitor", style={"fontSize": "12px"}),
                html.Th("Triggered", style={"fontSize": "12px"}),
            ])),
            html.Tbody(rows),
        ], bordered=False, striped=True, style={"fontSize": "13px"}),
        html.Small(f"{len(events)} most recent event(s)", style={"color": "#999", "fontSize": "12px"}),
    ]


def _master_form_states() -> list:
    from app.services.kpi_rule_links_service import get_states
    return [(c, n) for c, n in get_states().items() if c != "ALL"]


def _master_form_constitutions() -> list:
    from app.services.society_service import CONSTITUTION_LABELS
    return list(CONSTITUTION_LABELS.items())


def render_form_master_society_new() -> html.Div:
    """Dedicated form to create a new society from the master portal."""
    return html.Div([
        dbc.Form([
            dbc.Row([
                dbc.Col([
                    dbc.Label("Society Name", html_for="new-society-name", style={"fontSize":"11px", "fontWeight":"700"}),
                    dbc.Input(id={"type": "form-field", "entity": "master_society", "field": "name"}, type="text", placeholder="Enter society name", style={"fontSize":"12px"}),
                ], width=12, className="mb-3"),
                dbc.Col([
                    dbc.Label("Society Address", html_for="new-society-address", style={"fontSize":"11px", "fontWeight":"700"}),
                    dbc.Input(id={"type": "form-field", "entity": "master_society", "field": "address"}, type="text", placeholder="Enter society address", style={"fontSize":"12px"}),
                ], width=12, className="mb-3"),
                dbc.Col([
                    dbc.Label("PAN Number", html_for="new-society-pan", style={"fontSize":"11px", "fontWeight":"700"}),
                    dbc.Input(id={"type": "form-field", "entity": "master_society", "field": "pan"}, type="text", placeholder="Enter PAN number", style={"fontSize":"12px"}),
                ], width=12, className="mb-3"),
                dbc.Col([
                    dbc.Label("Registration Number", html_for="new-society-reg-num", style={"fontSize":"11px", "fontWeight":"700"}),
                    dbc.Input(id={"type": "form-field", "entity": "master_society", "field": "registration"}, type="text", placeholder="Enter registration number", style={"fontSize":"12px"}),
                ], width=12, className="mb-3"),
                dbc.Col([
                    dbc.Label("Registration Certificate (scan/PDF)", html_for="new-society-reg-cert", style={"fontSize":"11px", "fontWeight":"700"}),
                    dcc.Upload(
                        id={"type": "reg-cert-upload", "entity": "master_society", "field": "registration_certificate"},
                        children=html.Div([html.I(className="fas fa-cloud-upload-alt me-1"), "Upload / Drop"], style={"fontSize": "12px"}),
                        style={
                            "flex": "1", "height": "42px", "lineHeight": "42px",
                            "borderWidth": "2px", "borderStyle": "dashed",
                            "borderRadius": "10px", "textAlign": "center",
                            "borderColor": "#667eea", "background": "rgba(102,126,234,0.04)",
                            "cursor": "pointer",
                        },
                        multiple=False, accept=".pdf,.png,.jpg,.jpeg",
                    ),
                    html.Div(id={"type": "reg-cert-preview", "entity": "master_society", "field": "registration_certificate"}, style={"fontSize":"11px","marginTop":"4px"}),
                    dcc.Store(id={"type": "reg-cert-store", "entity": "master_society", "field": "registration_certificate"}, storage_type="memory"),
                ], width=12, className="mb-3"),
                # State, Constitution (regime) and the registration certificate are the
                # society's own onboarding/setup-wizard steps, not the master's.
                dbc.Col([
                    dbc.Label("Plan", html_for="new-society-plan", style={"fontSize":"11px", "fontWeight":"700"}),
                    dbc.Select(id={"type": "form-field", "entity": "master_society", "field": "plan"},
                               options=[
                                   {"label": "Free", "value": "Free"},
                                   {"label": "9Apts", "value": "9Apts"},
                                   {"label": "99Apts", "value": "99Apts"},
                                   {"label": "999Apts", "value": "999Apts"},
                                   {"label": "Unlimited", "value": "unlimited"}
                               ], value="Free", style={"fontSize":"12px"}),
                ], width=12, className="mb-3"),
                dbc.Col([
                    dbc.Label("Validity Date", html_for="new-society-validity", style={"fontSize":"11px", "fontWeight":"700"}),
                    dcc.DatePickerSingle(
                        id={"type": "form-field-date", "entity": "master_society", "field": "validity_date"},
                        display_format="DD/MM/YYYY",
                        style={"fontSize":"12px", "borderRadius": "10px"},
                    ),
                ], width=12, className="mb-3"),
                dbc.Col([
                    dbc.Label("Admin Email (Username)", html_for="new-society-email", style={"fontSize":"11px", "fontWeight":"700"}),
                    dbc.Input(id={"type": "form-field", "entity": "master_society", "field": "admin_username"}, type="email", placeholder="admin@society.com", style={"fontSize":"12px"}),
                ], width=12, className="mb-3"),
                dbc.Col([
                    dbc.Label("Admin Password", html_for="new-society-password", style={"fontSize":"11px", "fontWeight":"700"}),
                    dbc.Input(id={"type": "form-field", "entity": "master_society", "field": "admin_password"}, type="password", placeholder="Min 8 characters", style={"fontSize":"12px"}),
                ], width=12, className="mb-3"),
                dbc.Col([
                    dbc.Button([html.I(className="fas fa-plus me-2"), "Create Society"], 
                               id={"type": "form-submit", "entity": "master_society", "card_id": "form_master_society_new"}, 
                               color="primary", className="w-100", style={"borderRadius":"8px", "fontWeight":"600"}),
                ], width=12),
            ]),
        ], className="p-2"),
    ])

def _channel_visitor_fields():
    """Shown for channel type Visitor. Channel Name is the visitor's name, Identifier the vehicle number."""
    import dash_bootstrap_components as dbc
    from dash import html

    from app.services import visitor_flow as vf

    def fid(field):
        return {"type": "form-field", "entity": "channel", "field": field}

    def col(label, control, width):
        return dbc.Col([dbc.Label(label), control], md=width, xs=12)

    return [
        dbc.Alert("Creates a gate-pass QR for your guest. Channel Name is the guest's name and Identifier is the "
                  "vehicle number. No channel or login is created; the recurring switch is ignored.",
                  color="light", style={"fontSize": "12px"}),
        dbc.Row([
            col("Pass validity", dbc.Select(id=fid("pass_type"), value=vf.PASS_ONE_TIME,
                options=[{"label": v, "value": k} for k, v in vf.PASS_TYPES.items()]), 6),
            col("Visit date", dbc.Input(id=fid("visit_date"), type="date"), 3),
            col("Valid until (period)", dbc.Input(id=fid("valid_until"), type="date"), 3),
        ], className="mb-2"),
        dbc.Row([
            col("From time", dbc.Input(id=fid("visit_time_from"), type="time"), 3),
            col("To time", dbc.Input(id=fid("visit_time_to"), type="time"), 3),
        ], className="mb-3"),
    ]


def render_form_channel_new(society_id: int | None = None, apartment_options: list | None = None, caller_apartment_id: int | None = None) -> html.Div:
    """
    Dedicated New Channel form for the drilldown system.
    Uses generic form-field pattern so handle_form_submit in
    drilldown_callbacks.py processes the submission.
    """
    import dash_bootstrap_components as dbc
    from dash import html

    apartment_options = apartment_options or []
    is_locked_apartment = bool(caller_apartment_id)

    return dbc.Card([
        dbc.CardHeader(html.H6("Create New Channel", style={"fontWeight": "700", "margin": 0})),
        dbc.CardBody([
            dbc.Alert(
                [html.I(className="fas fa-info-circle me-2"),
                 "New channels start active and can receive alerts right away."],
                color="info",
                style={"fontSize": "12px", "fontWeight": "600", "padding": "8px 12px",
                       "borderRadius": "8px", "marginBottom": "12px"},
            ),
            dcc.Input(id={"type": "form-entity-pk", "entity": "channel"}, type="hidden", value=""),
            dbc.Row([
                dbc.Col([
                    dbc.Label("Channel Type"),
                    dcc.Dropdown(
                        id={"type": "form-field", "entity": "channel", "field": "channel_type"},
                        options=[
                            {"label": "School Bus", "value": "school_bus"},
                            {"label": "Taxi", "value": "taxi"},
                        ] + ([{"label": "Visitor (QR pass only)", "value": "visitor"}] if is_locked_apartment else []),
                        value="school_bus",
                        clearable=False,
                        style={"fontSize": "13px"},
                    ),
                ], width=4),
                dbc.Col([
                    dbc.Label("Channel Name"),
                    dcc.Input(
                        id={"type": "form-field", "entity": "channel", "field": "name"},
                        type="text",
                        placeholder="e.g. DPS Bus #12 or Uber Taxi",
                        style={"fontSize": "13px"},
                    ),
                ], width=5),
                dbc.Col([
                    dbc.Label("Identifier (Reg # / Ref)"),
                    dcc.Input(
                        id={"type": "form-field", "entity": "channel", "field": "identifier"},
                        type="text",
                        placeholder="e.g. MH-02-1234",
                        style={"fontSize": "13px"},
                    ),
                ], width=3),
            ], className="mb-3"),
            dbc.Row([
                dbc.Col([
                    dbc.Label("Target Apartment (required for Taxi / Visitor)"),
                    dcc.Dropdown(
                        id={"type": "form-field", "entity": "channel", "field": "apartment_id"},
                        options=apartment_options,
                        value=caller_apartment_id if is_locked_apartment else None,
                        placeholder="Select flat…" if not is_locked_apartment else "Your flat (locked)",
                        clearable=not is_locked_apartment,
                        disabled=is_locked_apartment,
                        style={"fontSize": "13px"},
                    ),
                ], width=12),
            ], className="mb-3"),
            html.Div(_channel_visitor_fields(), id="channel-visitor-fields", style={"display": "none"}),
            dbc.Row([
                dbc.Col([
                    dbc.Switch(
                        id={"type": "form-field", "entity": "channel", "field": "is_recurring"},
                        label="Recurring Channel (ON = Daily Recurring | OFF = One-Time / Per-Day)",
                        value=True,
                    ),
                ], width=8),
                dbc.Col([
                    dbc.Button("Create Channel", id={"type": "form-submit", "entity": "channel", "card_id": "form_channel_new"},
                               color="primary", className="w-100",
                               style={"borderRadius": "8px", "fontWeight": "600"}),
                ], width=4),
            ]),
        ]),
    ], className="mb-4", style={"borderRadius": "12px", "boxShadow": "0 2px 8px rgba(0,0,0,0.05)"})


# ════════════════════════════════════════════════════════════════════════════
# FUND MANAGEMENT CARD — Admin-only Capital/Reserve/Sinking/Repair/Corpus fund utilization
# Per UP AOA 2010 / Model Bye-Laws:
#   - Capital Account (3000): Share subscriptions, entrance fees → Capital expenditure, loan repayment (General Body)
#   - Reserve Fund (3200): 25% surplus, entrance fees, common profits → Unforeseen expenses (General Body)
#   - Sinking Fund (3210): Member contributions → Major structural repairs, lift/DG replacement (General Body)
#   - Repair & Maintenance Fund (3220): Member contributions → Routine common area maintenance (Managing Committee)
#   - Corpus Fund (3230): Builder handover (RERA) → ONLY INTEREST usable, principal inviolable (General Body)
# ════════════════════════════════════════════════════════════════════════════

def render_fund_management_card(
    fund_balances: list, utilization_log: list, error: str | None = None,
    expense_accounts: list | None = None, society_name: str = "Society",
    income_accounts: list | None = None, fund_mappings: list | None = None,
    appropriation_log: list | None = None, bank_account_options: list | None = None,
) -> html.Div:
    """
    Admin-only card for viewing fund balances, utilizing funds, routing fund
    contributions to a specific bank account, and appropriating accrued
    income into a fund.

    fund_balances: list of dicts with {acc_id, name, balance, fund_type}
    utilization_log: list of fund_utilizations records
    expense_accounts: list of Dr accounts for expense/bank dropdown
    income_accounts: Cr income accounts with their unappropriated balance
    fund_mappings: one row per fund, with its mapped bank account if any
    appropriation_log: recent income -> fund appropriations
    """
    color = "#15304f"

    # Funds are resolved dynamically by name in loaders.get_fund_balances
    # (ILIKE '%Equity%' subtree walk) rather than by a hardcoded account-id
    # list, so approval/purpose metadata is looked up the same way — by
    # matching the account's real name — instead of an id-keyed dict, which
    # broke the moment the real chart of accounts didn't match the
    # hardcoded ids (see fund_management_callbacks.py's resolve_fund_type_info
    # docstring for the full history).
    #
    # Every table and option list below comes from the SAME builders the
    # Reload Data / Submit callbacks use. This card used to hand-roll its
    # own balances table and utilization log, which meant the FIRST render
    # of the card showed a gross "Available Balance" with no statutory-lock
    # column at all, and switching to the drawable/locked presentation the
    # moment anyone clicked Reload Data — two different tables, one card.
    from app.dash_apps.callbacks.fund_management_callbacks import (
        build_appropriation_fund_options,
        build_appropriation_log_table,
        build_balances_table,
        build_fund_bank_mapping_rows,
        build_fund_options,
        build_income_source_options,
        build_log_table,
    )

    header = html.Div([
        html.Div(html.I(className="fas fa-coins", style={"color": "#fff", "fontSize": "16px"}),
                 style={"width": "38px", "height": "38px", "borderRadius": "10px",
                        "background": f"linear-gradient(135deg,{color},{color}aa)",
                        "display": "flex", "alignItems": "center", "justifyContent": "center", "marginRight": "12px"}),
        html.Div([
            html.Strong("Fund Management", style={"fontSize": "14px"}),
            html.Div("Admin only — Utilize / route / appropriate Capital, Reserve, Sinking, Repair and Corpus funds",
                     style={"fontSize": "11px", "color": "#999"}),
        ]),
    ], style={"padding": "12px 16px", "display": "flex", "alignItems": "center",
              "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"})

    if error:
        return html.Div([
            header,
            html.Div(dbc.Alert([html.I(className="fas fa-exclamation-triangle me-2"), error], color="warning", style={"borderRadius": "10px"}), style={"padding": "16px"}),
        ], style={"borderRadius": "16px", "border": f"1px solid {color}22", "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})

    # Fund balances table — same builder the Reload Data button uses.
    balances_table = html.Div(
        build_balances_table(fund_balances or []),
        id="fund-mgmt-balances-table",
    )

    # Utilization form. Options built via the SAME build_fund_options() the
    # Refresh/Submit callbacks use (fund_management_callbacks.py), instead of
    # a second hand-rolled filter here — the two independently duplicated
    # option-lists previously disagreed on lock/disabled formatting (see that
    # module's fund_drawable_amount docstring for the earlier incident where
    # the table and dropdown disagreed on what was "available"). A single
    # source of truth means the very first render of the card looks exactly
    # like the render after clicking "Reload Data".
    fund_options = build_fund_options(fund_balances or [])

    # Expense/Bank account options (Dr accounts) - pre-populated from drilldown callback
    expense_account_options = [{"label": f"{a.get('name')} ({a.get('account_code')})", "value": str(a.get('id'))} for a in (expense_accounts or [])]

    # An empty dropdown with no explanation reads as broken/stuck ("selector
    # not loading") rather than as the true state — a fund only has options
    # once a fund account exists AND carries a balance, which is the normal
    # state for a newly onboarded society or one with no bank account set up
    # yet. Surface the actual reason instead of an unexplained blank list.
    fund_hint = None
    if not fund_options:
        if not fund_balances:
            fund_hint = "No fund accounts found under Equity for this society."
        else:
            fund_hint = "No fund currently carries a balance — nothing to utilize yet."
    expense_hint = None
    if not expense_account_options:
        expense_hint = "No bank account is set up yet — add one under Bank Accounts first."

    # ── Appropriate income → fund ─────────────────────────────────────────
    income_options = build_income_source_options(income_accounts or [])
    appropr_fund_options = build_appropriation_fund_options(fund_balances or [])
    income_hint = None
    if income_accounts is None:
        income_hint = "Loading income accounts…"
    elif not income_options:
        income_hint = "No Cr-natured income accounts found under Income."
    elif not any(not o.get("disabled") for o in income_options):
        income_hint = ("No unappropriated income is available yet — a fund's "
                       "interest is credited here once it is earned.")

    appropr_form = html.Div([
        html.Hr(style={"margin": "16px 0"}),
        html.H6("Appropriate Income to Fund (Admin Only)", style={"fontWeight": "700", "marginBottom": "4px", "color": color}),
        html.P(
            "Moves accrued income — typically the interest a locked fund earns — "
            "into a fund as a book entry (Dr income / Cr fund). No cash moves: "
            "the money is already in the bank from when the interest was credited. "
            "This is the only route for that transfer, because fund utilization "
            "refuses an income account on its debit side.",
            style={"fontSize": "11px", "color": "#666", "marginBottom": "12px", "lineHeight": "1.5"},
        ),
        dbc.Row([
            dbc.Col([
                dbc.Label("From Income Account *"),
                dcc.Dropdown(
                    id="fund-mgmt-appropr-income-select",
                    options=income_options,
                    placeholder="Select income account to appropriate from...",
                    clearable=False,
                    style={"fontSize": "13px"},
                ),
                html.Small(income_hint, style={"fontSize": "10.5px", "color": "#b8860b", "display": "block", "marginTop": "3px"}) if income_hint else None,
            ], width=5),
            dbc.Col([
                dbc.Label("To Fund *"),
                dcc.Dropdown(
                    id="fund-mgmt-appropr-fund-select",
                    options=appropr_fund_options,
                    placeholder="Select destination fund...",
                    clearable=False,
                    style={"fontSize": "13px"},
                ),
            ], width=4),
            dbc.Col([
                dbc.Label("Amount *"),
                dbc.Input(id="fund-mgmt-appropr-amount-input", type="number",
                          step="0.01", min="0.01", placeholder="₹",
                          style={"fontSize": "13px"}),
            ], width=3),
        ], className="g-2 mb-3"),
        dbc.Row([
            dbc.Col([
                dbc.Label("Particulars *"),
                dbc.Textarea(
                    id="fund-mgmt-appropr-particulars",
                    placeholder="e.g., Corpus Fund interest for FY 2026-27 appropriated to Repair & Maintenance Fund...",
                    style={"minHeight": "60px", "fontSize": "13px", "fontFamily": "inherit"},
                ),
            ], width=8),
            dbc.Col([
                dbc.Label("Approval Reference"),
                dbc.Input(id="fund-mgmt-appropr-approval-ref", type="text",
                          placeholder="GB/MC Resolution #", style={"fontSize": "13px"}),
                dbc.Label("Approval Date", style={"marginTop": "8px"}),
                dcc.DatePickerSingle(
                    id="fund-mgmt-appropr-approval-date",
                    display_format="YYYY-MM-DD",
                    style={"width": "100%", "fontSize": "13px"},
                ),
            ], width=4),
        ], className="g-2 mb-3"),
        dbc.Button(
            [html.I(className="fas fa-arrow-right me-2"), "Appropriate to Fund"],
            id="fund-mgmt-appropr-btn-submit",
            n_clicks=0,
            color="primary",
            style={"borderRadius": "8px", "fontWeight": "600", "fontSize": "13px"},
        ),
        html.Div(id="fund-mgmt-appropr-toast", style={"marginTop": "12px"}),
    ], style={"padding": "16px", "background": "#f7fafc", "borderRadius": "10px", "marginTop": "16px"})

    # ── Fund → bank account routing ───────────────────────────────────────
    mapping_section = html.Div([
        html.Hr(style={"margin": "16px 0"}),
        html.H6("Fund Deposit Routing", style={"fontWeight": "700", "marginBottom": "4px", "color": color}),
        html.P(
            "Where each fund's contributions are banked. A fund with no mapping "
            "receives its money in the society's primary bank account. Set a "
            "destination to keep a fund's money in a separately-held account or "
            "FD — and clear a mapping to put it back.",
            style={"fontSize": "11px", "color": "#666", "marginBottom": "12px", "lineHeight": "1.5"},
        ),
        html.Div(
            build_fund_bank_mapping_rows(fund_mappings or [], bank_account_options or []),
            id="fund-mgmt-map-table",
        ),
        dbc.Button(
            [html.I(className="fas fa-save me-2"), "Save Routing"],
            id="fund-mgmt-map-save-btn",
            n_clicks=0,
            color="primary",
            style={"borderRadius": "8px", "fontWeight": "600", "fontSize": "12px", "marginTop": "10px"},
        ),
        html.Div(id="fund-mgmt-map-toast", style={"marginTop": "12px"}),
    ], style={"padding": "16px", "background": "#fafbfc", "borderRadius": "10px", "marginTop": "16px"})

    form = html.Div([
        html.Hr(style={"margin": "16px 0"}),
        html.H6("Utilize Fund (Admin Only)", style={"fontWeight": "700", "marginBottom": "12px", "color": color}),
        dbc.Row([
            dbc.Col([
                dbc.Label("Select Fund *"),
                dcc.Dropdown(
                    id="fund-mgmt-fund-select",
                    options=fund_options,
                    placeholder="Select fund to utilize...",
                    clearable=False,
                    style={"fontSize": "13px"},
                ),
                html.Small(fund_hint, style={"fontSize": "10.5px", "color": "#b8860b", "display": "block", "marginTop": "3px"}) if fund_hint else None,
            ], width=4),
            dbc.Col([
                dbc.Label("Expense / Bank Account *"),
                dcc.Dropdown(
                    id="fund-mgmt-expense-select",
                    options=expense_account_options,
                    placeholder="Select expense/bank account...",
                    clearable=False,
                    style={"fontSize": "13px"},
                ),
                html.Small(expense_hint, style={"fontSize": "10.5px", "color": "#b8860b", "display": "block", "marginTop": "3px"}) if expense_hint else None,
            ], width=4),
            dbc.Col([
                dbc.Label("Mode"),
                dcc.Dropdown(
                    id="fund-mgmt-mode-select",
                    options=[{"label": m.capitalize(), "value": m} for m in ["bank", "cheque", "upi", "transfer", "cash"]],
                    value="bank",
                    clearable=False,
                    style={"fontSize": "13px"},
                ),
            ], width=4),
        ], className="g-2 mb-3"),
        dbc.Row([
            dbc.Col([
                dbc.Label("Amount *"),
                dbc.Input(id="fund-mgmt-amount-input", type="number", step="0.01", min="0.01", placeholder="₹", style={"fontSize": "13px"}),
            ], width=3),
            dbc.Col([
                dbc.Label("Cheque/Ref No (if applicable)"),
                dbc.Input(id="fund-mgmt-cheque-input", type="text", placeholder="Cheque/Ref #", style={"fontSize": "13px"}),
            ], width=4),
            dbc.Col([
                dbc.Label("Transaction ID (optional)"),
                dbc.Input(id="fund-mgmt-trx-input", type="text", placeholder="Bank ref / UPI ref", style={"fontSize": "13px"}),
            ], width=5),
        ], className="g-2 mb-3"),
        dbc.Row([
            dbc.Col([
                dbc.Label("Approval Reference *"),
                dbc.Input(id="fund-mgmt-approval-ref", type="text", placeholder="GB/MC Resolution #", style={"fontSize": "13px"}),
                html.Small("Admin can create a Poll for General Body approval", className="form-text text-muted", style={"fontSize": "11px", "marginTop": "4px"}),
            ], width=6),
            dbc.Col([
                dbc.Label("Approval Date *"),
                dcc.DatePickerSingle(
                    id="fund-mgmt-approval-date",
                    display_format="YYYY-MM-DD",
                    style={"width": "100%", "fontSize": "13px"},
                ),
            ], width=6),
        ], className="g-2 mb-3"),
        dbc.Row([
            dbc.Col([
                dbc.Label("Particulars *"),
                dbc.Textarea(
                    id="fund-mgmt-particulars",
                    placeholder="Description of fund usage (e.g., Lift replacement, Common area painting, Legal fees)...",
                    style={"minHeight": "80px", "fontSize": "13px", "fontFamily": "inherit"},
                ),
            ], width=12),
        ], className="mb-3"),
        dbc.Button(
            [html.I(className="fas fa-arrow-right me-2"), "Utilize Fund"],
            id="fund-mgmt-btn-submit",
            n_clicks=0,
            color="primary",
            style={"borderRadius": "8px", "fontWeight": "600", "fontSize": "13px"},
        ),
        dbc.Button(
            [html.I(className="fas fa-sync me-2"), "Reload Data"],
            id="fund-mgmt-refresh-btn",
            n_clicks=0,
            color="secondary",
            outline=True,
            style={"borderRadius": "8px", "fontWeight": "600", "fontSize": "12px", "marginLeft": "8px"},
        ),
        html.Div(id="fund-mgmt-toast", style={"marginTop": "12px"}),
    ], style={"padding": "16px", "background": "#fafbfc", "borderRadius": "10px", "marginTop": "16px"})

    # Utilization log — same builder the callbacks use, so the first render
    # and the post-submit render are the same table.
    log_table = html.Div(
        build_log_table(utilization_log or []),
        id="fund-mgmt-log-table",
    )

    body = html.Div([
        html.H6("Fund Balances", style={"fontWeight": "700", "marginBottom": "8px", "color": color, "marginTop": "8px"}),
        balances_table,
        form,
        appropr_form,
        mapping_section,
        html.Hr(style={"margin": "16px 0"}),
        html.H6("Recent Utilizations (Last 20)", style={"fontWeight": "700", "marginBottom": "8px", "color": color}),
        log_table,
        html.Hr(style={"margin": "16px 0"}),
        html.H6("Recent Income → Fund Appropriations (Last 20)", style={"fontWeight": "700", "marginBottom": "8px", "color": color}),
        html.Div(
            build_appropriation_log_table(appropriation_log or []),
            id="fund-mgmt-appropr-log-table",
        ),
    ], style={"padding": "16px"})

    return html.Div([
        header,
        body,
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22", "boxShadow": f"0 10px 30px {color}18", "overflow": "hidden"})



# ════════════════════════════════════════════════════════════════════════════
# TO DO TASKS — the reject form and the guard's cash hand-over form
# ════════════════════════════════════════════════════════════════════════════

def _td_row(label, control, hint=None):
    return dbc.Row([
        dbc.Col(dbc.Label(label, style={"fontSize": "12px", "fontWeight": "500", "color": "#555"}), width=5,
                style={"paddingTop": "6px"}),
        dbc.Col([control, html.Div(hint, style={"fontSize": "11px", "color": "#7d8ea3", "marginTop": "4px"})
                 if hint else None], width=7),
    ], className="mb-2")


def _td_shell(title, icon, color, subtitle, rows, submit):
    return html.Div([
        html.Div([
            html.Div(html.I(className=f"fas {icon}", style={"color": "#fff", "fontSize": "16px"}),
                     style={"width": "38px", "height": "38px", "borderRadius": "10px",
                            "background": f"linear-gradient(135deg,{color},{color}aa)", "display": "flex",
                            "alignItems": "center", "justifyContent": "center", "marginRight": "12px"}),
            html.Div([html.Strong(title, style={"fontSize": "14px"}),
                      html.Div(subtitle, style={"fontSize": "11px", "color": "#7d8ea3"})]),
        ], style={"display": "flex", "alignItems": "center", "padding": "12px 16px",
                  "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"}),
        html.Div([*rows, submit], style={"padding": "16px"}),
    ], style={"borderRadius": "16px", "border": f"1px solid {color}22", "boxShadow": f"0 10px 30px {color}18",
              "overflow": "hidden", "maxWidth": "560px"})


def render_todo_reject_card(prefill: dict) -> html.Div:
    """Reject a payment that is waiting to be verified. A reason is required; a bounce penalty is offered only for an
    owner's payment (it becomes a charge on the flat)."""
    prefill = prefill or {}
    owner_payment = str(prefill.get("title") or "").lower().startswith("verify owner payment")
    entity = "todo_reject"
    rows = [
        dcc.Input(id={"type": "form-field", "entity": entity, "field": "task_key"}, type="hidden",
                  value=str(prefill.get("task_key") or "")),
        _td_row("Reason *", dbc.Textarea(id={"type": "form-field", "entity": entity, "field": "reason"}, value="", rows=3,
                                          placeholder="Why is this payment being rejected?",
                                          style={"fontSize": "13px", "borderRadius": "10px"})),
    ]
    if owner_payment:
        rows.append(_td_row("Bounce penalty ₹ (optional)", dbc.Input(
            id={"type": "form-field", "entity": entity, "field": "penalty_amount"}, type="number", min=0, step=0.01,
            value="", placeholder="0", style={"fontSize": "13px", "borderRadius": "10px"}),
            "Charged to the flat as a new bill. It cannot be more than the amount claimed."))
    submit = dbc.Button([html.I(className="fas fa-times me-2"), "Reject payment"],
                        id={"type": "form-submit", "entity": entity, "card_id": "form_todo_reject"}, n_clicks=0,
                        color="danger", className="mt-3 w-100", style={"borderRadius": "12px", "fontWeight": "700"})
    return _td_shell("Reject payment", "fa-times", "#d9534f", str(prefill.get("detail") or ""), rows, submit)


def render_reverse_entry_card(prefill: dict) -> html.Div:
    """Start a reversal of a receipt or expense: the maker states WHY (10+ characters). The checker then signs it in To Do."""
    prefill = prefill or {}
    entity = "reverse_entry"
    rows = [
        dcc.Input(id={"type": "form-field", "entity": entity, "field": "target"}, type="hidden",
                  value=str(prefill.get("target") or "")),
        dcc.Input(id={"type": "form-field", "entity": entity, "field": "target_pk"}, type="hidden",
                  value=str(prefill.get("target_pk") or "")),
        _td_row("Reason *", dbc.Textarea(id={"type": "form-field", "entity": entity, "field": "reason"}, value="", rows=3,
                                          placeholder="Why is this entry being reversed? (at least 10 characters)",
                                          style={"fontSize": "13px", "borderRadius": "10px"}),
                "A checker will review it and sign with their password. Nothing is reversed until they do."),
    ]
    submit = dbc.Button([html.I(className="fas fa-rotate-left me-2"), "Request reversal"],
                        id={"type": "form-submit", "entity": entity, "card_id": "form_reverse_entry"}, n_clicks=0,
                        color="danger", className="mt-3 w-100", style={"borderRadius": "12px", "fontWeight": "700"})
    return _td_shell("Reverse entry", "fa-rotate-left", "#d9534f", str(prefill.get("detail") or ""), rows, submit)


def render_check_decide_card(prefill: dict) -> html.Div:
    """A checker approves (password-confirmed) or refuses (with a reason) a reversal or a non-financial check."""
    prefill = prefill or {}
    entity = "check_decide"
    rows = [
        dcc.Input(id={"type": "form-field", "entity": entity, "field": "task_key"}, type="hidden",
                  value=str(prefill.get("task_key") or "")),
        _td_row("Decision *", dbc.RadioItems(
            id={"type": "form-field", "entity": entity, "field": "decision"}, value="approve",
            options=[{"label": "Approve", "value": "approve"}, {"label": "Refuse", "value": "refuse"}],
            inline=True)),
        _td_row("Password (to approve)", dbc.Input(
            id={"type": "form-field", "entity": entity, "field": "password"}, type="password", value="",
            autoComplete="current-password", style={"fontSize": "13px", "borderRadius": "10px"}),
            "Your signature: re-enter your login password."),
        _td_row("Reason (to refuse)", dbc.Textarea(
            id={"type": "form-field", "entity": entity, "field": "reason"}, value="", rows=2,
            style={"fontSize": "13px", "borderRadius": "10px"}), "At least 5 characters."),
    ]
    submit = dbc.Button([html.I(className="fas fa-signature me-2"), "Sign decision"],
                        id={"type": "form-submit", "entity": entity, "card_id": "form_check_decide"}, n_clicks=0,
                        color="primary", className="mt-3 w-100", style={"borderRadius": "12px", "fontWeight": "700"})
    return _td_shell(str(prefill.get("title") or "Check"), "fa-signature", "#1d74d8", str(prefill.get("detail") or ""),
                     rows, submit)


def render_cash_handover_card(prefill: dict) -> html.Div:
    """A guard hands over the cash collected on a shift. The guard counts it and declares the amount; the expected
    total is deliberately not shown here, so the comparison is a real check and not an echo."""
    from datetime import date as _date
    prefill = prefill or {}
    entity = "cash_handover"
    rows = [
        _td_row("Shift date *", dbc.Input(id={"type": "form-field", "entity": entity, "field": "shift_date"}, type="date",
                                           value=str(prefill.get("shift_date") or _date.today().isoformat())[:10],
                                           style={"fontSize": "13px", "borderRadius": "10px"})),
        _td_row("Cash in hand ₹ *", dbc.Input(id={"type": "form-field", "entity": entity, "field": "declared_cash"},
                                               type="number", min=0, step=0.01, value="", placeholder="Count it, then enter it",
                                               style={"fontSize": "13px", "borderRadius": "10px"}),
                "Enter 0 if you took no cash."),
        _td_row("Note", dbc.Textarea(id={"type": "form-field", "entity": entity, "field": "note"}, value="", rows=2,
                                      style={"fontSize": "13px", "borderRadius": "10px"})),
    ]
    submit = dbc.Button([html.I(className="fas fa-hand-holding-usd me-2"), "Hand over"],
                        id={"type": "form-submit", "entity": entity, "card_id": "form_cash_handover_new"}, n_clicks=0,
                        color="primary", className="mt-3 w-100", style={"borderRadius": "12px", "fontWeight": "700"})
    return _td_shell("Hand over cash", "fa-hand-holding-usd", "#1d74d8", str(prefill.get("detail") or ""), rows, submit)
