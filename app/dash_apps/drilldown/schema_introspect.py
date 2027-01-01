# app/dash_apps/drilldown/schema_introspect.py
"""
Live Schema Introspection
==========================
Builds entity metadata directly from information_schema / pg_catalog.

Key v3 changes:
  - accounts.category REMOVED — categorisation is via acc_id + drcr_account
  - New entities: receivables, payables, assets
  - apt_charges: apt_maintenance_acc_id / apt_interest_acc_id rendered
    as account dropdowns (options_from injected manually, not from FK)
  - assets: acc_id is the asset-class account (NULL/empty drcr)
"""

from __future__ import annotations

import re

from database.db_manager import db

# Physical table backing each app-level entity key.
ENTITY_TABLE_MAP: dict[str, str] = {
    "apartments":   "apartments",
    "vendors":      "vendors",
    "security":     "security_staff",
    "events":       "events",
    "concerns":     "concerns",
    "gate_logs":    "gate_access",
    "receipts":     "receipts",
    "expenses":     "expenses",
    "cashbook":     "transactions",
    "receivables":  "receivables",
    "payables":     "payables",
    "assets":       "assets",
    "active_assets": "assets",
    "societies":    "societies",
    # master_societies is a distinct list entity (Master dashboard's plan-
    # breakdown KPIs), backed by a joined query with an extra
    # apartment_count column (see loaders.py + _MASTER_SOCIETIES_LIST_COLUMNS
    # below, which overrides list_columns rather than using the full
    # introspected societies column list). It has no dedicated
    # form_master_society_edit — see NO_EDIT_ACTION — rows drill into the
    # real profile_society/form_society_edit instead (registry.py's
    # list_master_societies -> profile_society mapping).
    "master_societies": "societies",
    "accounts":     "accounts",
    "apt_charges":  "apt_charges_fines_basis",
    "ven_charges":  "ven_charges_fines_basis",
    "attendance":   "gate_access",              # ← added (security shifts)
    "security_roster": "security_roster",
    "accountants": "users",
    "supervisors": "users",
    "staff": "users",
    "committee_bearers": "committee_offices",
    # (accountants / supervisors / staff / committee_bearers and the read-only registers are NOT introspected: users
    # carries password/PIN hashes, so their metadata is declared in drilldown/curated.py)
    "ledger":       "accounts",
    "polls":        "polls",
    "visitors":     "visitors",
    "event_ticket_items": "event_ticket_items",
    "event_tickets": "event_tickets",
    "patrol_locations": "patrol_locations",
    "apartment_users": "vw_apartment_users",
    "tds_rates": "tds_section_rates",
    "tds_section_rates": "tds_section_rates",
    # never registered here, so get_entity_meta()["channels"] never
    # existed and every Channels KPI card rendered a column-less/empty
    # list even after loaders.py grew a "channels" branch. See
    # NO_EDIT_ACTION and _COMPUTED_FIELDS below for the rest of the setup.
    "channels":     "alert_channels",
    "compliance_settings": "society_compliance_settings",
    "nocs":         "nocs",
}

# Columns that are system/PK/auth — never shown in lists.
_SYSTEM_COLUMNS = {
    "id", "society_id", "user_id", "created_at", "updated_at",
    "password_hash", "pin_hash", "pattern_hash", "linked_id",
    "created_by", "updated_by", "qr_payload", "qr_version",
    "confirmed_at", "confirmed_by", "last_printed_at", "last_emailed_at",
    "previous_hash","source_reference","reconciled_at","reconciled_by",
    # per-society QR signing secret — reversible ciphertext (see
    # secret_vault.py), not just a hash like the auth fields above, so an
    # accidental raw-text edit through the generic form could silently
    # corrupt it (breaking that society's QR signing) with no validation
    # in front of it. Only ever written via fn_complete_society_setup /
    # the Setup Wizard's own dedicated, validated flow.
    "stepup_password_hash",  # one-way hash of the step-up password
    # receivable-internal fields not shown in forms
    "interest_months_applied", "source_table", "source_id",
    # payment-internal
    "roster_id",
    # asset-internal
    "last_depreciation_date",
    # auto-generated grouping key
    "bill_group_id",
    # bank reconciliation — raw FK to bank_statement_lines; the matched
    # bank line's date/description/reference are shown via the Reconcile
    # picker modal instead of a bare id in the list/form
    "bank_statement_line_id",
}

# System columns that should still appear in profile cards (audit trail).
_PROFILE_VISIBLE_SYSTEM = {
    "created_at", "updated_at", "created_by", "updated_by", "qr_payload", "qr_version",
    "bank_statement_line_id","confirmed_at", "confirmed_by", "last_printed_at", "last_emailed_at",
    "previous_hash","source_reference","reconciled_at","reconciled_by"
}

# Entities with no Edit action (immutable ledger / read-only tabs).
# NOTE (2026-08): "polls" removed — Poll now supports Edit, but only
# while active with zero votes cast (guarded at the row level in
# renderers.py's action-button loop, and again server-side in
# fn_edit_poll). Poll uses its own hand-built form (form_poll_edit is
# intercepted in drilldown_callbacks.py, same as form_poll_new) rather
# than the generic schema-driven form, so it isn't affected by the
# schema-driven field list below.
NO_EDIT_ACTION = {
    "gate_logs", "cashbook", "receivables",
    "ledger",
    # Scan-only / event-managed entities: no CRUD forms, profile shown
    # read-only from the gate scan result.
    "visitors", "event_ticket_items", "event_tickets", "patrol_locations", "nocs",
    # Channel lifecycle (create / subscribe / trigger / approve-deny) all
    # go through dedicated, validated flows in channel_callbacks.py and
    # alert_service.py — notably the apartment_id requirement for
    # Taxi/Visitor channels. A generic schema-driven Edit form would let
    # society_id/apartment_id be changed without that validation, so
    # channels are view-only from the drilldown profile.
    "channels",
    # Edit goes through the real "societies" entity's profile/edit form.
}

# Image column names → rendered as image_upload in forms, image in profiles.
_IMAGE_COLUMNS = {
    "photo", "photo_url", "image", "logo",
    "owner_photo", "id_proof", "secretary_sign", "login_background",
    "license",   # vendors.license — confirmed to be an uploaded document/photo
    "payment_qr",  # societies.payment_qr — payment QR code image
}

# PostgreSQL type → form field type.
_PG_TYPE_MAP = {
    "character varying": "text",
    "character": "text",
    "text": "text",
    "integer": "number",
    "bigint": "number",
    "smallint": "number",
    "numeric": "number",
    "real": "number",
    "double precision": "number",
    "date": "date",
    "time without time zone": "time",
    "time with time zone": "time",
    "timestamp without time zone": "datetime",
    "timestamp with time zone": "datetime",
    "boolean": "select",
}

# FK columns whose human-readable alias is already in the row from the DB function.
_FK_HUMAN_ALIASES = {
    "apt_id": "flat_number",
    "ven_id": "vendor_name",
    "sec_id": "security_name",
    "acc_id": "account_name",
    "interest_acc_id": "interest_account_name",
    "vendor_id": "vendor_name",
    "security_id": "security_name",
    "apartment_id": "flat_number",
    "entity_id": "entity_name",
    "account_id": "account_name",
    "apt_maintenance_acc_id": "maintenance_account_name",
    "apt_interest_acc_id": "interest_account_name",
    "ven_pass_acc_id": "pass_account_name",
    "transaction_id": "Payment Gateway ID",
}

# Friendly label overrides for FK columns.
_FK_LABEL_OVERRIDES = {
    "PAN_number": "PAN Number",
    "TAN_number": "TAN Number",
    "apt_id": "Apartment",
    "ven_id": "Vendor",
    "sec_id": "Security",
    "acc_id": "Account",
    "interest_acc_id": "Interest Account",
    "vendor_id": "Vendor",
    "security_id": "Security",
    "apartment_id": "Apartment",
    "entity_id": "Linked Record",
    "assigned_to": "Assigned To",
    "confirmed_by": "Confirmed By",
    "disposed_by": "Disposed By",
    "reconciled_by": "Reconciled By",
    "bank_statement_line_id": "Matched Bank Line",
    "apt_maintenance_acc_id": "Maintenance Income Account",
    "apt_interest_acc_id": "Interest Income Account",
    "ven_pass_acc_id": "Pass Sale Account",
    # Society branding (2026-08) — these four drive every printed document's
    # letterhead (see app/dash_apps/callbacks/print_letterhead.py). Default
    # auto-labels ("Login Background", "Secretary Sign", "Payment Qr") didn't
    # make that dual purpose obvious, so admins editing the society profile
    # get clearer names for what each upload actually controls.
    "logo": "Society Logo (shown on every printed document)",
    "login_background": "Background Image (login screen + printed watermark)",
    "secretary_sign": "Secretary / Admin Signature (shown on every printed document)",
    "payment_qr": "Payment QR Code (for collecting dues via UPI)",
}

# Columns that are real table columns (so they are on the profile) but which the list loader never returns.
_LIST_ONLY_DROPS: dict[str, set] = {
    # (the NOC list is handled upstream: its loader selects revoked_at and revoked_by is hidden, task 1.11)
    "security": {"ptl_penalty"},
    # fn_asset_list returns none of these; accumulated_depreciation is never written (block-of-assets method).
    "active_assets": {"acc_id", "installation_date", "last_depreciation_date", "accumulated_depreciation"},
    "assets": {"acc_id", "installation_date", "last_depreciation_date", "accumulated_depreciation",
               "sale_acc_id", "disposed_by", "itc_claimed", "gst_disposal_liability", "disposed"},
}

# Computed / joined fields appended to profile/list from load_profile / load_list.
_COMPUTED_FIELDS: dict[str, list[dict]] = {
    "apartments": [
        {"label": "Pending Dues",  "field": "pending_dues",  "icon": "fa-rupee-sign"},
        {"label": "Overdue Dues",  "field": "overdue_dues",  "icon": "fa-exclamation-triangle"},
        {"label": "Gate Pass",     "field": "gate_pass",     "icon": "fa-qrcode",  "format": "gate_pass"},
        {"label": "NOC Eligible",  "field": "noc_eligible",  "icon": "fa-certificate", "format": "noc_eligible"},
    ],
    "vendors": [
        {"label": "Pass Expiry",   "field": "pass_expiry",   "icon": "fa-calendar-alt"},
        {"label": "Gate Pass",     "field": "gate_pass",     "icon": "fa-qrcode",  "format": "gate_pass"},
        {"label": "Active Passes", "field": "active_passes", "icon": "fa-id-card"},
        {"label": "PAN Number",    "field": "pan_number",    "icon": "fa-id-card"},
        {"label": "GSTIN",         "field": "gstin",         "icon": "fa-id-card"},
    ],
    "security": [
        {"label": "Shifts till date", "field": "shift_count",  "icon": "fa-clock", "format": "shift_count"},
        {"label": "Shifts This Month", "field": "shifts_this_month", "icon": "fa-calendar-check", "format": "number"},
        {"label": "Duty Status",      "field": "gate_pass",    "icon": "fa-shield-alt", "format": "duty_status"},
        {"label": "Salary Due",       "field": "salary_due",   "icon": "fa-rupee-sign"},
        {"label": "Salary Paid",      "field": "salary_paid",  "icon": "fa-check-circle"},
    ],
    "receivables": [
        {"label": "Residual",         "field": "residual",     "icon": "fa-balance-scale"},
        {"label": "Days Overdue",     "field": "days_overdue", "icon": "fa-clock"},
        {"label": "Account",          "field": "account_name", "icon": "fa-book"},
    ],
    "payables": [
        {"label": "Days Overdue",     "field": "days_overdue", "icon": "fa-clock"},
    ],
    "assets": [
        {"label": "Account",          "field": "account_name", "icon": "fa-book"},
    ],
    "gate_logs": [
        {"label": "Scanned-by",       "field": "scanned_by",   "icon": "fa-user-check"},
    ],
    "visitors": [
        {"label": "Flat",           "field": "flat_number", "icon": "fa-home"},
        {"label": "Owner",          "field": "owner_name",  "icon": "fa-user"},
    ],
    "event_tickets": [
        {"label": "Event",        "field": "event_title",   "icon": "fa-calendar-alt"},
    ],
    "event_ticket_items": [
        {"label": "Event",        "field": "event_title",   "icon": "fa-calendar-alt"},
        {"label": "Booking Ref",  "field": "booking_reference", "icon": "fa-ticket-alt"},
    ],
    "receipts": [
        {"label": "Initiated_by", "field": "initiated_by", "icon": "fa-user-pen"},
    ],


    # NOTE: apartment_id's human alias ("Apartment" -> flat_number) is
    # already resolved generically via _FK_HUMAN_ALIASES / _FK_LABEL_OVERRIDES
    # below, same as every other apartment_id FK column — no separate entry
    # needed here.
    "channels": [
        {"label": "Subscribers",     "field": "subscriber_count", "icon": "fa-users"},
        {"label": "Pending Alerts",  "field": "pending_count",   "icon": "fa-bell"},
        {"label": "Owner Name",      "field": "owner_name",      "icon": "fa-user"},
        {"label": "Owner Mobile",    "field": "owner_mobile",    "icon": "fa-phone"},
    ],
    "societies": [
        {"label": "Plan Status",       "field": "plan_status",       "icon": "fa-star"},
        {"label": "Total Apartments",  "field": "total_apartments",  "icon": "fa-building"},
        {"label": "Total Users",       "field": "total_users",       "icon": "fa-users"},
        {"label": "Total Receivables", "field": "total_receivables", "icon": "fa-rupee-sign"},
        {"label": "Gate Logic",        "field": "gate_logic",        "icon": "fa-shield-alt"},
    ],
}

# Auth fields injected into apartment/vendor/security forms (from users
# table, not visible to introspection since users isn't the base table for
# any of these three entities).
_AUTH_FIELDS: dict[str, list[dict]] = {
    "apartments": [
        {"id": "email",    "label": "Login Email",    "type": "email",    "required": True},
        {"id": "password", "label": "Password",       "type": "password", "required": True},
    ],
    "vendors": [
        {"id": "email",    "label": "Login Email",    "type": "email",    "required": True},
        {"id": "password", "label": "Password",       "type": "password", "required": True},
    ],
    "security": [
        {"id": "email",    "label": "Login Email",    "type": "email",    "required": True},
        {"id": "password", "label": "Password",       "type": "password", "required": True},
    ],
    "apartment_users": [
        {"id": "email",    "label": "Login Email",    "type": "email",    "required": True},
        {"id": "password", "label": "Password",       "type": "password", "required": True},
    ],
}

# Account-selection field overrides: these FK columns need a specific
# dropdown type instead of the generic FK lookup, because the options
# must be filtered by drcr_account.
_ACCOUNT_DROPDOWN_OVERRIDES: dict[str, str] = {
    # (table, col_name) → form field type
    ("receivables",           "acc_id"):                 "account_dropdown_cr",
    ("receivables",           "interest_acc_id"):        "account_dropdown_cr",
    ("payables",              "acc_id"):                 "account_dropdown_dr",
    ("asset_disposes",        "acc_id"):                 "drillin",
    ("verify_receivable_amts","acc_id"):                 "drillin",
    ("expenses",              "tds_pct"):                "drillin",
    ("assets",                "acc_id"):                 "account_dropdown_asset",
}

# Preferred display columns when building FK option lists.
_PREFER_AS_DISPLAY_COLUMN = ("name", "title", "flat_number", "owner_name", "label", "email")


def _labelize(col: str) -> str:
    return col.replace("_", " ").title()


def _map_type(pg_type: str, col_name: str, table_name: str = "") -> str:
    if col_name in _IMAGE_COLUMNS:
        return "image_upload"
    override_key = (table_name, col_name)
    if override_key in _ACCOUNT_DROPDOWN_OVERRIDES:
        return _ACCOUNT_DROPDOWN_OVERRIDES[override_key]
    return _PG_TYPE_MAP.get(pg_type, "text")


def _extract_check_options(check_clause: str) -> list[str]:
    return re.findall(r"'([^']*)'", check_clause or "")


_HIDDEN_ON_LIST: dict[str, set[str]] = {
    "active_assets": {
        "disposed", "disposed_at", "sale_value", "sale_acc_id", "disposed_by",
        "itc_claimed", "gst_disposal_liability"
    },
    "nocs": {
        "body_text",
        "revoked_by",      # task 1.11: a raw user id, and the loader does not join it; revoked_at carries the fact
    },
    # Task 1.6: the authority is a long sentence; it belongs on the bill's profile, not as a column on every row.
    "receivables": {
        "gst_exempt_authority"
    },
}

_SCHEMA_CACHE: dict | None = None


def _load_schema_batch() -> dict:
    """
    One-shot introspection of every table in the 'public' schema: 4 total
    queries (columns / PKs / FKs / check-constraints) instead of 4 queries
    PER table. Raises on failure — callers decide how to handle that; this
    function never partially-populates the cache.
    """
    cols_raw = db._execute(
        "SELECT table_name, column_name, data_type, is_nullable, column_default "
        "FROM information_schema.columns "
        "WHERE table_schema='public' ORDER BY table_name, ordinal_position",
        (), fetch_all=True,
    ) or []

    pk_rows = db._execute(
        "SELECT tc.table_name, kcu.column_name "
        "FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu "
        "  ON tc.constraint_name=kcu.constraint_name AND tc.table_schema=kcu.table_schema "
        "WHERE tc.table_schema='public' AND tc.constraint_type='PRIMARY KEY'",
        (), fetch_all=True,
    ) or []

    fk_rows = db._execute(
        "SELECT tc.table_name, kcu.column_name, ccu.table_name AS ref_table "
        "FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu "
        "  ON tc.constraint_name=kcu.constraint_name AND tc.table_schema=kcu.table_schema "
        "JOIN information_schema.constraint_column_usage ccu "
        "  ON tc.constraint_name=ccu.constraint_name AND tc.table_schema=ccu.table_schema "
        "WHERE tc.table_schema='public' AND tc.constraint_type='FOREIGN KEY'",
        (), fetch_all=True,
    ) or []

    check_rows = db._execute(
        "SELECT ccu.table_name, ccu.column_name, cc.check_clause "
        "FROM information_schema.check_constraints cc "
        "JOIN information_schema.constraint_column_usage ccu "
        "  ON cc.constraint_name=ccu.constraint_name AND cc.constraint_schema=ccu.constraint_schema "
        "WHERE ccu.table_schema='public'",
        (), fetch_all=True,
    ) or []

    pk_by_table: dict[str, set] = {}
    for r in pk_rows:
        pk_by_table.setdefault(r["table_name"], set()).add(r["column_name"])

    fk_by_table: dict[str, dict] = {}
    for r in fk_rows:
        fk_by_table.setdefault(r["table_name"], {})[r["column_name"]] = r["ref_table"]

    check_by_table: dict[str, dict] = {}
    for r in check_rows:
        opts = _extract_check_options(r.get("check_clause", ""))
        if opts:
            check_by_table.setdefault(r["table_name"], {}) \
                          .setdefault(r["column_name"], []).extend(opts)

    cols_by_table: dict[str, list] = {}
    for r in cols_raw:
        cols_by_table.setdefault(r["table_name"], []).append(r)

    print(f"✓ schema_introspect: batched introspection loaded for {len(cols_by_table)} tables "
          f"(4 queries total, was up to {len(cols_by_table) * 4})")

    return {
        "cols_by_table":  cols_by_table,
        "pk_by_table":    pk_by_table,
        "fk_by_table":    fk_by_table,
        "check_by_table": check_by_table,
    }


def _get_schema_cache() -> dict:
    global _SCHEMA_CACHE
    if not _SCHEMA_CACHE:   # None OR {} (a previously failed load) → retry
        _SCHEMA_CACHE = _load_schema_batch()
    return _SCHEMA_CACHE


def invalidate_schema_cache() -> None:
    """Force the next get_table_columns()/build_entity_meta() call to re-introspect."""
    global _SCHEMA_CACHE
    _SCHEMA_CACHE = None


def get_table_columns(table_name: str) -> list[dict]:
    cache = _get_schema_cache()

    cols_raw = cache["cols_by_table"].get(table_name, [])
    if not cols_raw:
        return []

    pk_cols       = cache["pk_by_table"].get(table_name, set())
    fk_map        = cache["fk_by_table"].get(table_name, {})
    check_options = cache["check_by_table"].get(table_name, {})

    columns = []
    for r in cols_raw:
        name = r["column_name"]
        columns.append({
            "name": name,
            "pg_type": r["data_type"],
            "nullable": r["is_nullable"] == "YES",
            "has_default": r["column_default"] is not None,
            "is_pk": name in pk_cols,
            "fk_table": fk_map.get(name),
            "check_options": sorted(set(check_options.get(name, []))),
            "table_name": table_name,
        })
    return columns


def _pick_display_column(ref_table: str) -> str:
    cols = {c["name"] for c in get_table_columns(ref_table)}
    for candidate in _PREFER_AS_DISPLAY_COLUMN:
        if candidate in cols:
            return candidate
    return "id"


def load_fk_options(ref_table: str) -> list[dict]:
    # SECURITY: prevent SQL injection — only allow known entity tables.
    _ALLOWED_TABLES = set(ENTITY_TABLE_MAP.values())
    if ref_table not in _ALLOWED_TABLES:
        print(f"⚠️  load_fk_options: blocked unexpected table '{ref_table}'")
        return []
    display_col = _pick_display_column(ref_table)
    try:
        rows = db._execute(
            f"SELECT id, {display_col} AS label FROM {ref_table} ORDER BY {display_col}",
            (), fetch_all=True,
        ) or []
        return [{"label": str(r["label"]), "value": r["id"]} for r in rows]
    except Exception as e:  # noqa: BLE001
        print(f"⚠️  load_fk_options({ref_table}): {e}")
        return []


def load_dynamic_select_options(marker: str, society_id: int | None) -> list[dict]:
    """Resolve a field["dynamic_options"] marker into concrete dropdown
    options at render time — unlike _EXPLICIT_SELECT_OPTIONS these are
    per-society and DB-driven, so they can't be baked in at import time."""
    if marker == "vendor_service_types":
        opts: list[dict] = []
        if society_id:
            try:
                rows = db._execute(
                    "SELECT DISTINCT service_type FROM vendors "
                    "WHERE society_id=%s AND vendors.active=TRUE "
                    "AND service_type IS NOT NULL AND TRIM(service_type) != '' "
                    "ORDER BY service_type",
                    (society_id,), fetch_all=True,
                ) or []
                opts = [{"label": r["service_type"], "value": r["service_type"]} for r in rows]
            except Exception as e:  # noqa: BLE001
                print(f"⚠️  load_dynamic_select_options(vendor_service_types): {e}")
        # always offer "Other" — covers new societies with no vendors yet,
        # and concerns that genuinely don't match any onboarded vendor type.
        opts.append({"label": "Other", "value": "other"})
        return opts
    elif marker == "tds_sections":
        opts: list[dict] = []
        if society_id:
            try:
                rows = db._execute(
                    "SELECT DISTINCT section FROM tds_section_rates "
                    "WHERE society_id=%s ORDER BY section",
                    (society_id,), fetch_all=True,
                ) or []
                opts = [{"label": r["section"], "value": r["section"]} for r in rows]
            except Exception as e:  # noqa: BLE001
                print(f"⚠️  load_dynamic_select_options(tds_sections): {e}")
        return opts
    return []


# Explicit dropdown options for columns that are plain VARCHAR (no CHECK
# constraint for _extract_check_options to pick up) but should still render
# as a select, not free text. Scoped per (table, col) — do NOT apply
# globally by column name alone, since e.g. concerns has no open_to column
# at all and shouldn't get one implicitly if it's ever added later without
# an explicit decision here.
_EXPLICIT_SELECT_OPTIONS: dict[tuple[str, str], list[dict]] = {
    ("societies", "gate_logic"): [
        {"label": "Entry & Exit", "value": "both"},
        {"label": "Entry Only",   "value": "entry"},
        {"label": "Exit Only",    "value": "exit"},
    ],
    ("events", "open_to"): [
        {"label": "All (incl. visitors)", "value": "all"},
        {"label": "Resident only (owner/family/tenant)", "value": "resident_only"},
        {"label": "Resident & Staff", "value": "resident_and_staff"},
    ],
    ("polls", "open_to"): [
        {"label": "GBM No Due (owners with no dues)", "value": "no_dues"},
        {"label": "GBM ALL (all owners)",         "value": "all_members"},
        {"label": "WC (committee members in office)", "value": "committee"},
    ],
    ("security", "gate_pass"): [
        {"label": "On duty", "value": True},
        {"label": "Off duty", "value": False},
    ],
    ("vw_apartment_users", "user_type"): [
        {"label": "Owner",         "value": "owner"},
        {"label": "Family Member", "value": "family"},
        {"label": "Tenant",        "value": "tenant"},
        {"label": "Visitor",       "value": "visitor"},
    ],
    # concerns.open_to intentionally NOT added here — left as free text /
    # excluded per instruction, even though the column doesn't exist yet.
}


def _build_field(col: dict) -> dict:
    name    = col["name"]
    table   = col.get("table_name", "")
    ftype   = _map_type(col["pg_type"], name, table)
    field   = {"id": name, "label": _FK_LABEL_OVERRIDES.get(name, _labelize(name)), "type": ftype}

    # Drill-in picker (New Receipt/Expense/Concern/… entity pickers) takes
    # priority over everything below — a polymorphic entity_id has no FK
    # constraint to introspect (see DRILLIN_CONFIG's docstring), and a
    # single-table FK we've opted into drill-in (e.g. concerns.apartment_id)
    # should render as the tap-through picker, not a flat dropdown.
    from app.dash_apps.drilldown.drillin import get_drillin_config
    _drillin = get_drillin_config(table, name)
    if _drillin is not None:
        field["type"] = "drillin"
        field["drillin"] = _drillin

    # Account-dropdown overrides take priority over generic FK/check handling
    elif ftype.startswith("account_dropdown"):
        pass   # type already set correctly; no options needed here

    elif (table, name) in _EXPLICIT_SELECT_OPTIONS:
        field["type"] = "select"
        field["options"] = _EXPLICIT_SELECT_OPTIONS[(table, name)]

    elif (table, name) == ("concerns", "concern_type"):
        # Options aren't static/global like _EXPLICIT_SELECT_OPTIONS — they're
        # the society's own vendors.service_type values (so "Type" on a
        # concern lines up with who can actually be invited to fix it), plus
        # a constant "Other" fallback. That's per-society and DB-driven, so
        # it can't be resolved at import time here; renderers.py resolves
        # marker live when the form is actually built.
        field["type"] = "select"
        field["dynamic_options"] = "vendor_service_types"

    elif (table, name) == ("expenses", "tds_section"):
        field["type"] = "select"
        field["dynamic_options"] = "tds_sections"

    elif (table, name) in (("expenses", "rcm_category"), ("vendors", "rcm_category")):
        field["type"] = "select"
        field["options"] = ["gta", "advocate", "arbitration", "sponsorship", "government", "director", "insurance", "recovery", "other"]

    elif col["check_options"]:
        field["type"] = "select"
        field["options"] = col["check_options"]

    elif col["pg_type"] == "boolean":
        field["type"] = "select"
        field["options"] = ["true", "false"]

    elif col["fk_table"] and col["fk_table"] not in ("accounts", "societies"):
        # Generic FK dropdown (not account-type — those are handled above)
        field["type"] = "select"
        field["options_from"] = col["fk_table"]

    if (not col["nullable"]) and not col["has_default"] and not col["is_pk"]:
        field["required"] = True
    return field


# Columns that exist in the table and should still appear in list/profile
# views, but must NOT appear on the generic New/Edit form for that entity —
# because a dedicated action handles them instead (e.g. "Dispose Asset"),
# rather than the generic form.
#
# assets: disposed/disposed_at/sale_value/sale_acc_id/disposed_by
# are only ever written by _save_asset_dispose() (the "Dispose Asset"
# profile action) — _save_asset()'s own edit branch doesn't touch them at
# all, so showing them on the generic Edit form would be misleading (the
# user could edit the value, submit, and nothing would happen).
_HIDDEN_ON_FORM: dict[str, set[str]] = {
    "assets": {
        "disposed", "disposed_at", "sale_value", "sale_acc_id", "disposed_by",
    },
    "security_roster": {
        "assigned_by",   # always stamped from the logged-in admin, see
                         # "Always stamp user_id from auth" in drilldown_callbacks.py
    },
    "concerns": {
        "status", "qr_payload",
    },
    "apartment_users": {
        "email",
    },
    "receipts": {
        "status", "confirmed_by", "confirmed_at", "last_printed_at", "last_emailed_at",
        "receipt_number", "previous_hash", "source_reference", "qr_payload",
        # bank reconciliation — set only by _handle_list_reconcile /
        # bank_reconcile_callbacks.py's picker/bulk-match flows, never by
        # the generic New/Edit form (same reasoning as confirmed_by above)
        "reconciled_at", "reconciled_by",
    },
    "expenses": {
        "status", "confirmed_by", "confirmed_at", "last_printed_at", "last_emailed_at",
        "receipt_number", "previous_hash", "source_reference", "qr_payload",
        "reconciled_at", "reconciled_by",
    },
    "societies": {
        "plan", "plan_validity",
    },
    # Payables are generated by the payroll function. The only thing an admin may change by hand is the
    # shift fraction (_save_payable_shift_fraction), so every other column is kept off the Edit form.
    "payables": {
        "status", "paid_at", "confirmed_by", "confirmed_at",
        "entity_id", "role", "acc_id", "description", "roster_id", "shift_date",
        "amount", "mode", "due_date", "created_at",
    },
}


# Default values injected on the New-entity form for columns in
# _HIDDEN_ON_FORM (or any column you want a non-DB-default value for at
# creation time).
_NEW_FORM_DEFAULTS: dict[str, dict] = {
    "assets": {
        "disposed": False,
        "disposed_at": None,
        "sale_value": 0,
        "sale_acc_id": None,
        "disposed_by": None,
    },
    "concerns": {
        "status": "open",
    },
    "events": {
        "open_to": "all",   # matches the DB column default; shown explicitly
                            # in the dropdown rather than left blank
        "ticket_name": "Adult",
        "ticket_name2": "Child",
    },
    "receipts": {
        "mode": "cash",
    },
    "expenses": {
        "mode": "cash",
        # "TDS %" on the New Expense form starts at 0 (EXP-L2). The rate that applies is computed from the account's
        # TDS section, the payee and the amount (tds_compliance.suggest_expense_tax_fields) and filled in by the form;
        # a stale default of 10 here contradicted field_config and the server, which refuses a rate that differs
        # from the computed one.
        "tds_pct": 0,
        # RCM fields (GSTRCM.md): admin-set checkbox + category
        "rcm_applicable": False,
        "rcm_category": "",
    },
}


# Cashbook is backed by fn_cashbook_paired_v3(), which returns a paired
# credit/debit layout with cr_*/dr_* columns already split into Cash vs
# Chq (cheque/UPI/card/bank/crypto) sub-columns (2026-08: renamed from
# rc_*/pc_* to match CB2024-2025.xlsx's own Cr Account/Dr Account
# terminology directly, since entry_side='Cr'/'Dr' is now the single
# source of truth for which side a leg lands on — see that function's
# header comment in estatehub.sql). The generic transactions table
# introspection produces columns that do not match this output, so we
# override the list columns for cashbook explicitly.
#
# Cr LF / Dr LF (ledger folio) deliberately not included yet — added once
# the Ledger Index/pagination exists to assign folio numbers against.
_CASHBOOK_LIST_COLUMNS = [
    {"name": "Date",         "field": "row_date",         "sortable": True},
    {"name": "Cr Account",   "field": "cr_account_name",  "sortable": True},
    {"name": "Cr Entity",    "field": "cr_entity_name",   "sortable": False},
    {"name": "Cr Particulars","field": "cr_particulars",  "sortable": False},
    {"name": "Cr Cash",      "field": "cr_cash",          "sortable": True, "format": "currency"},
    {"name": "Cr Chq",       "field": "cr_chq",           "sortable": True, "format": "currency"},
    {"name": "Dr Account",   "field": "dr_account_name",  "sortable": True},
    {"name": "Dr Entity",    "field": "dr_entity_name",   "sortable": False},
    {"name": "Dr Particulars","field": "dr_particulars",  "sortable": False},
    {"name": "Dr Cash",      "field": "dr_cash",          "sortable": True, "format": "currency"},
    {"name": "Dr Chq",       "field": "dr_chq",           "sortable": True, "format": "currency"},
    {"name": "CIH Running",  "field": "cih_running",      "sortable": True, "format": "currency"},
]

# master_societies is backed by loaders.py's hand-written join query
# (societies LEFT JOIN apartments, GROUP BY), which only selects a subset
# of societies columns plus the computed apartment_count — override rather
# than use the full introspected societies column list, or most cells
# would render blank for columns the query never selects (logo,
# secretary_sign, payment_qr, email, phone, stepup_password_hash, …).
_MASTER_SOCIETIES_LIST_COLUMNS = [
    {"name": "Society Name",         "field": "name",                 "sortable": True},
    {"name": "Address",              "field": "address",              "sortable": True},
    {"name": "PAN Number",           "field": "pan_number",           "sortable": True},
    {"name": "Registration Number",  "field": "registration_number",  "sortable": True},
    {"name": "Plan",                 "field": "plan",                 "sortable": True},
    {"name": "Plan Validity",        "field": "plan_validity",        "sortable": True, "format": "date"},
    {"name": "Apartments",           "field": "apartment_count",      "sortable": False},
]

# Ledger is backed by fn_account_ledger_fy(), which returns a virtual
# double-sided ledger with BF, transaction rows, depreciation row (where
# applicable), and closing balance — row_type distinguishes them ('bf' |
# 'txn' | 'depreciation' | 'closing').
_LEDGER_LIST_COLUMNS = [
    {"name": "Date",         "field": "row_date",         "sortable": True},
    {"name": "Account",      "field": "account_name",     "sortable": True},
    {"name": "Entity",       "field": "entity_name",      "sortable": True},
    {"name": "Particulars",  "field": "particulars",      "sortable": False},
    {"name": "CB Folio",     "field": "cb_folio",         "sortable": True},
    {"name": "Debit",        "field": "debit",            "sortable": True, "format": "currency"},
    {"name": "Credit",       "field": "credit",           "sortable": True, "format": "currency"},
    {"name": "Running Balance", "field": "running_balance", "sortable": True, "format": "currency"},
]


def build_entity_meta() -> dict:
    from app.dash_apps.drilldown.curated import curated_meta
    from app.dash_apps.drilldown.profile_actions import PROFILE_ACTIONS
    from app.dash_apps.drilldown.registry import to_singular

    curated = curated_meta()
    meta: dict = {}

    # Load the batched schema data ONCE here. If this fails, fail fast with
    # 4 query attempts total — don't let the loop below retry the whole
    # batch load per-entity (which would defeat the point of batching).
    _get_schema_cache()

    for ekey, table in ENTITY_TABLE_MAP.items():
        if ekey in curated:
            continue
        try:
            columns = get_table_columns(table)
        except Exception as e:  # noqa: BLE001
            print(f"❌ schema_introspect: failed to introspect table '{table}' "
                  f"for entity '{ekey}': {e} — skipping this entity only")
            continue
        if not columns:
            print(f"⚠️  schema_introspect: table '{table}' not found for entity '{ekey}'")
            continue

        list_columns, profile_fields, new_fields, edit_fields = [], [], [], []

        for col in columns:
            name   = col["name"]
            table  = col.get("table_name", "")
            ftype  = _map_type(col["pg_type"], name, table)
            label  = _FK_LABEL_OVERRIDES.get(name, _labelize(name))
            if ekey == "attendance" and name == "entity_id":
                label = "Security Name"
            is_system = name in _SYSTEM_COLUMNS or col["is_pk"]

            # List columns: skip system, images, and heavy text blobs
            if (
                not is_system
                and ftype not in ("image_upload",)
                and name not in _HIDDEN_ON_LIST.get(ekey, set())
            ):
                list_columns.append({
                    "name": label,
                    "field": name,
                    "sortable": True,
                    # Show human alias if one exists
                    **({"alias": _FK_HUMAN_ALIASES[name]} if name in _FK_HUMAN_ALIASES else {}),
                })

            # Profile fields: display schema columns + allowed system columns
            if not is_system or name in _PROFILE_VISIBLE_SYSTEM:
                profile_fields.append({
                    "label": label,
                    "field": name,
                    "icon": "fa-image" if ftype == "image_upload" else "fa-circle-dot",
                    **({"type": "image"} if ftype == "image_upload" else {}),
                    **({"admin_only": True} if is_system else {}),
                })

            if is_system:
                continue

            # Hide disposal-only / system-set fields from the generic
            # New/Edit form for this entity (see _HIDDEN_ON_FORM above) —
            # they still appear in list_columns/profile_fields above, just
            # not as editable inputs here.
            if name in _HIDDEN_ON_FORM.get(ekey, set()):
                continue

            field_def = _build_field(col)
            new_fields.append(field_def)
            edit_fields.append(dict(field_def))

        # Inject auth fields for vendor/security
        if ekey in _AUTH_FIELDS:
            new_auth  = [dict(f) for f in _AUTH_FIELDS[ekey]]
            edit_auth = [
                dict(f, required=False) if f["id"] == "password" else dict(f)
                for f in _AUTH_FIELDS[ekey]
            ]
            new_fields  = new_auth  + new_fields
            edit_fields = edit_auth + edit_fields
            profile_fields = [
                {"label": "Login Email", "field": "email", "icon": "fa-envelope"}
            ] + profile_fields

        # Members form: name and type must be chosen explicitly (the server enforces it too), and a NEW login also
        # records whether the person is an adult or a child. A child's login needs a parent/guardian's consent
        # (DPDP Act s.9), so those two fields travel with the form; see _save_apartment_user.
        if ekey == "apartment_users":
            for _lst in (new_fields, edit_fields):
                for _f in _lst:
                    if _f["id"] in ("name", "user_type"):
                        _f["required"] = True
            new_fields = new_fields + [
                {"id": "age_group", "label": "Age group", "type": "select", "required": True,
                 "options": [{"label": "Adult (18 or over)", "value": "adult"},
                             {"label": "Child (under 18) - needs parent/guardian consent", "value": "child"}]},
                {"id": "guardian_consent", "label": "Parent/guardian consent (only for a child)", "type": "select",
                 "options": [{"label": "Yes - I am the child's parent or lawful guardian and I consent", "value": "yes"}]},
            ]

        # Owner enrolment: flats are created only by the builder's Declaration workbook, so the New Apartment form picks
        # one of those flats through the Apartment drill-in instead of taking a typed flat number. (The Edit form keeps
        # its fields; the flat already exists by then.) _save_user_entity enforces the same rule on the server.
        if ekey == "apartments":
            from app.dash_apps.drilldown.drillin import get_drillin_config
            new_fields = [
                {"id": "apartment_id", "label": "Apartment", "type": "drillin", "required": True,
                 "drillin": get_drillin_config("apartments", "apartment_id")},
            ] + [f for f in new_fields if f["id"] != "flat_number"]

        # Append computed/joined fields to profile + list
        if ekey in _COMPUTED_FIELDS:
            # Task 1.11: never add a computed field whose label a real column already shows (receivables and assets
            # showed "Account" twice: once from acc_id's alias, once from the computed account_name).
            _have_profile = {pf["label"].strip().lower() for pf in profile_fields}
            _have_list = {lc["name"].strip().lower() for lc in list_columns}
            extra = _COMPUTED_FIELDS[ekey]
            profile_fields = profile_fields + [dict(f) for f in extra if f["label"].strip().lower() not in _have_profile]
            extra = [f for f in extra if f["label"].strip().lower() not in _have_list]
            list_columns   = list_columns + [
                {
                    "name": f["label"],
                    "field": f["field"],
                    "sortable": False,
                    **({"format": f["format"]} if "format" in f else {}),
                }
                for f in extra
            ]

        # Profile actions
        actions = list(PROFILE_ACTIONS.get(ekey, []))
        if ekey not in NO_EDIT_ACTION:
            actions.append({
                "label": "Edit",
                "action_id": "edit",
                "target_card": f"form_{to_singular(ekey)}_edit",
                "icon": "fa-edit",
                "color": "secondary",
            })

        # Plan v4, C.7: a list column must be one the list loader actually fills, once. fn_security_list does not return
        # ptl_penalty, so that column rendered blank on every row; it stays on the profile, where load_profile reads the row.
        _drop = _LIST_ONLY_DROPS.get(ekey)
        if _drop:
            list_columns = [c for c in list_columns if c.get("field") not in _drop]
        if ekey in ("assets", "active_assets"):
            list_columns.append({"name": "Asset Account", "field": "parent_account_name", "sortable": True})
        _seen_fields: set = set()
        list_columns = [c for c in list_columns if not (c.get("field") in _seen_fields or _seen_fields.add(c.get("field")))]

        singular = to_singular(ekey)
        meta[ekey] = {
            "list_title":      ekey.replace("_", " ").title(),
            "list_icon":       "fa-table",
            "list_columns":    list_columns,
            "profile_title":   f"{singular.replace('_',' ').title()} Profile",
            "profile_icon":    "fa-id-card",
            "profile_color":   "#1d74d8",
            "profile_fields":  profile_fields,
            "profile_actions": actions,
            "form_fields":     {"new": new_fields, "edit": edit_fields},
        }

        if ekey == "cashbook":
            meta[ekey]["list_columns"] = _CASHBOOK_LIST_COLUMNS

        if ekey == "ledger":
            meta[ekey]["list_columns"] = _LEDGER_LIST_COLUMNS
            meta[ekey]["list_title"] = "Account Ledger"
            meta[ekey]["list_icon"] = "fa-book"

        if ekey == "master_societies":
            meta[ekey]["list_columns"] = _MASTER_SOCIETIES_LIST_COLUMNS
            meta[ekey]["list_title"] = "Societies"
            meta[ekey]["list_icon"] = "fa-crown"

        if ekey == "event_ticket_items":
            meta[ekey]["list_columns"] = [
                {"name": "Ticket",  "field": "ticket_type",   "sortable": True},
                {"name": "Event",   "field": "event_title",   "sortable": True},
                {"name": "Buyer",   "field": "owner_name",    "sortable": True},
                {"name": "Date",    "field": "event_date",    "sortable": True, "format": "date"},
                {"name": "Venue",   "field": "venue",         "sortable": True},
                {"name": "Price",   "field": "price",         "sortable": True, "format": "currency"},
                {"name": "Status",  "field": "status",        "sortable": True},
            ]

    meta.update(curated)
    return meta


def _safe_build() -> dict:
    try:
        meta = build_entity_meta()
        print(
            f"✓ schema_introspect: built metadata for {len(meta)} entities "
            f"({', '.join(sorted(meta.keys()))})"
        )
        return meta
    except Exception as e:  # noqa: BLE001
        print(f"❌ schema_introspect.build_entity_meta() failed: {e}")
        return {}


_ENTITY_META_CACHE: dict | None = None


def get_entity_meta() -> dict:
    global _ENTITY_META_CACHE
    if not _ENTITY_META_CACHE:   # None OR {} (a previously failed build) → retry
        _ENTITY_META_CACHE = _safe_build()
    return _ENTITY_META_CACHE


def refresh_entity_meta() -> dict:
    global _ENTITY_META_CACHE
    invalidate_schema_cache()
    _ENTITY_META_CACHE = _safe_build()
    return _ENTITY_META_CACHE
