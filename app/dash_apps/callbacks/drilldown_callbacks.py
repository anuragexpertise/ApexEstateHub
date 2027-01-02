# app/dash_apps/callbacks/drilldown_callbacks.py
"""
Drill-Down UX Engine — Master Callback Router (ENHANCED)
 =========================================================
 Handles ALL card navigation without page reloads:
 
   KPI click       → list card      (filtered) + HIDES KPIs
   List row click  → profile card   (single-click, replaces double-click)
   List row view   → profile card   (with entity data)
   List row edit   → form card      (pre-filled)
   List row delete → delete + refresh list
   List row action → profile action (quick-action buttons on list card)
   Profile action  → form card      (pre-filled from profile)
   Breadcrumb      → navigate back  (stack pop) + SHOWS KPIs on root
   Pagination      → same list, new page
   Search          → same list, filtered
   Column sort     → same list, sorted (NEW)
   XLSX download → streamed file (NEW: both formats)
   Bulk upload     → XLS import (NEW)
   Form submit     → save → back → refresh list

ENHANCEMENTS:
1. KPI hide/show when viewing drill-down content
2. List column sorting (all columns, asc/desc toggle)
3. Row click (double-click) to open profile
4. Action button implementations with CRUD operations
5. Context-aware account dropdowns for receipts/expenses
6. Dues calculation (maintenance + fines) on list cards
7. Show Cashbook action for apartments/vendors/security
8. Bulk XLS upload for entities

Store schema (id="drilldown-store"):
{
  "stack":       [{"card_id", "label", "filters", "prefill", "entity_pk", "entity_label"}],
  "active_card": "list_apartments",
  "filters":     {"society_id": 1},
  "prefill":     {},
  "list_pages":  {"apartments": 1},
  "list_search": {"apartments": ""},
  "list_sort":   {"apartments": {"column": "flat_number", "direction": "asc"}},
  "refresh":     false
}
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
from datetime import date as dt_date
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd

from app.security.password_policy import validate_password

# Absolute, CWD-independent assets root. These used to be Path("app/assets"),
# i.e. relative to whatever directory the server process was started from,
# while the Flask /assets/<path> route (app/__init__.py) serves the absolute
# app/assets folder — so on a host whose working directory isn't the repo root,
# images were written to one place and looked up in another.
ASSETS_ROOT = Path(__file__).resolve().parents[2] / "assets"
from datetime import date

import dash_bootstrap_components as dbc
from dash import ALL, MATCH, Input, Output, State, ctx, dcc, html, no_update
from dash.exceptions import PreventUpdate
from dateutil.relativedelta import relativedelta

from app.dash_apps.drilldown.registry import (
    DRILLDOWN_MAP,
    build_prefill,
    to_plural,
    to_singular,
)
from app.security.audit_context import (
    get_current_linked_id,
    get_current_society_id,
    get_current_user_id,
    get_current_user_role,
    get_server_auth,
)
from app.security import read_scope
from app.security.guards import require_session
from app.services import event_service
from app.utils.field_config import DEFAULT_CONCERN_TYPE
from app.utils.ux_toasts import error_toast
from database import (
    asset_export,
    cashbook_export,
    chart_ids,
    financial_statements_export,
    gst_export,
    income_tax_export,
    ledger_export,
    rcm_export,
    tds_compliance,
    tds_export,
)
from database.db_manager import db
from database.money import D, money
from app.services import asset_deposit_service
from app.dash_apps.drilldown import asset_deposit_forms

from app.services.money_input import validate_amount

log = logging.getLogger(__name__)


def _log_export(entity: str, sid: int, fy, scope: dict) -> None:
    """V5.10: record every export in export_log (who, what, how many rows, when).

    Adviser/auditor exports are watermarked with the exporter's name and flag
    owner_names_masked so consumers know owner names were blanked in the file.
    The row count is a best-effort count of the rows actually exported.
    """
    try:
        uid = get_current_user_id()
        role = get_current_user_role()
    except Exception:                                                   # pragma: no cover - outside a request  # noqa: BLE001
        return
    if not uid or not sid:
        return
    export_kind = {"ledger": "ledger", "ledger_index": "ledger", "cashbook": "cashbook",
                   "tds_summary": "tds", "gst_summary": "gst", "rcm_liability": "rcm",
                   "fixed_asset_register": "assets", "member_ledger": "members",
                   "financial_statements": "statements", "4_statements": "statements",
                   "5_statements": "statements", "6_statements": "statements",
                   "asset_holdings": "statements", "deposit_holdings": "statements",
                   "depreciation_account": "statements", "funds_account": "statements",
                   "capital_account": "statements", "receipts_payments": "statements",
                   "income_expenditure": "statements", "balance_sheet": "statements",
                   "mutuality_summary": "income_tax"}.get(entity, entity)
    is_adviser = role in read_scope.REDACTED_EXPORT_ROLES
    row_count = 0
    try:
        rows = scope.get("_export_rows")
        if rows is not None:
            row_count = len(rows)
    except Exception:  # noqa: BLE001, S110
        pass
    watermark = None
    try:
        me = db._execute("SELECT name FROM users WHERE id=%s", (uid,), fetch_one=True)
        watermark = (me or {}).get("name")
    except Exception:  # noqa: BLE001, S110
        pass
    try:
        db._execute(
            """INSERT INTO export_log (society_id, exported_by, export_kind, scope_json, row_count,
                                       watermark_by, owner_names_masked)
               VALUES (%s,%s,%s,%s::jsonb,%s,%s,%s)""",
            (sid, uid, export_kind, json.dumps(scope or {}), int(row_count or 0),
             watermark if is_adviser else None, is_adviser))
    except Exception:
        log.exception("export_log write failed for society %s kind %s", sid, export_kind)


def _compute_dynamic_filter(card_id: str, static_filter: dict, society_id: int) -> dict:
    """Return extra filter dict for time-relative KPIs."""
    today = today_ist()  # the server clock is UTC; the cards use the database's IST CURRENT_DATE
    
    if card_id == "kpi_receipts_month":
        # This month: 1st to today
        return {
            "date_from": today.replace(day=1).isoformat(),
            "date_to": today.isoformat(),
        }
    
    if card_id == "kpi_expenses_month":
        return {
            "date_from": today.replace(day=1).isoformat(),
            "date_to": today.isoformat(),
        }
    
    if card_id == "kpi_receipts_last_30_days":
        return {
            "date_from": (today - relativedelta(days=30)).isoformat(),  # noqa: F823
            "date_to": today.isoformat(),
        }
    
    if card_id == "kpi_payables_this_month":
        return {
            "shift_date_from": today.replace(day=1).isoformat(),
            "shift_date_to": today.isoformat(),
        }

    if card_id == "kpi_receivables_this_month":
        return {
            "date_from": today.replace(day=1).isoformat(),
            "date_to": today.isoformat(),
        }

    if card_id == "kpi_presumed_visitor":
        # Matches the KPI's own query: status='pending' AND visit_date=CURRENT_DATE.
        return {"visit_date": today.isoformat()}

    if card_id == "kpi_attendance_count":
        from dateutil.relativedelta import relativedelta
        start_of_month = today.replace(day=1)
        start_of_next_month = start_of_month + relativedelta(months=1)
        return {
            "shift_time_in_to": start_of_next_month.isoformat(),
            "shift_time_out_from": start_of_month.isoformat(),
            "shift_time_out_to": start_of_next_month.isoformat(),
        }

    return {}
import app.services.push_service as PushService
from app.dash_apps.callbacks.card_catalogue_callbacks import invalidate_kpi_cache
from app.dash_apps.drilldown import loaders, renderers
from app.dash_apps.drilldown import state as nav_state

DB_ERROR_KEYWORDS = [
    "no database connection",
    "error in processing",
    "error in querying",
    "operational error",
]

def _clean_pg_error(e: Exception) -> str:
    """
    Strip PostgreSQL CONTEXT / DETAIL / HINT blocks from exception strings
    so only the human-readable RAISE message reaches the toast.
    psycopg2 appends these blocks after a newline, e.g.:
      'Cannot change active status: outstanding dues of Rs.X\\nCONTEXT: PL/pgSQL ...'
    """
    msg = str(e)
    for marker in ("\nCONTEXT:", "\nDETAIL:", "\nHINT:", "\nLINE "):
        msg = msg.split(marker)[0]
    return msg.strip()


_IMAGE_FIELDS = {
    "image", "owner_photo", "photo", "logo",
    "id_proof", "license", "secretary_sign", "login_background",
    "payment_qr",
}
 
def _has_any_image(form_data: dict) -> bool:
    return any(
        isinstance(v, str) and v and "." in v and "/" not in v
        for k, v in form_data.items()
        if k in _IMAGE_FIELDS
    )
# ═══════════════════════════════════════════════════════════════════════════
# ENTITY METADATA — generated live from the database schema, see
# app/dash_apps/drilldown/schema_introspect.py
# ═══════════════════════════════════════════════════════════════════════════
from app.dash_apps.drilldown.schema_introspect import (
    get_entity_meta,
)
from app.utils import now_ist, today_ist

# ═══════════════════════════════════════════════════════════════════════════
# SERVER-SIDE PERMISSION GUARDS
# ═══════════════════════════════════════════════════════════════════════════

def _is_admin(auth: dict | None) -> bool:
    """Return True only for society-level admins. Master admins (role='master')
    are NOT society admins and must not perform society-specific actions like
    verifying receipts/payables or deleting society data.
    
    SECURITY: Never trust client-side auth-store for role checks. Resolve
    from Flask-Login session first."""
    # Fail closed: with no server session nobody is an admin, whatever the
    # browser's auth-store claims.
    return get_current_user_role() == "admin"

def _require_admin(auth: dict | None) -> bool:
    """Server-side guard: returns True if caller is a society admin.
    Callers should use this before executing admin-only actions."""
    return _is_admin(auth)


def _officer_may_verify(receipt_id: int) -> bool:
    """True when the caller is the treasurer, secretary or joint secretary and the receipt is one of the
    'officer' receipts (raised by or for an office-bearer's own flat). The SQL (fn_receipt_verifier_error)
    makes the final decision, including separation of duties; this only lets the request reach it."""
    try:
        sid, uid = get_current_society_id(), get_current_user_id()
        if not (sid and uid):
            return False
        row = db._execute(
            "SELECT 1 AS ok FROM receipts r WHERE r.id = %s AND r.society_id = %s AND r.status = 'pending' "
            "AND r.verifier_policy = 'officer' AND EXISTS (SELECT 1 FROM fn_office_for_user(%s, %s, CURRENT_DATE, "
            "ARRAY['treasurer','secretary','joint_secretary']))",
            (receipt_id, sid, sid, uid), fetch_one=True)
        return bool(row)
    except Exception:  # noqa: BLE001
        log.exception("officer verify check failed (receipt %s)", receipt_id)
        return False


def _route_todo_task(store, task_key, sid):
    """The navigation state for the screen that COMPLETES a To Do task, or None to fall back to the Task profile.

    Clicking a task should land where the work is done, not on an intermediate summary:
      receipt:<id>        -> the receipt (evidence + Verify / Reject buttons; money is never posted by a bare row click)
      dues:<apt>          -> Pay Dues form, pre-filled with the overdue amount
      handover_day:<date> -> the guard's Hand-over-cash form for that shift
      reversal:/check:<id>-> Check & Sign form
      concern:<id>        -> the concern
      setup:upi           -> Society Profile (Edit)
    Bill-group verification and accepting a guard's hand-over stay on the Task profile: they post money and the profile
    shows what is being accepted. fn_todo_tasks only returns tasks THIS user can act on, so an unlisted key gives None.
    """
    task = loaders.load_profile("todo_task", task_key, sid)
    if not task:
        return None
    kind, _, ref = str(task_key).partition(":")
    go = nav_state.navigate_to
    if kind == "receipt" and ref.isdigit():
        return go(store, "profile_receipt", "Receipt Details", entity_pk=int(ref))
    if kind == "dues" and ref.isdigit():
        rec = loaders.load_profile("apartment", int(ref), sid) or {}
        prefill = {"entity_id": int(ref), "role": "apartment",
                   "amount": task.get("amount"),
                   "mode": "cash", "particulars": f"Maintenance Payment — {rec.get('flat_number', 'Flat')}"}
        return go(store, "form_pay_dues_new", "Pay Dues", prefill=prefill, entity_pk=int(ref))
    if kind == "handover_day":
        return go(store, "form_cash_handover_new", "Hand Over Cash",
                  prefill={"shift_date": task.get("ref_id"), "detail": task.get("detail"), "title": task.get("title")},
                  entity_pk=task.get("ref_id"))
    if kind in ("reversal", "check") and ref.isdigit():
        return go(store, "form_check_decide", "Check & Sign",
                  prefill={"task_key": task_key, "title": task.get("title"), "detail": task.get("detail")},
                  entity_pk=task_key)
    if kind == "concern" and ref.isdigit():
        return go(store, "profile_concern", "Concern Details", entity_pk=int(ref))
    if kind == "setup" and ref == "upi" and sid:
        return go(store, "profile_society", "Society Profile", entity_pk=sid)
    return None


def _todo_return(store, auth, ok, msg):
    """After a task's action: leave the task (it is gone once done), show the refreshed To Do list and a toast."""
    invalidate_kpi_cache()
    stack = store.get("stack") or []
    if len(stack) >= 2:
        store = nav_state.navigate_back(store, len(stack) - 2)
    store["refresh"] = True
    try:
        content, bc, _err = _render_current(store, auth)
    except Exception as e:  # noqa: BLE001
        content, bc = _empty_state(error_toast(e, "Unable to refresh this view.")["message"]), []
    store["refresh"] = False
    hide = {"display": "none"} if len(store.get("stack", [])) > 1 else {"display": "grid"}
    return store, content, bc, hide, {"_toast": {"type": "success" if ok else "error", "message": msg}}


def _owner_may_see_profile(singular: str, pk, record: dict) -> bool:
    """An owner opens only their own flat, bills, receipts, concerns and tickets; a vendor or guard only their own
    tickets; and nobody outside an event's open_to opens it. The record id comes from the browser."""
    role = get_current_user_role()
    if singular == "event":
        if role == "security":
            return True   # the gate scan opens the event of any ticket it admits
        return loaders.event_visible(record.get("open_to"), role)
    if singular in ("event_ticket", "event_ticket_item") and role in ("apartment", "vendor", "security"):
        return record.get("user_id") == get_current_user_id()
    if singular == "concern" and role == "apartment":
        row = db._execute("SELECT created_by FROM concerns WHERE id=%s AND society_id=%s",
                          (pk, get_current_society_id()), fetch_one=True)
        return bool(row) and row.get("created_by") == get_current_user_id()
    if role != "apartment" or singular not in ("apartment", "receivable", "receipt"):
        return True
    own = get_current_linked_id()
    if not own:
        return False
    if singular == "apartment":
        return str(pk) == str(own)
    return record.get("role") == "apartment" and record.get("entity_id") == own


def _caller_may_see_receipt(receipt_id, sid) -> bool:
    """Own-scope for the three portals that only ever see their own money: an owner sees receipts of their flat, a
    vendor their own, a guard the ones they raised. Admin, accountant, auditor and master see the society's."""
    role = get_current_user_role()
    if role not in ("apartment", "vendor", "security"):
        return True
    try:
        row = db._execute("SELECT entity_id, role, created_by, user_id FROM receipts WHERE id = %s AND society_id = %s",
                          (int(receipt_id), sid), fetch_one=True)
    except Exception:  # noqa: BLE001
        return False
    if not row:
        return False
    if role == "security":
        return get_current_user_id() in (row.get("created_by"), row.get("user_id"))
    return row.get("role") == role and row.get("entity_id") == get_current_linked_id()

# ═══════════════════════════════════════════════════════════════════════════
# REGISTER ALL DRILLDOWN CALLBACKS (ENHANCED)
# ═══════════════════════════════════════════════════════════════════════════
def _resolve_entity_singular(id_dict):
    raw = id_dict.get("entity", "")
    # Guard entities whose names are mangled by to_singular()
    if raw in ("pay_due", "pay_dues"):
        return "pay_due"
    if raw in ("vendor_pass", "vendor_pass_new"):
        return "vendor_pass"
    return to_singular(raw)

_REVERSIBLE = ("receipts", "expenses")


def _may_start_reversal(entity, pk, sid) -> bool:
    """Who may start a reversal from the list: admin, accountant (any entry of the society) and an owner / guard for
    the receipts they themselves made. The database (fn_mc_reversal_gate) still decides who may CHECK it."""
    role = get_current_user_role()
    if role in ("admin", "accountant"):
        return True
    if entity == "receipts" and role in ("apartment", "security"):
        return _caller_may_see_receipt(pk, sid)
    return False


def _open_reverse_form(entity, pk, sid, store, auth):
    """The list's cancel button opens a reason box; nothing is cancelled until the form is submitted."""
    if not _may_start_reversal(entity, pk, sid):
        return (store, html.Div("", style={"display": "none"}), [], {"display": "none"},
                {"_toast": {"type": "error", "message": "You cannot reverse this entry"}})
    label = "receipt" if entity == "receipts" else "expense"
    store = nav_state.navigate_to(store, "form_reverse_entry", f"Reverse {label} #{pk}",
                                  prefill={"target": entity, "target_pk": pk, "detail": f"{label.title()} #{pk}"},
                                  entity_pk=pk)
    store["refresh"] = False
    content, bc, _err = _render_current(store, auth)
    return store, content, bc, {"display": "none"}, no_update


def _handle_list_delete(entity, pk, sid, store, auth):
    if entity in _REVERSIBLE:
        return _open_reverse_form(entity, pk, sid, store, auth)
    if not _require_admin(auth):
        store["refresh"] = False
        return (
            store,
            html.Div("", style={"display": "none"}),
            [],
            {"display": "none"},
            {"_toast": {"type": "error", "message": "Only society admin can delete"}},
        )
    try:
        ok, msg = loaders.delete_entity(entity, pk, sid)
    except Exception as e:  # noqa: BLE001
        ok, msg = False, error_toast(e, "Unable to delete this record.")["message"]
    if ok:
        invalidate_kpi_cache()
    store["refresh"] = True
    try:
        content, bc, db_err = _render_current(store, auth)
    except Exception as e:  # noqa: BLE001
        content, bc, db_err = _empty_state(error_toast(e, "Unable to refresh this view.")["message"]), [], error_toast(e, "Unable to refresh this view.")["message"]
    store["refresh"] = False
    hide_kpis = len(store.get("stack", [])) > 1
    if db_err:
        toast_type, toast_msg = "error", db_err
    elif ok:
        toast_type, toast_msg = "success", msg
    else:
        toast_type, toast_msg = "error", msg
    print(f"[DELETE] entity={entity} pk={pk} sid={sid} ok={ok} msg={msg}")
    # profile-action-trigger → _forward_profile_toast requires {"_toast": {...}}
    return (
        store,
        content,
        bc,
        {"display": "none"} if hide_kpis else {"display": "grid"},
        {"_toast": {"type": toast_type, "message": toast_msg}},
    )

def _handle_list_confirm(entity, pk, sid, store, auth):
    if not _require_admin(auth):
        store["refresh"] = False
        return (
            store,
            html.Div("", style={"display": "none"}),
            [],
            {"display": "none"},
            {"_toast": {"type": "error", "message": "Only society admin can confirm"}},
        )
    try:
        # SECURITY: confirmed_by must reflect who actually clicked Confirm on
        # the server, not the client-editable auth-store — resolve from the
        # Flask-Login session, falling back to auth-store only if no server
        # session exists yet (see app/security/audit_context.py).
        user_id = get_current_user_id()
        _receipt_post_gate(int(pk))
        ok, msg = loaders.verify_receipt(int(pk), confirmed_by=user_id, society_id=get_current_society_id())
        if ok:
            _notify_receipt_verified(int(pk))
    except Exception as e:  # noqa: BLE001
        ok, msg = False, error_toast(e, "Unable to confirm this record.")["message"]
    if ok:
        invalidate_kpi_cache()
    store["refresh"] = True
    try:
        content, bc, db_err = _render_current(store, auth)
    except Exception as e:  # noqa: BLE001
        content, bc, db_err = _empty_state(error_toast(e, "Unable to refresh this view.")["message"]), [], error_toast(e, "Unable to refresh this view.")["message"]
    store["refresh"] = False
    hide_kpis = len(store.get("stack", [])) > 1
    if db_err:
        toast_type, toast_msg = "error", db_err
    elif ok:
        toast_type, toast_msg = "success", msg
    else:
        toast_type, toast_msg = "error", msg
    print(f"[CONFIRM] entity={entity} pk={pk} sid={sid} ok={ok} msg={msg}")
    return (
        store,
        content,
        bc,
        {"display": "none"} if hide_kpis else {"display": "grid"},
        {"_toast": {"type": toast_type, "message": toast_msg}},
    )


def _handle_list_confirm_bill_group(entity, bg_id, sid, store, auth):
    if not _require_admin(auth):
        store["refresh"] = False
        return (
            store,
            html.Div("", style={"display": "none"}),
            [],
            {"display": "none"},
            {"_toast": {"type": "error", "message": "Only society admin can confirm"}},
        )
    if not bg_id:
        return _empty_state("Missing bill group ID"), [], [], {"display": "none"}, \
            {"_toast": {"type": "error", "message": "Invalid bill group ID"}}
    try:
        user_id = get_current_user_id()
        ok, msg, receipt_id = loaders.verify_receivable_bill_group(str(bg_id), confirmed_by=user_id)
    except Exception as e:  # noqa: BLE001
        ok, msg, receipt_id = False, error_toast(e, "Unable to confirm this bill group.")["message"], None
    if ok:
        invalidate_kpi_cache()
    store["refresh"] = True
    try:
        content, bc, db_err = _render_current(store, auth)
    except Exception as e:  # noqa: BLE001
        content, bc, db_err = _empty_state(error_toast(e, "Unable to refresh this view.")["message"]), [], error_toast(e, "Unable to refresh this view.")["message"]
    store["refresh"] = False
    hide_kpis = len(store.get("stack", [])) > 1
    if db_err:
        toast_type, toast_msg = "error", db_err
    elif ok:
        toast_type, toast_msg = "success", msg
    else:
        toast_type, toast_msg = "error", msg
    print(f"[CONFIRM_BG] entity={entity} bg_id={bg_id} sid={sid} ok={ok} msg={msg}")
    toast_payload = {"type": toast_type, "message": toast_msg}
    if ok and receipt_id:
        toast_payload["action"] = {"kind": "view_receipts", "receipt_ids": [receipt_id]}
    return (
        store,
        content,
        bc,
        {"display": "none"} if hide_kpis else {"display": "grid"},
        {"_toast": toast_payload},
    )


def _handle_list_reject_bill_group(entity, bg_id, sid, store, auth):
    if not _require_admin(auth):
        store["refresh"] = False
        return (
            store,
            html.Div("", style={"display": "none"}),
            [],
            {"display": "none"},
            {"_toast": {"type": "error", "message": "Only society admin can reject"}},
        )
    if not bg_id:
        return _empty_state("Missing bill group ID"), [], [], {"display": "none"}, \
            {"_toast": {"type": "error", "message": "Invalid bill group ID"}}
    try:
        user_id = get_current_user_id()
        ok, msg = loaders.reject_receivable_bill_group(str(bg_id), confirmed_by=user_id)
    except Exception as e:  # noqa: BLE001
        ok, msg = False, error_toast(e, "Unable to reject this bill group.")["message"]
    if ok:
        invalidate_kpi_cache()
    store["refresh"] = True
    try:
        content, bc, db_err = _render_current(store, auth)
    except Exception as e:  # noqa: BLE001
        content, bc, db_err = _empty_state(error_toast(e, "Unable to refresh this view.")["message"]), [], error_toast(e, "Unable to refresh this view.")["message"]
    store["refresh"] = False
    hide_kpis = len(store.get("stack", [])) > 1
    if db_err:
        toast_type, toast_msg = "error", db_err
    elif ok:
        toast_type, toast_msg = "success", msg
    else:
        toast_type, toast_msg = "error", msg
    print(f"[REJECT_BG] entity={entity} bg_id={bg_id} sid={sid} ok={ok} msg={msg}")
    return (
        store,
        content,
        bc,
        {"display": "none"} if hide_kpis else {"display": "grid"},
        {"_toast": {"type": toast_type, "message": toast_msg}},
    )


def _fund_bank_mapping_options(sid) -> list[dict]:
    """
    Bank accounts offered as a fund's deposit destination, for the Fund
    Management card's routing table. The society's primary account is
    labelled as such; clearing a row's dropdown is what reverts a fund to
    it, so the list itself only needs the real alternatives.
    """
    try:
        from app.dash_apps.callbacks.fund_management_callbacks import (
            _bank_account_options_for_mapping,
        )
        return _bank_account_options_for_mapping(sid)
    except Exception:  # noqa: BLE001
        return []


def _save_captured_image(decoded: bytes, entity: str, field_name: str, society_id, label: str):
    """
    Shared save pipeline for BOTH the drag/drop Upload widget and the
    device-camera Snap widget: compress to webp, write under the correct
    society/entity temp dir, and return (preview_component, saved_filename).

    Previously this logic lived only inside handle_image_upload (the
    dcc.Upload "contents" callback). The camera-capture path
    (camera_callbacks.py's snapCamCapture) never called it at all — it
    wrote the raw, uncompressed base64 data-URL straight into the
    form-field-hidden input, bypassing compression and disk storage
    entirely. That raw data-URL (often several hundred KB of text) then
    flowed into _move_temp_images (which only recognizes short on-disk
    filenames and silently skips anything containing "/", so the image
    was just dropped) and, for the Setup Wizard specifically, into
    societies columns typed VARCHAR(100)/VARCHAR(255) — far too small to
    hold a base64 photo. Net effect: a "successful" camera snap never
    actually saved a usable image. Factoring the save step out here lets
    both entry points (upload and camera) go through the same
    compress-and-persist code, so a snapped photo is saved exactly like
    an uploaded one.
    """
    # ── Opportunistic cleanup of abandoned temp files ─────────────────────────
    # Runs on every upload/snap so no separate scheduler is needed.
    try:
        from app.dash_apps.drilldown.image_utils import cleanup_temp_images
        cleanup_temp_images(max_age_hours=2.0)
    except Exception:  # noqa: BLE001, S110
        pass

    if society_id:
        target_dir = ASSETS_ROOT / str(society_id)
    else:
        target_dir = (ASSETS_ROOT / "default") / entity
    target_dir.mkdir(parents=True, exist_ok=True)

    from app.dash_apps.drilldown.image_utils import compress_to_webp
    webp_bytes = compress_to_webp(decoded)
    if webp_bytes is None:
        return (html.Small("✗ Could not compress image below 50 KB",
                            style={"color": "red"}), None)

    timestamp = now_ist().strftime("%Y%m%d_%H%M%S")
    safe_filename = f"{field_name}_{timestamp}.webp"   # built AFTER compression, always webp
    file_path = target_dir / safe_filename
    with open(file_path, "wb") as f:
        f.write(webp_bytes)

    if society_id:
        web_path = f"/assets/{society_id}/{safe_filename}"
    else:
        web_path = f"/assets/default/{entity}/{safe_filename}"

    preview = html.Div([
        html.Img(src=web_path, style={"maxWidth": "200px", "maxHeight": "150px",
                                    "borderRadius": "8px", "border": "1px solid #ddd"}),
        html.Small(f"✓ {label} ({file_path.stat().st_size // 1024}KB)",
                style={"color": "#17976e", "marginTop": "5px", "display": "block"}),
    ])
    return preview, safe_filename


def register_drilldown_callbacks(app):

    # ── 0. Image upload / camera capture ─────────────────────────────────────────
    # Consolidated: both uploads and camera captures write to the same MATCH
    # outputs (image-preview + form-field-hidden). Keeping them separate caused
    # Dash's "overlapping wildcard outputs" console error, so they share one
    # callback. ctx.triggered_id decides which path ran.
    @app.callback(
        Output({"type": "image-preview", "entity": MATCH, "field": MATCH}, "children", allow_duplicate=True),
        Output({"type": "form-field-hidden", "entity": MATCH, "field": MATCH}, "value", allow_duplicate=True),
        Input({"type": "form-upload", "entity": MATCH, "field": MATCH}, "contents"),
        Input({"type": "form-field-hidden", "entity": MATCH, "field": MATCH}, "value"),
        State({"type": "form-upload", "entity": MATCH, "field": MATCH}, "filename"),
        State("auth-store", "data"),
        State({"type": "form-upload", "entity": MATCH, "field": MATCH}, "id"),
        State({"type": "form-field-hidden", "entity": MATCH, "field": MATCH}, "id"),
        prevent_initial_call=True,
    )
    @require_session
    def handle_image_upload_or_capture(contents, hidden_value, filename, auth, upload_id, hidden_id):
        trig = ctx.triggered_id
        if isinstance(trig, dict) and trig.get("type") == "form-upload":
            # ─── File upload path ───
            if not contents:
                return no_update, no_update
            field_id = upload_id
            raw_input = contents
            fname = filename or "uploaded"
        else:
            # ─── Camera capture path: hidden_value is a data:image/... URL ───
            if not hidden_value or not isinstance(hidden_value, str) or not hidden_value.startswith("data:image"):
                # Already a plain filename (from an upload, or a previous run
                # of this same callback) — nothing to do.
                raise PreventUpdate
            field_id = hidden_id
            raw_input = hidden_value
            fname = "Camera capture"

        try:
            society_id = get_current_society_id()
            entity = field_id.get("entity") if isinstance(field_id, dict) else None
            field_name = field_id.get("field", "image")

            _content_type, content_string = raw_input.split(",", 1)
            decoded = base64.b64decode(content_string)

            preview, safe_filename = _save_captured_image(decoded, entity, field_name, society_id, fname)
            if safe_filename is None:
                return preview, no_update
            return preview, safe_filename
        except Exception as e:  # noqa: BLE001
            return html.Small(f"✗ {error_toast(e, 'Unable to process this image.')['message']}", style={"color": "red"}), no_update
    # ── 0c. Registration certificate upload (master society creation) ──────────
    # Validates the upload, computes its SHA-256 on the server and shows feedback
    # (certificate uploaded + SHA-256). The raw bytes are kept in the memory store
    # so handle_form_submit can bind the certificate to the new society after creation.
    _CERT_TYPES = {".pdf": b"%PDF-", ".png": b"\x89PNG", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}
    _CERT_MAX_BYTES = 5 * 1024 * 1024

    @app.callback(
        Output({"type": "reg-cert-store", "entity": MATCH, "field": MATCH}, "data"),
        Output({"type": "reg-cert-preview", "entity": MATCH, "field": MATCH}, "children"),
        Input({"type": "reg-cert-upload", "entity": MATCH, "field": MATCH}, "contents"),
        State({"type": "reg-cert-upload", "entity": MATCH, "field": MATCH}, "filename"),
        prevent_initial_call=True,
    )
    @require_session
    def handle_reg_cert_upload(contents, filename):
        import hashlib
        import os
        if not contents or "," not in contents:
            return no_update, no_update
        try:
            raw = base64.b64decode(contents.split(",", 1)[1])
        except Exception:  # noqa: BLE001
            return no_update, html.Small("✗ Could not read the uploaded file.", style={"color": "#c62828", "fontSize": "11px"})
        name = (filename or "registration_certificate.pdf")
        ext = os.path.splitext(name)[1].lower()
        if ext not in _CERT_TYPES:
            return no_update, html.Small("✗ Attach the registration certificate as a PDF, PNG or JPG file.", style={"color": "#c62828", "fontSize": "11px"})
        if not raw or len(raw) > _CERT_MAX_BYTES:
            return no_update, html.Small("✗ The certificate file must be between 1 byte and 5 MB.", style={"color": "#c62828", "fontSize": "11px"})
        if not raw.startswith(_CERT_TYPES[ext]):
            return no_update, html.Small(f"✗ The file does not look like a real {ext.lstrip('.').upper()}.", style={"color": "#c62828", "fontSize": "11px"})
        digest = hashlib.sha256(raw).hexdigest()
        preview = html.Small(
            [html.I(className="fas fa-check-circle me-1", style={"color": "#2e7d32"}),
             f"Registration certificate uploaded: {name}  (SHA-256: {digest})"],
            style={"color": "#2e7d32", "fontSize": "11px", "marginTop": "4px", "wordBreak": "break-all", "display": "block"},
        )
        return {"contents": contents, "filename": name, "sha256": digest}, preview

    # ── 1. MAIN ROUTER ────────────────────────────────────────────────────────
    @app.callback(
        Output("drilldown-store", "data"),
        Output("drill-content", "children"),
        Output("drill-breadcrumb", "children"),
        Output("kpi-row", "style"),
        Output("profile-action-trigger", "data", allow_duplicate=True),
        Input({"type": "kpi-card-div", "card_id": ALL}, "n_clicks"),
        Input({"type": "kpi-card", "card_id": ALL}, "n_clicks"),
        Input({"type": "list-view", "entity": ALL, "pk": ALL}, "n_clicks"),
        Input({"type": "list-row", "entity": ALL, "pk": ALL}, "n_clicks"),
        Input({"type": "cb-account", "side": ALL, "acc": ALL, "row": ALL}, "n_clicks"),
        Input({"type": "list-edit", "entity": ALL, "pk": ALL}, "n_clicks"),
        # NOTE: "submit_n_clicks", not "n_clicks" — the list-delete id now
        # lives on a dcc.ConfirmDialogProvider (native browser Yes/No gate)
        # wrapping the delete button; submit_n_clicks only increments when
        # the user confirms, so a Cancel click never reaches this callback.
        # See the ConfirmDialogProvider wiring in drilldown/renderers.py.
        Input({"type": "list-delete", "entity": ALL, "pk": ALL}, "submit_n_clicks"),
        Input({"type": "list-confirm", "entity": ALL, "pk": ALL}, "n_clicks"),
        Input({"type": "list-confirm-bill-group", "entity": ALL, "pk": ALL}, "n_clicks"),
        Input({"type": "list-reject-bill-group", "entity": ALL, "pk": ALL}, "n_clicks"),
        Input(
            {
                "type": "profile-action",
                "entity": ALL,
                "pk": ALL,
                "action": ALL,
                "target": ALL,
            },
            "n_clicks",
        ),
        Input({"type": "breadcrumb-click", "index": ALL}, "n_clicks"),
        Input({"type": "list-page-prev", "entity": ALL}, "n_clicks"),
        Input({"type": "list-page-next", "entity": ALL}, "n_clicks"),
        Input({"type": "list-search", "entity": ALL}, "value"),
        Input({"type": "list-fy-select", "entity": ALL}, "value"),
        Input({"type": "list-month-select", "entity": ALL}, "value"),
        Input({"type": "list-account-select", "entity": ALL}, "value"),
        Input({"type": "list-sort", "entity": ALL, "column": ALL}, "n_clicks"),
        Input({"type": "list-filter", "entity": ALL, "column": ALL}, "value"),
        Input({"type": "list-clear-filters", "entity": ALL}, "n_clicks"),
        Input({"type": "empty-action", "entity": ALL, "action": ALL}, "n_clicks"),
        Input({"type": "btn-new", "entity": ALL}, "n_clicks"),
        Input({"type": "btn-new-sidebar", "entity": ALL}, "n_clicks"),
        State("drilldown-store", "data"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def route_drilldown(*args):
        store = args[-2] or {}
        auth = args[-1] or {}
        role = get_current_user_role()
        sid = get_current_society_id()

        if not ctx.triggered:
            return no_update, no_update, no_update, no_update, no_update

        trig = ctx.triggered[0]

        if not store.get("stack"):
            store = nav_state.initial_state(role, sid)

        try:
            id_dict = json.loads(trig["prop_id"].split(".")[0])
        except Exception:  # noqa: BLE001
            return no_update, no_update, no_update, no_update, no_update

        trig_type = id_dict.get("type", "")

        # ── Sort click → toggle asc/desc for this column (handled before the
        #    truthiness guard so a re-click on the active column still flips) ──
        if trig_type == "list-sort":
            entity = id_dict.get("entity")
            column = id_dict.get("column")
            cur = (store.get("list_sort") or {}).get(entity, {})
            new_dir = ("desc" if cur.get("column") == column
                       and cur.get("direction") == "asc" else "asc")
            store.setdefault("list_sort", {})[entity] = {
                "column": column, "direction": new_dir,
            }
            store.setdefault("list_pages", {})[entity] = 1
            hide_kpis = True
            content, bc, db_err = _render_current(store, auth)
            kpi_style = {"display": "none"} if hide_kpis else {"display": "grid"}
            toast_data = {"_toast": {"type": "error", "message": db_err}} if db_err else no_update
            return store, content, bc, kpi_style, toast_data

        # ── Column filter → update per-column filter map for this entity ─────
        if trig_type == "list-filter":
            entity = id_dict.get("entity")
            column = id_dict.get("column")
            val = trig["value"]
            if val in (None, "", "__ALL__"):
                val = ""
            entity_filters = dict((store.get("list_filter") or {}).get(entity, {}))
            if val:
                entity_filters[column] = val
            else:
                entity_filters.pop(column, None)
            store.setdefault("list_filter", {})[entity] = entity_filters
            store.setdefault("list_pages", {})[entity] = 1
            hide_kpis = True
            content, bc, db_err = _render_current(store, auth)
            kpi_style = {"display": "none"} if hide_kpis else {"display": "grid"}
            toast_data = {"_toast": {"type": "error", "message": db_err}} if db_err else no_update
            return store, content, bc, kpi_style, toast_data

        # ── Clear all column filters for this entity ───────────────────────
        if trig_type == "list-clear-filters":
            entity = id_dict.get("entity")
            (store.get("list_filter") or {}).pop(entity, None)
            store.setdefault("list_pages", {})[entity] = 1
            hide_kpis = True
            content, bc, db_err = _render_current(store, auth)
            kpi_style = {"display": "none"} if hide_kpis else {"display": "grid"}
            toast_data = {"_toast": {"type": "error", "message": db_err}} if db_err else no_update
            return store, content, bc, kpi_style, toast_data

        if trig_type == "empty-action" and id_dict.get("action") == "clear":
            entity = id_dict.get("entity")
            store.setdefault("list_search", {})[entity] = ""
            (store.get("list_filter") or {}).pop(entity, None)
            # FY / month / account live outside list_filter and feed the
            # loader query directly — leaving them set would keep the list
            # empty after a click labelled "Clear search and filters".
            for _key in ("list_fy", "list_month", "list_account"):
                (store.get(_key) or {}).pop(entity, None)
            store.setdefault("list_pages", {})[entity] = 1
            hide_kpis = True
            content, bc, db_err = _render_current(store, auth)
            kpi_style = {"display": "none"} if hide_kpis else {"display": "grid"}
            toast_data = {"_toast": {"type": "error", "message": db_err}} if db_err else no_update
            return store, content, bc, kpi_style, toast_data

        if not trig["value"]:
            return no_update, no_update, no_update, no_update, no_update

        hide_kpis = False
        print(f"Triggered: {trig_type} with ID {id_dict}")
        # ── KPI click → list ──────────────────────────────────────────────
        if trig_type in ("kpi-card-div", "kpi-card"):
            card_id = id_dict.get("card_id", "")

            # ── ATD QR (Settings tab) — does NOT navigate, fires trigger ────
            if card_id == "kpi_time_qr":
                trigger_data = {"action": "open_time_qr", "society_id": sid}
                return no_update, no_update, no_update, no_update, trigger_data

            # ── FY Closing Report — custom card, not a schema-driven list.
            # Entry tile is "kpi_fy_closing_report" (no FY prefill — the
            # dispatch below defaults to the current FY). The in-card FY
            # switcher pills reuse this same click pipeline with
            # "kpi_fy_closing_report__<fy>" ids so no new Input/callback
            # wiring is needed — see render dispatch in this file's
            # "form_fy_closing_report" branch and
            # renderers.render_fy_closing_card.
            if card_id.startswith("kpi_fy_closing_report"):
                store = nav_state.initial_state(role, sid)
                fy_prefill = {}
                if "__" in card_id:
                    fy_suffix = card_id.split("__", 1)[1]
                    if fy_suffix.isdigit():
                        fy_prefill["fy"] = int(fy_suffix)
                store = nav_state.navigate_to(
                    store, "form_fy_closing_report", "FY Closing Report",
                    prefill=fy_prefill,
                )
                hide_kpis = True
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, no_update

            # ── 6 Statements Report — custom card
            # Same bypass-DRILLDOWN_MAP pattern as kpi_fy_closing_report;
            # the in-card FY switcher pills reuse this same click pipeline
            # with "kpi_financial_statements__<fy>" ids.
            if card_id.startswith(("kpi_financial_statements", "kpi_4_statements")):
                # Read-only report (print / PDF / email run client-side; nothing is written). The accountant and
                # the auditor both hold report.export in the capability matrix, so they may open it too.
                if role not in ("admin", "accountant", "auditor"):
                    return no_update, no_update, no_update, no_update, {
                        "_toast": {"type": "error", "message": "Admin, accountant or auditor only."}
                    }
                store = nav_state.initial_state(role, sid)
                fy_prefill = {}
                if "__" in card_id:
                    fy_suffix = card_id.split("__", 1)[1]
                    if fy_suffix.isdigit():
                        fy_prefill["fy"] = int(fy_suffix)
                store = nav_state.navigate_to(
                    store, "form_financial_statements", "6 Statements",
                    prefill=fy_prefill,
                )
                hide_kpis = True
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, no_update

            # ── Fund Management — custom card (Admin only)
            if card_id == "kpi_fund_management":
                if role != "admin":
                    return no_update, no_update, no_update, no_update, {
                        "_toast": {"type": "error", "message": "Admin only."}
                    }
                store = nav_state.initial_state(role, sid)
                store = nav_state.navigate_to(store, "form_fund_management", "Fund Management")
                hide_kpis = True
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, no_update

            # ── UP AOA Compliance — custom card (Admin only)
            if card_id == "kpi_up_compliance":
                if role != "admin":
                    return no_update, no_update, no_update, no_update, {
                        "_toast": {"type": "error", "message": "Admin only."}
                    }
                store = nav_state.initial_state(role, sid)
                store = nav_state.navigate_to(store, "form_up_compliance", "UP AOA Compliance")
                hide_kpis = True
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, no_update

            # ── My Transactions — custom card, not a schema-driven list.
            # Same bypass-DRILLDOWN_MAP pattern as kpi_fy_closing_report;
            # the logged-in member's own id is resolved server-side inside
            # the "form_my_ledger" render branch (get_current_linked_id()),
            # not passed through prefill, so it can't be tampered with.
            if card_id == "kpi_my_ledger":
                store = nav_state.initial_state(role, sid)
                store = nav_state.navigate_to(store, "form_my_ledger", "My Transactions")
                hide_kpis = True
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, no_update

            # ── Re-issue QR — Settings tab, admin-only. Custom card, not
            # schema-driven. Replaces the old in-modal Revoke & Reissue
            # button (see qr_service.revoke_and_reissue and
            # renderers.render_qr_reissue_card).
            if card_id == "kpi_qr_reissue":
                if role != "admin":
                    return no_update, no_update, no_update, no_update, {
                        "_toast": {"type": "error", "message": "Admin only."}
                    }
                store = nav_state.initial_state(role, sid)
                store = nav_state.navigate_to(store, "form_qr_reissue", "Re-issue QR")
                hide_kpis = True
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, no_update

            nav_info = DRILLDOWN_MAP.get(card_id, {})
            target = nav_info.get("target")
            if not target:
                return no_update, no_update, no_update, no_update, no_update
            
            store = nav_state.initial_state(role, sid)
            
            # ─── Dynamic filter computation ───
            static_filter = nav_info.get("filter", {}) or {}
            dynamic_filter = _compute_dynamic_filter(card_id, static_filter, sid)

            store = nav_state.navigate_to(
                store,
                target,
                nav_info.get("label", target.title()),
                filters={**static_filter, **dynamic_filter},  # merge
            )
            hide_kpis = True
        # ── Row click → profile ───────────────────────────────────────────
        # ── View button → profile ─────────────────────────────────────────
        elif trig_type in ("list-view", "list-row", "cb-account"):
            # cb-account: a Cashbook Cr/Dr cell -> that account's page (Ledger above, Account Profile below)
            entity = "accounts" if trig_type == "cb-account" else id_dict.get("entity")
            pk = id_dict.get("acc") if trig_type == "cb-account" else id_dict.get("pk")
            singular = to_singular(entity)
            _lp_user_id = get_current_user_id() if entity == "event_ticket_items" else None
            record = loaders.load_profile(singular, pk, sid, user_id=_lp_user_id)
            if not record:
                if entity == "todo_tasks":
                    # Done (or taken) by someone else since the list was drawn: refresh instead of a dead click.
                    return _todo_return(store, auth, False, "This task is no longer waiting for you.")
                return no_update, no_update, no_update, no_update, no_update
            if entity == "todo_tasks":
                _direct = _route_todo_task(store, pk, sid)
                if _direct is not None:
                    return _direct, *_render_current(_direct, auth)[:2], {"display": "none"}, no_update
            meta = get_entity_meta().get(entity, {})
            store = nav_state.navigate_to(
                store,
                f"profile_{singular}",
                meta.get("profile_title", singular.title()),
                entity_pk=pk,
                entity_label=_label_for(entity, record),
            )
            hide_kpis = True

        # ── Edit button → pre-filled form ────────────────────────────────
        elif trig_type == "list-edit":
            entity = id_dict.get("entity")
            pk = id_dict.get("pk")
            singular = to_singular(entity)
            record = loaders.load_profile(singular, pk, sid)
            if not record:
                return no_update, no_update, no_update, no_update, no_update
            store = nav_state.navigate_to(
                store,
                f"form_{singular}_edit",
                f"Edit {singular.replace('_', ' ').title()}",
                prefill=record,
                entity_pk=pk,
            )
            hide_kpis = True

        # ── Delete button → delete + refresh ────────────────────────────
        elif trig_type == "list-delete":
            entity = id_dict.get("entity")
            pk = id_dict.get("pk")
            return _handle_list_delete(entity, pk, sid, store, auth)

        # ── Confirm button → verify pending receipt + refresh ───────────
        elif trig_type == "list-confirm":
            entity = id_dict.get("entity")
            pk = id_dict.get("pk")
            return _handle_list_confirm(entity, pk, sid, store, auth)

        # ── Confirm/Reject bill group (unverified self-report) ──────────
        elif trig_type == "list-confirm-bill-group":
            entity = id_dict.get("entity")
            pk = id_dict.get("pk")
            return _handle_list_confirm_bill_group(entity, pk, sid, store, auth)

        elif trig_type == "list-reject-bill-group":
            entity = id_dict.get("entity")
            pk = id_dict.get("pk")
            return _handle_list_reject_bill_group(entity, pk, sid, store, auth)

        # ── Profile action ────────────────────────────────────────────────
        elif trig_type == "profile-action":
            entity = id_dict.get("entity")
            pk = id_dict.get("pk")
            action = id_dict.get("action")
            
            if entity:
                entity = _resolve_entity_singular(id_dict)

            # ── To Do Tasks: a task's buttons reuse the existing screens and handlers for what it points at ──
            if entity == "todo_task":
                _tk, _, _tref = str(pk).partition(":")
                if action == "todo_verify" and _tk == "receipt":
                    action, entity, pk = "verify_receipt", "receipt", _tref
                elif action == "todo_pay_dues" and _tk == "dues":
                    action, entity, pk = "pay_dues", "apartment", _tref

            # ── QR / Gate Pass modal — does NOT navigate, fires trigger ──────────
            if action == "show_qr":
                entity_singular = to_singular(entity)
                record = loaders.load_profile(entity_singular, pk, sid) or {}
                entity_name = record.get("owner_name") or record.get("name") or record.get("location_name") or entity

                qr_entity_id = pk
                if entity_singular in ("apartment", "vendor", "security", "patrol_location"):  # noqa: SIM102
                    if not qr_entity_id:
                        return no_update, no_update, no_update, no_update, no_update

                trigger_data = {
                    "entity_id": qr_entity_id,
                    "role": {"apartment": "apartment", "vendor": "vendor", "security": "security", "patrol_location": "patrol_location"}.get(entity_singular, entity_singular),
                    "society_id": sid,
                    "name": entity_name,
                }
                return no_update, no_update, no_update, no_update, trigger_data

            # ── View Subscribers modal — does NOT navigate, fires trigger ──────────
            if action == "view_subscribers" and entity == "channel":
                trigger_data = {
                    "action": "open_subscribers_modal",
                    "params": {"channel_id": int(pk) if pk else None, "channel_name": ""},
                }
                return no_update, no_update, no_update, no_update, trigger_data

            # ── Invite vendor/security — opens the invite-to modal ────────────────
            # ── Invite vendor/security — opens the invite-to modal ────────────────
            # Same role + ownership gate as Assign/Close (§2.6) — an Owner can
            # only invite candidates on a concern they raised themselves.
            if action == "invite" and entity == "concern":
                role = get_current_user_role()
                if role not in ("admin", "apartment"):
                    toast = {"_toast": {"type": "error", "message": "Only Admin or the concern creator can invite candidates"}}
                    return store, content, bc, {"display": "none"}, toast
                if role == "apartment":
                    concern_row = db._execute(
                        "SELECT created_by FROM concerns WHERE id=%s AND society_id=%s",
                        (pk, sid), fetch_one=True,
                    ) or {}
                    if concern_row.get("created_by") != get_current_user_id():
                        toast = {"_toast": {"type": "error", "message": "Only Admin or the concern creator can invite candidates"}}
                        return store, content, bc, {"display": "none"}, toast
                trigger_data = {
                    "action": "open_invite_modal",
                    "params": {"concern_id": int(pk) if pk else None},
                }
                return no_update, no_update, no_update, no_update, trigger_data

            # ── Assign concern — opens the assign-to modal ─────────────────────────
            # Same role + ownership gate as Close (§2.6): an Owner can only
            # assign entities to a concern they raised themselves. The
            # actual write is server-enforced again in submit_assignments()
            # (assign_to_callbacks.py) — this check just stops the modal
            # from opening at all for a concern the owner doesn't own.
            elif action == "assign" and entity == "concern":
                role = get_current_user_role()
                if role not in ("admin", "apartment", "supervisor"):
                    toast = {"_toast": {"type": "error", "message": "Only Admin, the Supervisor or the concern creator can assign this concern"}}
                    return store, content, bc, {"display": "none"}, toast
                if role == "apartment":
                    concern_row = db._execute(
                        "SELECT created_by FROM concerns WHERE id=%s AND society_id=%s",
                        (pk, sid), fetch_one=True,
                    ) or {}
                    if concern_row.get("created_by") != get_current_user_id():
                        toast = {"_toast": {"type": "error", "message": "Only Admin or the concern creator can assign this concern"}}
                        return store, content, bc, {"display": "none"}, toast
                trigger_data = {
                    "action": "open_assign_modal",
                    "params": {"concern_id": int(pk) if pk else None},
                }
                return no_update, no_update, no_update, no_update, trigger_data

            # ── Save Bid (vendor) — opens the bid-entry modal, no navigation ──────
            elif action == "save_bid" and entity == "concern":
                trigger_data = {
                    "action": "open_bid_modal",
                    "params": {"concern_id": int(pk) if pk else None},
                }
                return no_update, no_update, no_update, no_update, trigger_data

            # ── Decline (vendor) — the caller opts out of an invitation
            #    before bidding, companion to "Bid". Notifies admin +
            #    creator apartment so they know to re-invite another
            #    candidate. Vendor portal only, per spec — for an admin
            #    declining an ASSIGNED concern, see "decline_concern_admin"
            #    below.
            elif action == "decline_concern" and entity == "concern":
                role = get_current_user_role()
                caller_entity_id = get_current_linked_id()
                role_code = {"vendor": "VND"}.get(role)
                if not role_code or not caller_entity_id:
                    toast = {"_toast": {"type": "error", "message": "Only an invited vendor can decline"}}
                    return store, content, bc, {"display": "none"}, toast
                ok, msg = loaders.decline_concern_assignment(int(pk), sid, role_code, int(caller_entity_id))
                if ok:
                    try:
                        from app.services.push_service import notify_concern_declined
                        concern_row = db._execute(
                            "SELECT apartment_id, concern_type FROM concerns WHERE id=%s AND society_id=%s",
                            (pk, sid), fetch_one=True,
                        )
                        e_row = db._execute(
                            "SELECT business_name, name FROM vendors WHERE id=%s AND society_id=%s",
                            (caller_entity_id, sid), fetch_one=True,
                        )
                        decliner_label = (e_row or {}).get("business_name") or (e_row or {}).get("name")
                        if concern_row:
                            notify_concern_declined(
                                sid, concern_row.get("apartment_id"), concern_row.get("concern_type"), decliner_label,
                            )
                    except Exception as e:
                        import logging
                        logging.getLogger(__name__).exception(
                            "notify_concern_declined failed (concern_id=%s): %s", pk, e,  # noqa: TRY401
                        )
                        _report_push_problem("A notification could not be sent.")
                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, toast

            # ── Accept (Admin) — the assigned admin formally accepts the
            #    concern (assigned -> accepted). Admin portal only, per
            #    workflow_admin_kpi_list_profile.
            elif action == "accept_concern" and entity == "concern":
                role = get_current_user_role()
                if role != "admin":
                    toast = {"_toast": {"type": "error", "message": "Only the assigned admin can accept this concern"}}
                    return store, content, bc, {"display": "none"}, toast
                caller_entity_id = get_current_user_id()
                ok, msg = loaders.accept_concern_assignment(int(pk), sid, int(caller_entity_id))
                if ok:
                    try:
                        from app.services.push_service import notify_concern_accepted
                        concern_row = db._execute(
                            "SELECT apartment_id, concern_type FROM concerns WHERE id=%s AND society_id=%s",
                            (pk, sid), fetch_one=True,
                        )
                        u_row = db._execute("SELECT name FROM users WHERE id=%s", (caller_entity_id,), fetch_one=True)
                        if concern_row:
                            notify_concern_accepted(
                                sid, concern_row.get("apartment_id"), concern_row.get("concern_type"),
                                (u_row or {}).get("name"),
                            )
                    except Exception as e:
                        import logging
                        logging.getLogger(__name__).exception(
                            "notify_concern_accepted failed (concern_id=%s): %s", pk, e,  # noqa: TRY401
                        )
                        _report_push_problem("A notification could not be sent.")
                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, toast

            # ── Decline (Admin) — the assigned admin declines the
            #    assignment outright (assigned -> declined). Admin portal
            #    only, per workflow_admin_kpi_list_profile. Distinct action
            #    id from the vendor's pre-bid "decline_concern" above.
            elif action == "decline_concern_admin" and entity == "concern":
                role = get_current_user_role()
                if role != "admin":
                    toast = {"_toast": {"type": "error", "message": "Only the assigned admin can decline this concern"}}
                    return store, content, bc, {"display": "none"}, toast
                caller_entity_id = get_current_user_id()
                ok, msg = loaders.decline_concern_assignment(int(pk), sid, "ADM", int(caller_entity_id))
                if ok:
                    try:
                        from app.services.push_service import (
                            notify_concern_declined_by_admin,
                        )
                        concern_row = db._execute(
                            "SELECT apartment_id, concern_type FROM concerns WHERE id=%s AND society_id=%s",
                            (pk, sid), fetch_one=True,
                        )
                        u_row = db._execute("SELECT name FROM users WHERE id=%s", (caller_entity_id,), fetch_one=True)
                        if concern_row:
                            notify_concern_declined_by_admin(
                                sid, concern_row.get("apartment_id"), concern_row.get("concern_type"),
                                (u_row or {}).get("name"),
                            )
                    except Exception as e:
                        import logging
                        logging.getLogger(__name__).exception(
                            "notify_concern_declined_by_admin failed (concern_id=%s): %s", pk, e,  # noqa: TRY401
                        )
                        _report_push_problem("A notification could not be sent.")
                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, toast

            # ── Resolved (Admin) — the assigned admin marks their own
            #    assignment resolved (accepted -> resolved). Admin portal
            #    only, per workflow_admin_kpi_list_profile.
            elif action == "admin_resolve" and entity == "concern":
                role = get_current_user_role()
                if role != "admin":
                    toast = {"_toast": {"type": "error", "message": "Only the assigned admin can resolve this concern"}}
                    return store, content, bc, {"display": "none"}, toast
                caller_entity_id = get_current_user_id()
                actor_user_id = get_current_user_id()
                ok, msg = loaders.resolve_concern_assignment(
                    int(pk), sid, "ADM", int(caller_entity_id), resolved_by=actor_user_id,
                )
                if ok:
                    try:
                        concern_row = db._execute(
                            "SELECT apartment_id, concern_type FROM concerns WHERE id=%s AND society_id=%s",
                            (pk, sid), fetch_one=True,
                        )
                        if concern_row:
                            from app.services.push_service import (
                                notify_concern_resolved_by_admin,
                            )
                            notify_concern_resolved_by_admin(
                                sid, concern_row.get("apartment_id"), concern_row.get("concern_type"),
                            )
                    except Exception as e:
                        import logging
                        logging.getLogger(__name__).exception(
                            "notify_concern_resolved_by_admin failed (concern_id=%s): %s", pk, e,  # noqa: TRY401
                        )
                        _report_push_problem("A notification could not be sent.")
                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, toast

            # ── Resolved (vendor OR security) — mark the caller's own
            #    assignment resolved. Both roles need their OWN row at
            #    'assigned' (the underlying write targets exactly that row).
            #    Security additionally needs an admin's 'accepted' row on the
            #    same concern per the Concerns workflow spec — but that check
            #    alone used to be the WHOLE gate, so the button appeared for a
            #    guard who was never assigned (or already resolved) and the
            #    write then failed with "No active (assigned) assignment
            #    found for you on this concern". Both halves are now enforced
            #    here and mirrored in renderers.py.
            elif action == "vendor_resolve" and entity == "concern":
                role = get_current_user_role()
                role_code = {"vendor": "VND", "security": "SEC", "supervisor": "SPV", "staff": "STF"}.get(role)
                # Supervisor and staff logins have no table of their own: their concerns_assigns.entity_id is users.id.
                caller_entity_id = (get_current_user_id() if role_code in ("SPV", "STF")
                                    else get_current_linked_id())
                if not role_code or not caller_entity_id:
                    toast = {"_toast": {"type": "error", "message": "Only the person this concern is assigned to can resolve it"}}
                    return store, content, bc, {"display": "none"}, toast
                own_status = loaders.get_concern_assignment_status(
                    int(pk), sid, role_code, int(caller_entity_id),
                )
                if own_status != "assigned":
                    toast = {"_toast": {"type": "error", "message": "No active (assigned) assignment found for you on this concern"}}
                    return store, content, bc, {"display": "none"}, toast
                if role_code == "SEC" and not loaders.is_any_admin_accepted(int(pk), sid):
                    toast = {"_toast": {"type": "error", "message": "This concern hasn't been accepted by an admin yet"}}
                    return store, content, bc, {"display": "none"}, toast
                if role_code in ("SPV", "STF"):
                    # Staff / Supervisor resolve with a remark (+ photo): the modal does the write.
                    trigger_data = {"action": "open_resolve_modal",
                                    "params": {"concern_id": int(pk), "mode": "own"}}
                    return no_update, no_update, no_update, no_update, trigger_data
                actor_user_id = get_current_user_id()
                ok, msg = loaders.resolve_concern_assignment(
                    int(pk), sid, role_code, int(caller_entity_id), resolved_by=actor_user_id,
                )
                if ok:
                    try:
                        concern_row = db._execute(
                            "SELECT apartment_id, concern_type FROM concerns WHERE id=%s AND society_id=%s",
                            (pk, sid), fetch_one=True,
                        )
                        if concern_row:
                            if role_code == "SEC":
                                PushService.notify_concern_resolved_by_security(
                                    sid, concern_row.get("apartment_id"), concern_row.get("concern_type"),
                                )
                            elif role_code in ("SPV", "STF"):
                                PushService.notify_concern_resolved_by_team(
                                    sid, concern_row.get("apartment_id"), concern_row.get("concern_type"),
                                    "Supervisor" if role_code == "SPV" else "Staff",
                                )
                            else:
                                PushService.notify_concern_resolved_by_vendor(
                                    sid, concern_row.get("apartment_id"), concern_row.get("concern_type"),
                                )
                    except Exception as e:
                        import logging
                        logging.getLogger(__name__).exception(
                            "notify_concern_resolved failed (concern_id=%s): %s", pk, e,  # noqa: TRY401
                        )
                        _report_push_problem("A notification could not be sent.")
                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, toast

            # ── Close Poll (admin only) ───────────────────────────────────────────
            elif action == "close_poll" and entity == "poll":
                if not _require_admin(auth):
                    toast = {"_toast": {"type": "error", "message": "Only society admin can close a poll"}}
                    return store, content, bc, {"display": "none"}, toast
                user_id = get_current_user_id()
                result = db._execute(
                    "SELECT fn_close_poll(%s::INT, %s::INT, %s::INT) AS ok",
                    (int(pk), int(user_id), int(sid)), fetch_one=True
                )
                ok = bool((result or {}).get("ok"))
                if ok:
                    try:
                        poll_row = db._execute(
                            "SELECT title FROM polls WHERE id=%s AND society_id=%s",
                            (pk, sid), fetch_one=True,
                        )
                        if poll_row:
                            PushService.notify_poll_closed(sid, poll_row.get("title"))
                    except Exception as e:
                        import logging
                        logging.getLogger(__name__).exception(
                            "notify_poll_closed failed (poll_id=%s): %s", pk, e,  # noqa: TRY401
                        )
                        _report_push_problem("A notification could not be sent.")
                invalidate_kpi_cache()
                store["refresh"] = True
                toast = {"_toast": {
                    "type": "success" if ok else "error",
                    "message": "Poll closed" if ok else "Poll could not be closed (already closed or not found)",
                }}
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, toast

            # ── Declare Results (admin only) ──────────────────────────────────────
            elif action == "declare_results" and entity == "poll":
                if not _require_admin(auth):
                    toast = {"_toast": {"type": "error", "message": "Only society admin can declare results"}}
                    return store, content, bc, {"display": "none"}, toast
                user_id = get_current_user_id()
                from app.services.workflow_service import authorize_poll_declaration
                ok_auth, reason = authorize_poll_declaration(user_id, sid)
                if not ok_auth:
                    toast = {"_toast": {"type": "error", "message": f"Permission denied: {reason}"}}
                    return store, content, bc, {"display": "none"}, toast
                # fn_declare_results RETURNS TABLE(success, message, results): select its columns. Selecting the
                # function itself yields one composite text value that is truthy even when the poll failed quorum.
                result = db._execute(
                    "SELECT success AS ok, message FROM fn_declare_results(%s::INT, %s::INT, %s::INT)",
                    (int(pk), int(user_id), int(sid)), fetch_one=True
                )
                ok = bool((result or {}).get("ok"))
                declare_msg = (result or {}).get("message") or "Results could not be declared (already declared or not found)"
                if ok:
                    try:
                        poll_row = db._execute(
                            "SELECT title FROM polls WHERE id=%s AND society_id=%s",
                            (pk, sid), fetch_one=True,
                        )
                        if poll_row:
                            PushService.notify_poll_results_declared(sid, poll_row.get("title"))
                    except Exception as e:
                        import logging
                        logging.getLogger(__name__).exception(
                            "notify_poll_results_declared failed (poll_id=%s): %s", pk, e,  # noqa: TRY401
                        )
                        _report_push_problem("A notification could not be sent.")
                invalidate_kpi_cache()
                store["refresh"] = True
                toast = {"_toast": {
                    "type": "success" if ok else "error",
                    "message": "Results declared" if ok else declare_msg,
                }}
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, toast

            # ── Resolve for team (Supervisor/Admin) — opens the remark/photo modal ─
            elif action == "resolve_on_behalf" and entity == "concern":
                if get_current_user_role() not in ("admin", "supervisor"):
                    toast = {"_toast": {"type": "error", "message": "Only a supervisor or admin can resolve for the team"}}
                    return store, content, bc, {"display": "none"}, toast
                trigger_data = {"action": "open_resolve_modal",
                                "params": {"concern_id": int(pk), "mode": "behalf"}}
                return no_update, no_update, no_update, no_update, trigger_data

            # ── Closed (Admin/Owner) — close a concern for every assignee row ──────
            elif action == "close_concern" and entity == "concern":
                role = get_current_user_role()
                if role not in ("admin", "apartment"):
                    toast = {"_toast": {"type": "error", "message": "Only Admin or the concern creator can close a concern"}}
                    return store, content, bc, {"display": "none"}, toast
                concern_row = db._execute(
                    "SELECT apartment_id, concern_type, created_by FROM concerns WHERE id=%s AND society_id=%s",
                    (pk, sid), fetch_one=True,
                ) or {}
                if role == "apartment" and concern_row.get("created_by") != get_current_user_id():
                    toast = {"_toast": {"type": "error", "message": "Only Admin or the concern creator can close a concern"}}
                    return store, content, bc, {"display": "none"}, toast
                actor_user_id = get_current_user_id()
                if role == "admin":
                    from app.services.workflow_service import Permission, authorize
                    ok_auth, reason = authorize(actor_user_id, Permission.CONCERN_RESOLVE, sid)
                    if not ok_auth:
                        toast = {"_toast": {"type": "error", "message": f"Permission denied: {reason}"}}
                        return store, content, bc, {"display": "none"}, toast
                ok, msg = loaders.close_concern(int(pk), sid, closed_by=actor_user_id)
                if ok:
                    try:
                        assignees = loaders.get_concern_assignments(int(pk))
                        PushService.notify_concern_closed(
                            sid, concern_row.get("apartment_id"), concern_row.get("concern_type"), assignees,
                        )
                    except Exception as e:
                        import logging
                        logging.getLogger(__name__).exception(
                            "notify_concern_closed failed (concern_id=%s): %s", pk, e,  # noqa: TRY401
                        )
                        _report_push_problem("A notification could not be sent.")
                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, toast

            # ── Verify receivable — navigates to an amount-entry form ─────────────
            elif action == "verify_receivable":
                if not _require_admin(auth):
                    toast = {"_toast": {"type": "error", "message": "Only society admin can verify"}}
                    return store, content, bc, {"display": "none"}, toast
                rec = loaders.load_profile("receivable", pk, sid) or {}
                residual = D(rec.get("amount") or 0) - D(rec.get("paid_amount") or 0)
                prefill = {
                    "amount": money(max(residual, 0)),
                    "mode": "cash",
                }
                store = nav_state.navigate_to(
                    store, "form_verify_receivable", "Verify Receivable",
                    prefill=prefill, entity_pk=pk,
                )
                hide_kpis = True

            elif action == "pay_due_receivable":
                rec = loaders.load_profile("receivable", pk, sid) or {}
                apt_id = rec.get("apt_id") or rec.get("apartment_id") or rec.get("entity_id")
                apt = loaders.load_profile("apartment", apt_id, sid) or {} if apt_id else {}
                pending = D(apt.get("pending_dues") or 0)
                prefill = {
                    "entity_id":   apt_id,
                    "role":        "apartment",
                    "amount":      D(rec.get("amount_due") or rec.get("amount") or pending),
                    "mode":        "cash",
                    "particulars": (
                        f"Payment — {apt.get('flat_number','Flat')} — "
                        f"{rec.get('description', 'Dues')} (Rcv #{pk})"
                    ),
                }
                store = nav_state.navigate_to(
                    store, "form_pay_dues_new", "Pay Due",
                    prefill=prefill, entity_pk=apt_id,
                )
                hide_kpis = True
            # ── Verify receipt — 
            elif action == "verify_receipt":
                if not (_require_admin(auth) or _officer_may_verify(int(pk))):
                    toast = {"_toast": {"type": "error", "message": "Only the society admin, or the treasurer, secretary or joint secretary for an office-bearer's flat, can confirm"}}
                    return store, content, bc, {"display": "none"}, toast
                user_id = get_current_user_id()
                _receipt_post_gate(int(pk))
                ok, msg = loaders.verify_receipt(int(pk), confirmed_by=user_id, society_id=get_current_society_id())
                if ok:
                    _notify_receipt_verified(int(pk))
                # BUGFIX: loaders.verify_receipt embeds a [[receipt:<id>]]
                # marker in msg (used below to navigate), but it was never
                # stripped before going into the toast — the success toast
                # was literally showing "...  [[receipt:16]]" to the user.
                msg = re.sub(r"\s*\[\[receipt:\d+\]\]", "", msg).strip()
                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
                content, bc, db_err = _render_current(store, auth)
                store["refresh"] = False
                kpi_style = {"display": "none"}
                if ok:
                    store = nav_state.navigate_to(
                        store, "form_receipt_print", "Print Receipt",
                        prefill={"receipt_id": int(pk)}, entity_pk=int(pk),
                    )
                    kpi_style = {"display": "none"}
                    content, bc, db_err = _render_current(store, auth)
                return store, content, bc, kpi_style, toast   

            # ── Verify payment (admin only, from payables list) ───────────────────
            # ── To Do Tasks (the receipt / pay-dues kinds were mapped onto their own actions above) ──────────
            elif action == "todo_verify" and entity == "todo_task":
                _tk, _, _tref = str(pk).partition(":")
                if _tk != "billgroup" or not _require_admin(auth):
                    return _todo_return(store, auth, False, "You cannot verify this task here.")
                try:
                    ok, msg, _rid = loaders.verify_receivable_bill_group(_tref, confirmed_by=get_current_user_id())
                except Exception as e:  # noqa: BLE001
                    ok, msg = False, error_toast(e, "Unable to confirm this payment.")["message"]
                return _todo_return(store, auth, ok, re.sub(r"\s*\[\[receipt:\d+\]\]", "", msg or "").strip())

            elif action == "todo_accept_handover" and entity == "todo_task":
                _tk, _, _tref = str(pk).partition(":")
                if _tk != "handover" or not _require_admin(auth) or not str(_tref).isdigit():
                    return _todo_return(store, auth, False, "You cannot accept this hand-over.")
                try:
                    row = db._execute("SELECT fn_guard_cash_handover_accept(%s, %s, %s) AS msg",
                                      (int(_tref), get_current_user_id(), get_current_society_id()), fetch_one=True) or {}
                    msg = row.get("msg") or "Done"
                except Exception as e:  # noqa: BLE001
                    msg = "Error: " + error_toast(e, "Unable to accept this hand-over.")["message"]
                ok = not str(msg).startswith("Error")
                return _todo_return(store, auth, ok, str(msg).replace("Error: ", "", 1).replace("Success: ", "", 1))

            elif action == "todo_open" and entity == "todo_task":
                _tk, _, _tref = str(pk).partition(":")
                if _tk == "concern" and str(_tref).isdigit():
                    store = nav_state.navigate_to(store, "profile_concern", "Concern Details", entity_pk=int(_tref))
                hide_kpis = True

            elif action == "verify_payment":
                if not _require_admin(auth):
                    toast = {"_toast": {"type": "error", "message": "Only society admin can verify"}}
                    return store, content, bc, {"display": "none"}, toast
                user_id = get_current_user_id() 
                ok, msg, expense_id = loaders.verify_payment(int(pk), confirmed_by=user_id, mode="cash", tds_pct=0)
                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
                content, bc, db_err = _render_current(store, auth)
                store["refresh"] = False
                kpi_style = {"display": "none"}
                if ok and expense_id:
                    store = nav_state.navigate_to(
                        store, "form_expense_print", "Print Expense",
                        prefill={"expense_id": expense_id}, entity_pk=expense_id,
                    )
                    kpi_style = {"display": "none"}
                    content, bc, db_err = _render_current(store, auth)
                return store, content, bc, kpi_style, toast

            # ── Verify expense (admin only, from expenses list) ────────────────────
            elif action == "verify_expense":
                if not _require_admin(auth):
                    toast = {"_toast": {"type": "error", "message": "Only society admin can verify"}}
                    return store, content, bc, {"display": "none"}, toast
                user_id = get_current_user_id() 
                ok, msg = loaders.verify_expense(int(pk), confirmed_by=user_id, society_id=get_current_society_id())
                # BUGFIX: same marker-leak as verify_receipt above — strip
                # the [[expense:<id>]] marker before it reaches the toast.
                msg = re.sub(r"\s*\[\[expense:\d+\]\]", "", msg).strip()
                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
                content, bc, db_err = _render_current(store, auth)
                store["refresh"] = False
                kpi_style = {"display": "none"}
                if ok:
                    store = nav_state.navigate_to(
                        store, "form_expense_print", "Print Expense",
                        prefill={"expense_id": int(pk)}, entity_pk=int(pk),
                    )
                    kpi_style = {"display": "none"}
                    content, bc, db_err = _render_current(store, auth)
                return store, content, bc, kpi_style, toast

            # ── Verify event ticket (admin only) ──────────────────────────────
            # entity == "event_ticket"   → parent ticket: verify full purchase
            #                             (receipt + all items → active)
            # entity == "event_ticket_items" → single item: verify only that item
            elif action == "verify_event_ticket":
                if not _require_admin(auth):
                    toast = {"_toast": {"type": "error", "message": "Admin only — cannot verify"}}
                    return store, content, bc, {"display": "none"}, toast
                user_id = get_current_user_id()
                entity = id_dict.get("entity")
                if entity in ("event_ticket_items", "event_ticket_item"):
                    # pk is event_ticket_items.id — verify only THIS item.
                    et_row = db._execute(
                        "SELECT status FROM event_ticket_items WHERE id = %s",
                        (int(pk),), fetch_one=True,
                    )
                    if not et_row:
                        toast = {"_toast": {"type": "error", "message": "Ticket item not found"}}
                        return store, content, bc, {"display": "none"}, toast
                    if et_row["status"] != "pending":
                        toast = {"_toast": {"type": "error", "message": "Only pending items verify"}}
                        return store, content, bc, {"display": "none"}, toast
                    ok, msg = loaders.verify_event_ticket_item(int(pk), user_id, sid)
                else:
                    # pk is event_tickets.id — verify the full purchase.
                    et_row = db._execute(
                        "SELECT status FROM event_tickets WHERE id = %s AND society_id = %s",
                        (int(pk), sid), fetch_one=True,
                    )
                    if not et_row:
                        toast = {"_toast": {"type": "error", "message": "Event ticket not found"}}
                        return store, content, bc, {"display": "none"}, toast
                    if et_row["status"] != "pending":
                        toast = {"_toast": {"type": "error", "message": "Only pending tickets verify"}}
                        return store, content, bc, {"display": "none"}, toast
                    ok, msg = loaders.verify_event_ticket(int(pk), user_id, None)
                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
                content, bc, db_err = _render_current(store, auth)
                store["refresh"] = False
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, toast

            # ── Toggle Duty (security profile — admin-only manual clock in/out) ────
            elif action == "toggle_duty":
                # Admin-only (profile_actions.py roles=["admin"]) — a guard's
                # own duty status is not self-service from this action.
                if not _require_admin(auth):
                    toast = {"_toast": {"type": "error", "message": "Only society admin can toggle a guard's duty status"}}
                    content, bc, db_err = _render_current(store, auth)
                    return store, content, bc, {"display": "none"}, toast
                # pk is security_staff.id (fn_security_list convention) —
                # gate_access.entity_id for role='SEC' now stores this same
                # ID directly, so no users.id resolution is needed here.
                ok, msg = loaders.toggle_security_duty(int(pk), sid)
                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, toast


            # ── Print Receipt (any role that can view the receipt) ────────────────
            elif action == "print_receipt":
                store = nav_state.navigate_to(
                    store, "form_receipt_print", "Print Receipt",
                    prefill={"receipt_id": pk},
                    entity_pk=pk,
                )
                hide_kpis = True

            # ── Maintenance invoice / demand letter (from a bill in Bills Due) ───
            elif action in ("print_invoice", "print_demand"):
                _inv = action == "print_invoice"
                store = nav_state.navigate_to(
                    store, "form_invoice_print" if _inv else "form_demand_print",
                    "Invoice" if _inv else "Demand Letter",
                    prefill={"receivable_id": pk}, entity_pk=pk,
                )
                hide_kpis = True

            # ── NOC Issue (apartment profile — admin only) ────────────────────────
            elif action == "issue_noc":
                noc      = loaders.check_noc_eligibility(int(pk))
                eligible = noc.get("eligible", False)
                store    = nav_state.navigate_to(
                    store, "form_noc_print", "Issue NOC",
                    prefill={
                        "apartment_id": pk,
                        "eligible":     eligible,
                        "reason":       noc.get("reason", ""),
                        "outstanding":  noc.get("outstanding", 0),
                    },
                    entity_pk=pk,
                )
                hide_kpis = True

            # ── Cashbook view ─────────────────────────────────────────────────────
            elif action == "show_cashbook":
                store = nav_state.navigate_to(
                    store, "list_cashbook", f"{entity.title()} Cashbook",
                    filters={"entity_id": pk},
                )
                hide_kpis = True

            # ── Pay Dues (apartment) — FIFO bulk payment form ─────────────────────
            elif action == "pay_dues":
                record = loaders.load_profile(entity, pk, sid) or {}
                prefill = {
                    "entity_id": pk,
                    "role": entity,
                    "amount": record.get("pending_dues") or record.get("overdue_dues"),
                    "mode": "cash",
                    "particulars": f"Maintenance Payment — {record.get('flat_number','Flat')}",
                }
                store = nav_state.navigate_to(
                    store, "form_pay_dues_new", "Pay Dues",
                    prefill=prefill, entity_pk=pk,
                )
                hide_kpis = True

            # ── Dispose asset (admin only, from asset profile) ────────────────────
            elif action == "dispose_asset":
                store = nav_state.navigate_to(
                    store, "form_asset_dispose_new", "Sell / Dispose Asset",
                    prefill={"asset_id": pk, "role": "assets"},
                    entity_pk=pk,
                )
                hide_kpis = True

            # ── Reverse a mistaken asset disposal (admin only) ─────────────────────
            elif action == "reverse_asset_disposal":
                store = nav_state.navigate_to(
                    store, "form_disposal_reverse_new", "Reverse Asset Disposal",
                    prefill={"kind": "asset", "row_id": pk}, entity_pk=pk,
                )
                hide_kpis = True

            # ── Redeem / sell a deposit, or reverse its disposal (admin only) ──────
            elif action == "dispose_deposit":
                store = nav_state.navigate_to(
                    store, "form_deposit_dispose_new", "Redeem / Sell Deposit",
                    prefill={"deposit_id": pk, "role": "deposits"}, entity_pk=pk,
                )
                hide_kpis = True
            elif action == "reverse_deposit_disposal":
                store = nav_state.navigate_to(
                    store, "form_disposal_reverse_new", "Reverse Deposit Disposal",
                    prefill={"kind": "deposit", "row_id": pk}, entity_pk=pk,
                )
                hide_kpis = True

            # ── Sell vendor pass (admin portal — from vendor profile) ─────────────
            elif action == "sell_vendor_pass":
                record = loaders.load_profile(entity, pk, sid) or {}
                store = nav_state.navigate_to(
                    store, "form_vendor_pass_new", "Sell Vendor Pass",
                    prefill={
                        # pk is now vendors.id (fn_vendors_list convention);
                        # fn_sell_vendor_pass needs the login's users.id,
                        # which load_profile now exposes as user_id.
                        "vendor_user_id": record.get("user_id"),
                        "entity_id":      record.get("vendor_id", pk),
                        "role":           "vendor",
                        # user_id NOT set here — handle_form_submit stamps admin's user_id from auth
                    },
                    entity_pk=pk,
                )
                hide_kpis = True

            # ── Show My Ledger (My Transactions) ──────────────────────────────────
            elif action == "show_my_ledger":
                mapped_role = "apartment"
                if entity in ("vendor", "vendors"): mapped_role = "vendor"
                elif entity in ("security", "security_staff"): mapped_role = "security"
                
                store = nav_state.navigate_to(
                    store, "form_my_ledger", "My Transactions",
                    prefill={
                        "entity_id": pk,
                        f"{mapped_role}_id": pk,
                        "role": mapped_role,
                    },
                    entity_pk=pk,
                )
                hide_kpis = True

            # ── Buy vendor pass (vendor portal — vendor buys own pass) ────────────
            elif action == "buy_vendor_pass":
                record = loaders.load_profile(entity, pk, sid) or {}
                store = nav_state.navigate_to(
                    store, "form_vendor_pass_new", "Buy Vendor Pass",
                    prefill={
                        "vendor_user_id": record.get("user_id"),
                        "entity_id":      record.get("vendor_id", pk),
                        "role":           "vendor",
                    },
                    entity_pk=pk,
                )
                hide_kpis = True

            # ── Sell tickets (admin portal — from event profile) ──────────────────
            elif action == "cancel_event":
                if not _require_admin(auth):
                    toast = {"_toast": {"type": "error", "message": "Admin only — cannot cancel events"}}
                    return store, content, bc, {"display": "none"}, toast
                if store.get("confirm_cancel_event") != str(pk):
                    store["confirm_cancel_event"] = str(pk)
                    toast = {"_toast": {"type": "warning", "message": (
                        "Cancelling voids every unused ticket and cannot be undone. Click Cancel Event again to confirm.")}}
                    return store, no_update, no_update, no_update, toast
                store.pop("confirm_cancel_event", None)
                ok, msg = loaders.cancel_event(int(pk), sid, get_current_user_id())
                if ok and len(store.get("stack", [])) > 1 and store["stack"][-1].get("card_id") == "profile_event":
                    store = nav_state.navigate_back(store, len(store["stack"]) - 2)
                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
                content, bc, db_err = _render_current(store, auth)
                store["refresh"] = False
                invalidate_kpi_cache()
                return store, content, bc, {"display": "none"}, toast

            # ── Sell tickets (admin) ─────────────────────────────────────────────
            elif action == "sell_event_ticket":
                store = nav_state.navigate_to(
                    store, "form_event_ticket_new", "Sell Tickets",
                    prefill={"event_id": pk, "role": "admin"},
                    entity_pk=pk,
                )
                hide_kpis = True

            # ── Buy tickets (apartment portal — apartment buys their own) ─────────
            elif action == "buy_event_ticket":
                store = nav_state.navigate_to(
                    store, "form_event_ticket_new", "Buy Tickets",
                    prefill={"event_id": pk, "role": "apartment"},
                    entity_pk=pk,
                )
                hide_kpis = True

            # ── Raise concern (apartment profile) ────────────────────────────────
            elif action == "new_concern":
                record = loaders.load_profile(entity, pk, sid) or {}
                pmap   = (DRILLDOWN_MAP.get(f"profile_{entity}", {}).get("actions", {})
                        .get(action, {}).get("prefill", {}))
                prefill = build_prefill(record, pmap) if pmap else {"flat_no": record.get("flat_number")}
                store = nav_state.navigate_to(
                    store, "form_concern_new", "Raise Concern",
                    prefill=prefill, entity_pk=pk,
                )
                hide_kpis = True

            # ── Subscribe / Unsubscribe channel (apartment owner) ────────────────
            elif action == "subscribe_channel" and entity == "channel":
                role = get_current_user_role()
                if role != "apartment":
                    toast = {"_toast": {"type": "error", "message": "Only apartment owners can manage channel subscriptions"}}
                    return store, content, bc, {"display": "none"}, toast

                apartment_id = get_current_linked_id()
                if not apartment_id:
                    toast = {"_toast": {"type": "error", "message": "Apartment not found. Please log in again."}}
                    return store, content, bc, {"display": "none"}, toast

                from app.security.authorization import Cap as _Cap
                from app.security.service_guard import audit_event as _audit
                from app.security.service_guard import authorize_resource as _authz_res
                from app.security.service_guard import blocks as _blocks
                from app.services.alert_service import (
                    list_channels,
                    subscribe_channel,
                    unsubscribe_channel,
                )

                # Action-level authorization (RWA3 WP4 item 2): resolve the
                # channel in the caller's own society before any write, so a
                # forged pk from another tenant is a plain "not found".
                try:
                    _chan_id = int(pk)
                except (TypeError, ValueError):
                    _chan_id = None
                _dec, _ = _authz_res(_Cap.CHANNEL_SUBSCRIBE, "alert_channel",
                                     "alert_channels", _chan_id)
                if _chan_id is None or _blocks(_dec):
                    toast = {"_toast": {"type": "error", "message": "Channel not found"}}
                    return store, content, bc, {"display": "none"}, toast

                channels = list_channels(sid, apartment_id=apartment_id, is_admin=False)
                ch = next((c for c in channels if c["id"] == _chan_id), None)
                currently_subscribed = ch.get("is_subscribed", False) if ch else False

                if currently_subscribed:
                    ok, msg = unsubscribe_channel(channel_id=_chan_id, apartment_id=apartment_id,
                                                  society_id=sid)
                    _verb = "channel.unsubscribe"
                else:
                    ok, msg = subscribe_channel(channel_id=_chan_id, apartment_id=apartment_id,
                                                society_id=sid)
                    _verb = "channel.subscribe"
                if ok:
                    _audit(_verb, "alert_channel", _chan_id, after={"apartment_id": apartment_id},
                           permission_used=_Cap.CHANNEL_SUBSCRIBE)

                store["refresh"] = True
                toast = {"_toast": {"type": "success" if ok else "error", "message": msg or "Action failed"}}
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"}
                return store, content, bc, kpi_style, toast

            # ── Trigger Channel Alert (admin / security) ─────────────────────────
            elif action == "trigger_alert" and entity == "channel":
                role = get_current_user_role()
                if role not in ("admin", "security"):
                    toast = {"_toast": {"type": "error", "message": "Only admin or security can trigger channel alerts"}}
                    return store, content, bc, {"display": "none"}, toast

                user_id = get_current_user_id()
                society_id = get_current_society_id()
                if not society_id:
                    toast = {"_toast": {"type": "error", "message": "Session expired"}}
                    return store, content, bc, {"display": "none"}, toast

                try:
                    from app.services.alert_service import trigger_channel_alert
                    ok, msg, data = trigger_channel_alert(int(pk), user_id, society_id)
                    toast_type = "success"
                    if data and data.get("state") == "resolved":
                        toast_type = "info"
                    store["refresh"] = True
                    toast = {"_toast": {"type": toast_type if ok else "error", "message": msg or "Alert triggered"}}
                    content, bc, db_err = _render_current(store, auth)
                    kpi_style = {"display": "none"}
                    return store, content, bc, kpi_style, toast
                except Exception as e:  # noqa: BLE001
                    toast = {"_toast": error_toast(e, "Unable to trigger this alert.")}
                    return store, content, bc, {"display": "none"}, toast

            # ── Create Channel (admin only) ─────────────────────────────────────
            elif action == "create_channel" and entity == "channel":
                if not _require_admin(auth):
                    toast = {"_toast": {"type": "error", "message": "Only society admin can create channels"}}
                    return store, content, bc, {"display": "none"}, toast
                store = nav_state.navigate_to(
                    store, "form_channel_new", "Create Channel",
                )
                hide_kpis = True

            else:
                # ── Generic edit / other action ───────────────────────────────────
                nav_target = (DRILLDOWN_MAP.get(f"profile_{entity}", {}).get("actions", {})
                        .get(action, {}).get("target"))
                if nav_target:
                    record = loaders.load_profile(entity, pk, sid) or {}
                    pmap   = (DRILLDOWN_MAP.get(f"profile_{entity}", {}).get("actions", {})
                            .get(action, {}).get("prefill", {}))
                    prefill = build_prefill(record, pmap) if pmap else dict(record)
                    store = nav_state.navigate_to(
                        store, nav_target, action.replace("_", " ").title(),
                        prefill=prefill, entity_pk=pk,
                    )
                    hide_kpis = True
                else:
                    hide_kpis = len(store.get("stack", [])) > 1
        # ── Breadcrumb back ───────────────────────────────────────────────
        elif trig_type == "breadcrumb-click":
            index = id_dict.get("index", 0)
            if index == -1:
                store = nav_state.initial_state(role, sid)
                hide_kpis = False
            else:
                store = nav_state.navigate_back(store, index)
                hide_kpis = len(store.get("stack", [])) > 1

        # ── Search ────────────────────────────────────────────────────────
        elif trig_type == "list-search":
            entity = id_dict.get("entity")
            store.setdefault("list_search", {})[entity] = trig["value"] or ""
            store.setdefault("list_pages", {})[entity] = 1
            hide_kpis = True

        # ── Financial-year select (cashbook / ledger) ───────────────────────
        # Unlike list-filter/list-search (which filter already-loaded rows
        # client-side), this has to change the underlying SQL call — both
        # fn_cashbook_paired_v3 and fn_account_ledger_fy take the FY as a
        # real argument. So it's stored separately (list_fy) and read
        # straight into `filters["financial_year"]` in _render_card below,
        # before loaders.load_list runs — not merged into list_filter.
        elif trig_type == "list-fy-select":
            entity = id_dict.get("entity")
            store.setdefault("list_fy", {})[entity] = trig["value"]
            store.setdefault("list_pages", {})[entity] = 1
            hide_kpis = True

        # ── Month select (cashbook only) ─────────────────────────────────────
        # Same reasoning as list-fy-select just above: fn_cashbook_month_page
        # takes the month as a real SQL argument, so it's stored separately
        # (list_month) and read into `filters["month"]` in _render_card below.
        # "" (the "All months" option) clears back to the plain whole-FY
        # fn_cashbook_paired_v3 view.
        elif trig_type == "list-month-select":
            entity = id_dict.get("entity")
            store.setdefault("list_month", {})[entity] = trig["value"] or None
            store.setdefault("list_pages", {})[entity] = 1
            hide_kpis = True

        # ── Ledger Account select (ledger only) ──────────────────────────────
        # Same reasoning as list-fy-select/list-month-select above:
        # fn_account_ledger_fy takes account_id as a real SQL argument, so
        # it's stored separately (list_account) and read into
        # `filters["account_id"]` in _render_card below. This is now a
        # SECOND way account_id can get set (the first being
        # registry.py's profile_account "show_ledger" action, which
        # prefills it via navigate_to) — this dropdown lets you switch
        # accounts without leaving the Ledger card at all.
        elif trig_type == "list-account-select":
            entity = id_dict.get("entity")
            store.setdefault("list_account", {})[entity] = trig["value"] or None
            store.setdefault("list_pages", {})[entity] = 1
            hide_kpis = True

        # ── Pagination ────────────────────────────────────────────────────
        elif trig_type in ("list-page-prev", "list-page-next"):
            entity = id_dict.get("entity")
            pages = store.setdefault("list_pages", {})
            cur = pages.get(entity, 1)
            pages[entity] = max(1, cur + (1 if trig_type == "list-page-next" else -1))
            hide_kpis = True

        # ── New button ────────────────────────────────────────────────────
        elif trig_type in ("btn-new", "btn-new-sidebar", "empty-action"):
            entity = id_dict.get("entity")
            _new_map = {
                "receipts": "form_receipt_new",
                "expenses": "form_expense_new",
                "cashbook": "form_receipt_new",
                "master_society": "form_master_society_new",
                "master_societies": "form_master_society_new",
            }
            target = _new_map.get(entity, f"form_{to_singular(entity)}_new")

            if trig_type == "btn-new-sidebar":
                _list_map = {
                    "receipt": "list_receipts",
                    "expense": "list_expenses",
                    "security": "list_security",
                    "attendance": "list_attendance",
                    "apt_charge": "list_apt_charges",
                    "master_society": "list_master_societies",
                }
                base_card = _list_map.get(entity, f"list_{entity}s")
                base_label = entity.replace('_', ' ').title() + "s"
                if entity == "security":
                    base_label = "Users"
                elif entity == "attendance":
                    base_label = "Attendance"

                store = {
                    "stack": [{
                        "card_id": base_card,
                        "label": base_label,
                        "filters": {},
                        "prefill": {},
                        "entity_pk": None,
                        "entity_label": None
                    }],
                    "active_card": base_card,
                    "prefill": {},
                    "filters": {}
                }

            # Build a smart prefill for New forms by propagating current filters
            # and any existing prefill context. This makes creating a new entity
            # from a filtered list seamless (e.g., New Receipt from Apartment list).
            cur_prefill = nav_state.get_prefill(store) or {}
            cur_filters = nav_state.get_filters(store) or {}
            prefill = {**cur_prefill}

            # Merge filters into prefill (forms will ignore unknown keys)
            for k, v in (cur_filters or {}).items():
                # don't overwrite explicit prefill values
                if k not in prefill:
                    prefill[k] = v

            # Special handling: for receipts/expenses/cashbook forms, if a
            # specific entity id filter exists (apartment_id/vendor_id/security_id)
            # map it to entity_id + role expected by transaction forms.
            if target and (
                "receipt" in target
                or "expense" in target
                or "transaction" in target
                or "cashbook" in target
            ) and not prefill.get("entity_id"):
                for fk, etype in (
                    ("apartment_id", "apartment"),
                    ("vendor_id", "vendor"),
                    ("security_id", "security"),
                ):
                    if cur_filters.get(fk):
                        prefill["entity_id"] = cur_filters.get(fk)
                        prefill["role"] = etype
                        break

            # Outside the receipt/expense block above: every New button must navigate, not only those.
            _singular = "master_society" if entity in ("master_society", "master_societies") else to_singular(entity)
            store = nav_state.navigate_to(
                store,
                target,
                f"New {_singular.replace('_', ' ').title()}",
                prefill=prefill,
            )
            hide_kpis = True

        else:
            hide_kpis = len(store.get("stack", [])) > 1

        content, bc, db_err = _render_current(store, auth)
        kpi_style = {"display": "none"} if hide_kpis else {"display": "grid"}
        if db_err:
            toast_data = {"_toast": {"type": "error", "message": db_err}}
        else:
            toast_data = no_update
        return store, content, bc, kpi_style, toast_data

    # ── 1b. TOAST → OPEN RECEIPT(S) ─────────────────────────────────────────
    # "View Receipt"/"View N Receipts" button rendered inside the toast by
    # shell_callbacks.show_toast when a pay-dues save's toast carries a
    # view_receipts action (see _save_pay_dues / _save_pay_due_bg / the
    # bill-group confirm queue). Separate callback (allow_duplicate on the
    # shared drilldown Outputs) rather than folding into route_drilldown —
    # keeps that already-large router's Input list/signature untouched.
    @app.callback(
        Output("drilldown-store", "data", allow_duplicate=True),
        Output("drill-content", "children", allow_duplicate=True),
        Output("drill-breadcrumb", "children", allow_duplicate=True),
        Output("kpi-row", "style", allow_duplicate=True),
        Input({"type": "toast-view-receipts", "ids": ALL}, "n_clicks"),
        State("drilldown-store", "data"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def open_receipts_from_toast(n_clicks_list, store, auth):
        # Only act on an actual click. The pattern-matching ALL input also
        # fires when the toast is first rendered (n_clicks is None) and when
        # the toast is later removed from the layout (empty list); both must
        # be ignored so we don't (a) open the receipt before the user clicks
        # or (b) raise a PreventUpdate when the toast is dismissed.
        triggered = ctx.triggered
        if not triggered or not triggered[0].get("value"):
            raise PreventUpdate
        comp = ctx.triggered_id
        if not comp or comp.get("type") != "toast-view-receipts":
            raise PreventUpdate

        ids = [int(i) for i in (comp.get("ids") or "").split(",") if i.strip().isdigit()]
        if not ids:
            raise PreventUpdate

        role = get_current_user_role()
        sid = get_current_society_id()
        store = store or nav_state.initial_state(role, sid)

        if len(ids) == 1:
            store = nav_state.navigate_to(
                store, "form_receipt_print", "Print Receipt",
                prefill={"receipt_id": ids[0]}, entity_pk=ids[0],
            )
        else:
            # Scope the list to whichever apartment these receipts belong
            # to (they're always from the same payment event / apartment).
            rec = db._execute(
                "SELECT entity_id, role FROM receipts WHERE id = %s",
                (ids[0],), fetch_one=True,
            )
            filters = {"entity_id": rec["entity_id"], "role": rec["role"]} if rec else {}
            store = nav_state.navigate_to(store, "list_receipts", "Receipts", filters=filters)

        hide_kpis = len(store.get("stack", [])) > 1
        content, bc, _db_err = _render_current(store, auth)
        kpi_style = {"display": "none"} if hide_kpis else {"display": "grid"}
        return store, content, bc, kpi_style

    # ── 2. FORM SUBMIT ────────────────────────────────────────────────────────
    
    @app.callback(
        Output("drilldown-store", "data", allow_duplicate=True),
        Output("drill-content", "children", allow_duplicate=True),
        Output("drill-breadcrumb", "children", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Output("kpi-row", "style", allow_duplicate=True),
        Input({"type": "form-submit", "entity": ALL, "card_id": ALL}, "n_clicks"),
        State({"type": "form-field", "entity": ALL, "field": ALL}, "value"),
        State({"type": "form-field-hidden", "entity": ALL, "field": ALL}, "value"),
        State({"type": "form-field-date", "entity": ALL, "field": ALL}, "date"),
        State({"type": "reg-cert-store", "entity": ALL, "field": ALL}, "data"),
        State("drilldown-store", "data"),
        State("auth-store", "data"),
        State("op-token-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def handle_form_submit(n_clicks_list, _fv, _hv, _dv, _rcs, store, auth, op_token=None):
        # ── Guard: nothing triggered or all zero-clicks ──────────────────────
        if not ctx.triggered or not ctx.triggered[0]["value"]:
            return no_update, no_update, no_update, no_update, no_update

        trig = ctx.triggered[0]
        try:
            id_dict = json.loads(trig["prop_id"].split(".")[0])
        except Exception:  # noqa: BLE001
            return no_update, no_update, no_update, no_update, no_update

        entity_singular = _resolve_entity_singular(id_dict)
        sid = get_current_society_id()
        store = store or {}
        store.setdefault("prefill", {})
        store.setdefault("stack", [])
        card_id=id_dict.get("card_id","")

        # ── SECURITY (Phase 4 #15) ──────────────────────────────────────────
        # _PORTAL_PERMS / PROFILE_ACTIONS "roles" lists previously only
        # controlled whether a New/Edit button was *shown* in the UI — this
        # save callback never re-checked permission itself, so a crafted
        # request hitting it directly (e.g. a raw POST replaying this
        # callback's payload) could write regardless of role, even with no
        # button ever rendered. Gate the actual write here.
        #
        # A few pseudo-entities (pay_dues, vendor_pass, asset_dispose) are
        # hand-built forms with no schema-driven _PORTAL_PERMS entry — their
        # access is defined by PROFILE_ACTIONS' "roles" list instead, so
        # they're checked against that same list here rather than against
        # _PORTAL_PERMS (which would otherwise deny them for everyone but
        # admin, breaking e.g. a vendor buying their own pass).
        _SPECIAL_ENTITY_ROLES = {
            "pay_due": {"admin", "apartment"}, "pay_dues": {"admin", "apartment"},
            "pay_due_bg": {"admin", "apartment"}, "pay_due_selective": {"admin", "apartment"},
            "todo_reject": {"admin", "apartment"}, "cash_handover": {"security"},
            "reverse_entry": {"admin", "accountant", "apartment", "security"},
            "check_decide": {"admin", "accountant", "supervisor", "apartment", "security"},
            "verify_receivable_amt": {"admin"}, "reject_receivable_amt": {"admin"},
            "asset_dispose": {"admin"}, "asset_dispose_new": {"admin"},
            "deposit": {"admin"}, "deposit_new": {"admin"},
            "deposit_dispose": {"admin"}, "deposit_dispose_new": {"admin"},
            "disposal_reverse": {"admin"}, "disposal_reverse_new": {"admin"},
            "vendor_pass": {"admin", "vendor"}, "vendor_pass_new": {"admin", "vendor"},
            "event_ticket": {"admin", "apartment", "security", "staff", "supervisor", "accountant", "auditor", "ca", "adviser"}, "event_ticket_new": {"admin", "apartment", "security", "staff", "supervisor", "accountant", "auditor", "ca", "adviser"},
            "master_society": {"master"},
        }
        _actor_role = get_current_user_role()
        if entity_singular in _SPECIAL_ENTITY_ROLES:
            _write_allowed = _actor_role in _SPECIAL_ENTITY_ROLES[entity_singular]
        else:
            _required_action = "edit" if "edit" in card_id else "new"
            _write_allowed = _required_action in renderers._perms_for(_actor_role, to_plural(entity_singular))
        if not _write_allowed:
            return (
                store,
                no_update,
                no_update,
                {"type": "error", "message": "You don't have permission to do that."},
                no_update,
            )

        # ── Action-level authorization (RWA3 WP4 item 2, resident slice) ─────
        # The role sets above only say "an apartment may touch this entity".
        # They cannot tell an owner from a visitor, nor a tenant from an owner.
        # Resident-initiated creates are therefore also checked against the
        # capability policy, using the DB-verified user_type from the server
        # principal. Admin paths are unchanged here (admin slice, PR 5).
        # concern.create / event.ticket.purchase depart from legacy for a few
        # user types, so they start in shadow (see SHADOW_BY_DEFAULT).
        from app.security.authorization import Cap as _Cap
        from app.security.service_guard import blocks, check
        _cap_gate = None
        if _actor_role == "apartment" and entity_singular == "concern" and "edit" not in card_id:
            _cap_gate = (_Cap.CONCERN_CREATE, "concern")
        elif (_actor_role in ("apartment", "vendor", "security")
              and entity_singular in ("event_ticket", "event_ticket_new")):
            _cap_gate = (_Cap.EVENT_TICKET_PURCHASE, "event_ticket")
        if _cap_gate is not None:
            _gate = (check(_Cap.CONCERN_CREATE, "concern", target_society_id=sid)
                     if _cap_gate[0] == _Cap.CONCERN_CREATE
                     else check(_Cap.EVENT_TICKET_PURCHASE, "event_ticket", target_society_id=sid))
            if blocks(_gate):
                return (
                    store,
                    no_update,
                    no_update,
                    {"type": "error", "message": "You don't have permission to do that."},
                    no_update,
                )


        # ── 1. Collect form-field values for THIS entity only ────────────────
        form_data: dict = {}

        for key, val in ctx.states.items():
            try:
                k_dict = json.loads(key.split(".")[0])
            except Exception:  # noqa: BLE001, S112
                continue
            if k_dict.get("type") not in ("form-field", "form-field-date"):
                continue
            # NOTE: must use the guarded resolver here, not bare to_singular().
            # to_singular("vendor_pass") falls through to .rstrip('s'), which
            # strips BOTH trailing s's ("vendor_pass" → "vendor_pa") since
            # "vendor_pass" isn't a key in ENTITY_MAP. That mismatched
            # entity_singular ("vendor_pass" from _resolve_entity_singular)
            # against every field's resolved entity ("vendor_pa"), so every
            # field was silently skipped and pass_type/mode/etc never made it
            # into form_data — surfacing downstream as "Please select a pass
            # type" even though the user had selected one. Same class of bug
            # as pay_due/pay_dues, which is why the guard exists at all.
            if _resolve_entity_singular(k_dict) != entity_singular:
                continue
            if val not in (None, ""):
                form_data[k_dict.get("field")] = val

        # ── 2. Overlay form-field-hidden values (images / camera b64) ────────
        for key, val in ctx.states.items():
            try:
                k_dict = json.loads(key.split(".")[0])
            except Exception:  # noqa: BLE001, S112
                continue
            if k_dict.get("type") != "form-field-hidden":
                continue
            if _resolve_entity_singular(k_dict) != entity_singular:
                continue
            if val:
                form_data[k_dict.get("field")] = val

        # ── 3. Normalise asset paths coming from dcc.Upload hidden fields ─────
        #       Upload stores full web path; we only want the filename.
        for field, val in list(form_data.items()):
            if (
                isinstance(val, str)
                and "/assets/" in val
                and not val.startswith("data:")
            ):
                form_data[field] = val.split("/")[-1]

        # ── 4. Save camera-captured base64 images to disk ─────────────────────
        #       The camera snap puts "data:image/jpeg;base64,..." into hidden
        #       inputs.  We decode, resize, and save them before _save_entity.
        for field, val in list(form_data.items()):
            if isinstance(val, str) and val.startswith("data:image"):
                try:
                    _header, _b64data = val.split(",", 1)
                    _decoded = __import__("base64").b64decode(_b64data)
                    from app.dash_apps.drilldown.image_utils import compress_to_webp

                    _webp_bytes = compress_to_webp(_decoded)
                    if _webp_bytes is None:
                        raise ValueError("Could not compress image below 50 KB")

                    if sid:
                        _dir = ASSETS_ROOT / str(sid)
                    else:
                        _dir = (ASSETS_ROOT / "default") / entity_singular
                    _dir.mkdir(parents=True, exist_ok=True)
                    _fname = f"{field}_cam_{now_ist().strftime('%Y%m%d_%H%M%S')}.webp"
                    with open(_dir / _fname, "wb") as _f:
                        _f.write(_webp_bytes)
                    form_data[field] = _fname
                except Exception as _cam_err:  # noqa: BLE001
                    print(f"⚠️  Camera image save error [{field}]: {_cam_err}")
                    del form_data[field]
        # ── 5. Merge with prefill from store ──────────────────────────────────
        #       prefill supplies defaults (entity pk, context ids, etc.)
        #       form_data (user input) wins on conflict.
        prefill = nav_state.get_prefill(store)
        # Normalise any asset paths that crept into prefill
        for field, val in list(prefill.items()):
            if isinstance(val, str) and "/assets/" in val:
                prefill[field] = val.split("/")[-1]

        merged = {**prefill, **form_data}

        # ── 5b. Normalise dd/mm/yyyy date entries to ISO yyyy-mm-dd ────────────
        #       Date-entry inputs present dd/mm/yyyy to the user; the backend and
        #       DB expect the canonical yyyy-mm-dd string, so convert on submit.
        for _f, _v in list(merged.items()):
            if isinstance(_v, str):
                _iso = renderers._parse_date_entry(_v)
                if _iso is not None:
                    merged[_f] = _iso

        merged["society_id"] = sid
        merged['caller_role']= get_current_user_role()
        # Always stamp user_id — form fields never collect it, but
        # _save_pay_dues / _save_vendor_pass / _save_asset_dispose /
        # _save_concern / receipts, etc. need it as confirmed_by /
        # created_by / updated_by.
        #
        # SECURITY: auth-store is a browser dcc.Store and can be edited via
        # devtools, so it must never be trusted for who-did-what. Prefer the
        # server-side Flask-Login session (set at login) here; only fall
        # back to the client-supplied auth value if no server session is
        # present, so writes don't silently fail during rollout — but that
        # fallback path is NOT audit-trustworthy.
        _server_uid = get_current_user_id()
        if _server_uid is not None:
            merged["user_id"] = _server_uid
        elif not merged.get("user_id"):
            merged["user_id"] = get_current_user_id()

        # Owner-initiated receipts (Pay Dues) must always be attributed to
        # the owner's own flat — never trust entity_id/role coming back from
        # the form for this, since those are ordinary client-side inputs and
        # an owner could otherwise submit a "payment" against someone else's
        # apartment. Security keeps entity_id/role editable since they're
        # legitimately recording someone else's payment.
        if merged['caller_role'] == "apartment" and entity_singular == "receipt":
            merged["entity_id"] = get_current_linked_id()
            merged["role"] = "apartment"
        if merged['caller_role'] == "vendor" and entity_singular == "receipt":
            merged["entity_id"] = get_current_linked_id()
            merged["role"] = "vendor"
        if merged['caller_role'] == "apartment" and entity_singular == "pay_due_selective":
            merged["entity_id"] = get_current_linked_id()

        # Owner-initiated event ticket purchases must always be billed to
        # the buyer's own account — never trust apt_user_id coming back from
        # the form for this. It travels as an ordinary hidden form field
        # (see the form_event_ticket_new prefill above), so without this a
        # buyer could edit that field and have a ticket purchase attributed
        # to a different apartment/vendor/security user entirely —
        # _save_event_ticket passes it straight through to
        # event_service.book_event_tickets(user_id=...), which is a real
        # financial write (receivable/charge), not just display. Admin
        # keeps it fully editable, since picking which apartment is buying
        # is the whole point of that path for them.
        # 2026-08: widened from apartment-only to apartment/vendor/security
        # alongside opening "Buy Tickets" to all three portals.
        if merged['caller_role'] in ("apartment", "vendor", "security") and entity_singular in ("event_ticket", "event_ticket_new"):
            merged["apt_user_id"] = get_current_user_id()

        # Owner-initiated concerns must always be raised against the owner's
        # own flat — never trust apartment_id coming back from the form for
        # this. concerns.apartment_id is an ordinary schema-driven FK
        # dropdown shared with Admin's "pick any flat" picker, so without
        # this an owner could edit that dropdown and submit a concern
        # against a different apartment. Admin/master keep it fully
        # editable, since picking the right flat is the whole point of that
        # picker for them. See Concerns_Workflow_Review.md round 2.
        if merged['caller_role'] == "apartment" and entity_singular == "concern":
            merged["apartment_id"] = get_current_linked_id()
        # ── 6. Master Society Creation Intercept ─────────────────────────────
        if entity_singular == "master_society" and card_id == "form_master_society_new":
            name = (merged.get("name") or "").strip()
            from app.services import op_progress
            from app.services.society_service import (
                SocietyCreateError,
                create_society_checked,
                payload_from_master_form,
            )
            _trk = op_progress.begin(op_token, "society_register", "Registering the society", steps_total=5, society_id=None)
            try:
                # The registration certificate is REQUIRED at creation. Annex E blocks sealing the Agreement without it and
                # the admin has no screen to upload it later, so a society created without one would be stuck for good.
                # File it first (content-addressed, no database needed) and write its hash onto the society row in the
                # same INSERT: from then on the Annex E control is satisfied even if the evidence row below fails.
                from app.services.paper_evidence import decode_upload
                from app.services.society_service import store_registration_certificate
                cert = next((d for d in (_rcs or []) if isinstance(d, dict) and d.get("contents")), None)
                if not cert:
                    raise SocietyCreateError("Upload the registration certificate before creating the society.")
                _trk.step(1, "Checking the registration certificate")
                cert_raw = decode_upload(cert["contents"])
                if not cert_raw:
                    raise SocietyCreateError("The registration certificate could not be read. Please upload it again.")
                cert_name = cert.get("filename") or "registration_certificate.pdf"
                _stored_cert, cert_sha = store_registration_certificate(cert_name, cert_raw)  # validates type/size/magic
                _trk.step(2, "Creating the society, its chart of accounts and the administrator login")
                _payload = payload_from_master_form(merged, get_current_user_id())
                _payload["reg_cert_hash"] = cert_sha
                _payload["reg_cert_file"] = cert_name
                nsid = create_society_checked(_payload)
                if not nsid:
                    _trk.fail("Failed")
                    return (store, no_update, no_update, 
                            {"type": "error", "message": "Failed to create society."}, 
                            no_update)
                _trk.step(3, "Society created. Filing the registration certificate")

                # The certificate's hash and file name are already on the society row (see above), which is what Annex E
                # needs. This adds the onboarding_evidence row so the certificate also shows in the evidence register and
                # paired intake. If that row cannot be written the society is still sound, but the master must be told:
                # it used to be logged and then reported as a plain success.
                _cert_warning = None
                try:
                    from app.services import onboarding_service as obsvc
                    obsvc.store_evidence_file(
                        nsid, "registration_certificate", None, cert_name, cert_raw, get_current_user_id(),
                        {"kind": "registration_certificate", "source": "master_registration"},
                    )
                except Exception:  # noqa: BLE001
                    log.exception("could not store registration certificate evidence for society %s", nsid)
                    _cert_warning = ("The certificate is recorded on the society, but it could not be added to the "
                                     "evidence register. Tell the platform operator.")

                # Success: redirect to the master societies list ("total societies")
                _trk.step(4, "Opening the societies list")
                store = nav_state.navigate_to(store, "list_master_societies", "All Societies")
                hide_kpis = len(store.get("stack", [])) > 1
                content, bc, db_err = _render_current(store, auth)
                kpi_style = {"display": "none"} if hide_kpis else {"display": "grid"}
                _trk.done("Society registered")
                from app.utils.ux_toasts import celebration
                return (
                    store,
                    content,
                    bc,
                    {"type": "warning" if _cert_warning else "success",
                     "message": f"Society '{name}' created successfully!" + (f" {_cert_warning}" if _cert_warning else ""),
                     "celebrate": celebration(
                         "registered", f"{name} is registered",
                         "The society is on the platform. The administrator can now sign in and begin onboarding.",
                         key=f"eh-registered-{nsid}")},
                    kpi_style,
                )
            except SocietyCreateError as e:
                _trk.fail("Failed")
                return (store, no_update, no_update,
                        {"type": "error", "message": str(e)},
                        no_update)
            except Exception as e:  # noqa: BLE001
                _trk.fail("Failed")
                return (store, no_update, no_update,
                        error_toast(e, "Unable to create the society. Please try again."),
                        no_update)
                        
        if entity_singular == "societies" and "edit" in card_id:
            name = (merged.get("name") or "").strip()
            address = (merged.get("address") or "").strip()
            pan = (merged.get("PAN_number") or "").strip()
            reg_num = (merged.get("registration_number") or "").strip()
            validity_date = merged.get("plan_validity")
            
            if not all([name, address, pan, reg_num, validity_date]):
                return (store, no_update, no_update, 
                        {"type": "error", "message": "All essential fields (Name, Address, PAN, Registration, Validity Date) are required."}, 
                        no_update)

        # ── 6. Smart receipt defaults (date + account) ────────────────────────
        #       Applied only when submitting a new receipt/expense form and the
        #       user left the date or account blank.
        if entity_singular in ("receipt", "expense") and "edit" not in card_id:
            _date_field = "receipt_date" if entity_singular == "receipt" else "expense_date"
            if not merged.get(_date_field):
                merged[_date_field] = now_ist().strftime("%Y-%m-%d")

            # Default account = first Cr account named 'Society Charges' (receipts only). EXP-L4: an expense has no
            # default account: the first Dr account in the chart is the "Assets" group header, so a blank account
            # used to book the expense to the wrong place. The person must choose the account.
            if not merged.get("acc_id") and sid and entity_singular == "receipt":
                _drcr = "Cr"
                _acc = _get_account_by_name(sid, "Society Charges")
                if not _acc:  # fall back to any Cr/Dr account
                    try:
                        _acc = db._execute(
                            "SELECT id, name FROM accounts "
                            "WHERE society_id=%s AND drcr_account=%s LIMIT 1",
                            (sid, _drcr),
                            fetch_one=True,
                        )
                    except Exception:  # noqa: BLE001
                        _acc = None
                if _acc:
                    merged["acc_id"] = _acc["id"]

        # ── 6b. Row-level ownership enforcement for self-entity edits ──────────
        # The Phase 4 #15 gate above checks "can this role edit this entity
        # TYPE" but not "is this THEIR OWN row" — merged["id"] is just
        # whatever the hidden id field on the form holds, which is an
        # ordinary client-supplied value like any other. For apartment/
        # vendor/security editing their own profile (apartments/vendors/
        # security), that matters a lot more than it sounds: _save_user_entity
        # also resets password_hash keyed off this exact same pk when a new
        # password is submitted, so an unenforced pk here isn't just "edit
        # someone else's mobile number" — it's an account-takeover path.
        # Admin/master are exempt since legitimately editing arbitrary rows
        # is their job.
        if "edit" in card_id and _actor_role not in ("admin", "master"):
            _own_pk = None
            if entity_singular == "apartment":
                # linked_id is apartments.id for an apartment-role login —
                # the same server-side value the ownership gates above trust.
                _own_pk = get_current_linked_id()
            elif entity_singular in ("vendor", "security"):
                _own_pk = get_current_user_id()
            if _own_pk is not None:
                _submitted_id = merged.get("id")
                if _submitted_id and str(_submitted_id) != str(_own_pk):
                    print(f"⚠️  Row-ownership mismatch: {_actor_role} user_id={get_current_user_id()} "
                          f"submitted id={_submitted_id!r} for own-entity edit of '{entity_singular}', "
                          f"forced to own pk={_own_pk}")
                merged["id"] = _own_pk

        # ── 6c. Apartment limit check ─────────────────────────────────────────
        # Ensure that the number of apartments does not exceed the society's plan limit.
        if entity_singular == "apartment" and "edit" not in card_id and sid:
            try:
                from app.services.plan_limits import remaining_apartment_slots
                slots_left, soc_plan, limit = remaining_apartment_slots(sid)
                if slots_left <= 0:
                    return (
                        store,
                        no_update,
                        no_update,
                        {"type": "error", "message": f"Society plan '{soc_plan}' limit reached ({limit} apartments). Cannot add more."},
                        no_update,
                    )
            except Exception as e:  # noqa: BLE001
                print(f"⚠️  Error checking apartment limit: {e}")

        # ── 7. Call the appropriate save handler ──────────────────────────────
        ok, msg, new_id = _save_entity(entity_singular, card_id, merged)

        # A few save handlers (pay_due, pay_due_bg) embed a parseable
        # Save handlers embed navigation markers in their success message so
        # the post-save router knows which profile to auto-open:
        #   [[receipt:<id>]]  Pay Dues → receipt print (and toast "View Receipt")
        #   [[expense:<id>]]   New Expense → expense print (and toast "View Expense")
        #   [[pass:<id>]]      Sell/Buy Pass → Vendor Pass profile (print/save/email)
        #   [[ticket:<id>]]    Sell/Buy Event → Event Ticket profile (print/save/email)
        #   [[vendor:<id>]]    vendor profile PK backing a pass (kept for completeness)
        # These are stripped from the user-facing toast text below.
        receipt_ids, expense_ids, pass_ids, ticket_ids, vendor_ids = [], [], [], [], []
        back_levels = 1
        _bm = re.search(r"\[\[back:(\d+)\]\]", msg or "")
        if ok and _bm:
            back_levels = max(1, int(_bm.group(1)))
            # "[[back:2]]" means form + the profile it was opened from. A To Do task opens its form straight from the
            # list, so there is no profile in between: going back 2 would overshoot past the list to the dashboard.
            _stk = (store or {}).get("stack") or []
            if back_levels > 1 and len(_stk) >= 2 and not str(_stk[-2].get("card_id", "")).startswith("profile_"):
                back_levels -= 1
        _push_warn = bool(ok and msg and _PUSH_WARN_MARKER in msg)
        if _push_warn:
            msg = msg.replace(_PUSH_WARN_MARKER, "").strip()
        if ok and msg:
            def _pull(pattern, bucket):
                found = re.findall(pattern, msg)
                if found:
                    bucket.extend(int(x) for x in found)
                    return True
                return False
            _pull(r"\[\[receipt:(\d+)\]\]", receipt_ids)
            _pull(r"\[\[expense:(\d+)\]\]", expense_ids)
            _pull(r"\[\[pass:(\d+)\]\]", pass_ids)
            _pull(r"\[\[ticket:(\d+)\]\]", ticket_ids)
            _pull(r"\[\[vendor:(\d+)\]\]", vendor_ids)
            msg = re.sub(r"\s*\[\[(receipt|expense|pass|ticket|vendor|back):\d+\]\]", "", msg).strip()

        if ok:
            # KPI cards read counts/sums derived from whatever this save just
            # touched (receivables, transactions, concerns, assets, …) — the
            # in-memory KPI cache has no other invalidation hook (see
            # card_catalogue_callbacks.py), so without this every KPI on
            # screen could keep showing pre-save numbers for up to
            # _CACHE_TTL_SECONDS after a successful write.
            invalidate_kpi_cache()

        if not ok:
            # Persist what the user typed so the form re-fills on re-render
            store["prefill"] = merged
            if store.get("stack"):
                store["stack"][-1]["prefill"] = merged
            return (
                store,
                no_update,
                no_update,
                {"type": "error", "message": msg or "Save failed"},
                no_update,
            )

        # ── 8. Move temp images to their permanent entity folder ──────────────
        if sid and _has_any_image(merged):
            entity_id = new_id if new_id else merged.get("id")
            if entity_id:
                _move_temp_images(entity_singular, entity_id, sid, merged)

        # ── 9. Auto-open the relevant profile after a money-saving action:
        #       Pay Dues → receipt print; Sell/Buy Pass → Vendor Pass profile
        #       (print/save/email); Sell/Buy Event → Event Ticket profile
        #       (print/save/email). Otherwise navigate back one level.
        hide_kpis = False
        if receipt_ids:
            rid = receipt_ids[0]
            store = nav_state.navigate_to(
                store, "form_receipt_print", "Print Receipt",
                prefill={"receipt_id": rid}, entity_pk=rid,
            )
            hide_kpis = len(store.get("stack", [])) > 1
        elif expense_ids:
            eid = expense_ids[0]
            store = nav_state.navigate_to(
                store, "form_expense_print", "Print Expense",
                prefill={"expense_id": eid}, entity_pk=eid,
            )
            hide_kpis = len(store.get("stack", [])) > 1
        elif pass_ids:
            pid = pass_ids[0]
            store = nav_state.navigate_to(
                store, "profile_vendor_pass", "Vendor Pass",
                prefill={"id": pid}, entity_pk=pid,
            )
            hide_kpis = len(store.get("stack", [])) > 1
        elif ticket_ids:
            tid = ticket_ids[0]
            store = nav_state.navigate_to(
                store, "profile_event_ticket", "Event Ticket",
                prefill={"id": tid}, entity_pk=tid,
            )
            hide_kpis = len(store.get("stack", [])) > 1
        elif store.get("stack") and len(store["stack"]) > 1:
            store = nav_state.navigate_back(store, max(len(store["stack"]) - 1 - back_levels, 0))
            if new_id and store.get("stack"):
                store["stack"][-1]["entity_pk"] = new_id
            store["refresh"] = True
            hide_kpis = len(store.get("stack", [])) > 1

        content, bc, db_err = _render_current(store, auth)
        store["refresh"] = False

        # Prefer the save message; fall back to any DB render error
        toast_msg = msg or db_err
        toast_data = no_update
        if toast_msg:
            toast_data = {"type": "warning" if _push_warn else "success", "message": toast_msg}
            if receipt_ids:
                toast_data["action"] = {"kind": "view_receipts", "receipt_ids": receipt_ids}
            elif expense_ids:
                toast_data["action"] = {"kind": "view_expenses", "expense_ids": expense_ids}
        return (
            store,
            content,
            bc,
            toast_data,
            {"display": "none"} if hide_kpis else {"display": "grid"},
        )

    # ── 3. XLSX DOWNLOAD ───────────────────────────────────────────────────────
    @app.callback(
        Output({"type": "xlsx-download-trigger", "entity": MATCH}, "data"),
        Input({"type": "btn-xlsx-download", "entity": MATCH}, "n_clicks"),
        State("drilldown-store", "data"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def download_xlsx(n_clicks, store, auth):
        if not n_clicks:
            return no_update
        entity = ctx.triggered_id.get("entity", "data")
        filters = nav_state.get_filters(store or {})
        filters["society_id"] = get_current_society_id()
        filters = _apply_portal_filters(filters, auth or {})
        xlsx_bytes = loaders.export_xlsx(entity, filters)
        return dcc.send_bytes(xlsx_bytes, filename=f"{entity}_{dt_date.today()}.xlsx")  # noqa: DTZ011

    # ── 3a. EXPENSE-FORM TDS AUTOFILL (Phase 4.3) ─────────────────────────────
    # When the account (acc_id) or the linked entity (entity_id) drill-in
    # picker changes on the New/Edit Expense form, recompute the suggested
    # TDS % / section / capital flags server-side and push them back into
    # the form's tds_pct/tds_section fields + a PAN-status banner. The
    # fields stay editable — this only pre-fills the correct default so the
    # person entering the expense doesn't need to know current tax law.
    # Block (vs warn) for a missing PAN is enforced again at save time in
    # _save_expense_v3.
    #
    # NOTE (2026-09 fix, 4 bugs):
    #   1. entity key was the PLURAL "expenses" on every Input/Output.
    #      render_form_card renders the Expense form with entity="expense"
    #      (SINGULAR — see registry.py's "expenses"->"expense" map), so
    #      none of these pattern-matching ids ever matched anything and
    #      this callback never fired. Fixed to "expense" throughout, same
    #      fix already applied once to form_autofill_callbacks.py.
    #   2. acc_id/entity_id are drill-in fields (DRILLIN_CONFIG) — their
    #      live value is a {"type":"form-field-hidden",...} component
    #      (renderers.py's drillin branch), not "form-field". Inputs fixed
    #      to "form-field-hidden".
    #   3. entity_id is a POLYMORPHIC drill-in (role: vendor/security/
    #      assets/other) — blindly treating it as vendor_id could look up
    #      an unrelated vendor row (or nothing) when a Security/Asset was
    #      actually picked. Now also reads the sibling hidden "role" field
    #      and only resolves vendor_id when role=="vendor".
    #   4. The tds-autofill Store output targeted a component that was
    #      never rendered anywhere, so the computed pan_warning/pan_captured
    #      payload had nowhere to land. renderers.py now renders that Store
    #      plus a banner Div on the Expense form; expense_tds_pan_banner()
    #      below renders pan_warning into it.
    @app.callback(
        Output({"type": "form-field", "entity": "expense", "field": "tds_pct"}, "value"),
        Output({"type": "form-field", "entity": "expense", "field": "tds_section"}, "value"),
        Output({"type": "tds-autofill", "entity": "expense"}, "data"),
        Input({"type": "form-field-hidden", "entity": "expense", "field": "acc_id"}, "value"),
        Input({"type": "form-field-hidden", "entity": "expense", "field": "entity_id"}, "value"),
        Input({"type": "form-field", "entity": "expense", "field": "amount"}, "value"),
        Input({"type": "form-field", "entity": "expense", "field": "expense_date"}, "value"),
        Input({"type": "form-field", "entity": "expense", "field": "tds_section"}, "value"),
        Input({"type": "form-field", "entity": "expense", "field": "payment_nature"}, "value"),
        State({"type": "form-field-hidden", "entity": "expense", "field": "role"}, "value"),
        State("drilldown-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def expense_tds_autofill(acc_id, entity_id, amount, expense_date, tds_section, payment_nature, entity_role, store):
        sid = get_current_society_id()
        if not sid:
            return no_update, no_update, no_update
        try:
            amt = D(amount) if amount not in (None, "") else D(0)
        except (TypeError, ValueError):
            amt = 0.0
        # entity_id is polymorphic (vendor/security/assets/other) — only
        # treat it as a vendor_id (and therefore only PAN-check it) when
        # the sibling drill-in role is actually "vendor". Fixes bug #3.
        try:
            vendor_id = (
                int(entity_id)
                if entity_role == "vendor" and entity_id not in (None, "")
                else None
            )
        except (TypeError, ValueError):
            vendor_id = None
        try:
            acc = int(acc_id) if acc_id not in (None, "") else None
        except (TypeError, ValueError):
            acc = None

        import dash
        ctx = dash.callback_context
        triggered = ctx.triggered[0]["prop_id"] if ctx.triggered else ""

        # If the account changed, we want to fetch its default section.
        # Otherwise (amount, entity, or section itself changed), we preserve the current section selection.
        if "acc_id" in triggered or not triggered:
            override_section = None
        else:
            override_section = tds_section

        sug = tds_compliance.suggest_expense_tax_fields(
            db, sid, acc, vendor_id, amt, expense_date=expense_date, override_section=override_section,
            payment_nature=payment_nature,
        )

        # If the user just manually picked a section, don't overwrite the dropdown with the exact same value 
        # to avoid cursor jumps / redraws.
        out_section = no_update if "tds_section" in triggered else (sug["tds_section"] or "")

        return (
            sug["tds_pct"] if sug["tds_applies"] else 0,
            out_section,
            {
                "tds_pct": sug["tds_pct"],
                "tds_section": sug["tds_section"],
                "tds_applies": sug["tds_applies"],
                "tds_basis": sug["tds_basis"],
                "tds_config_warning": sug.get("tds_config_warning"),
                "pan_captured": sug["pan_captured"],
                "pan_action": sug["pan_action"],
                "pan_warning": sug["pan_warning"],
                "is_capital": sug["is_capital"],
                "is_depreciable": sug["is_depreciable"],
                "depreciation_percent": sug["depreciation_percent"],
            },
        )

    # ── 3a-bis. EXPENSE-FORM PAN-STATUS BANNER ────────────────────────────────
    # Renders the tds-autofill Store's pan_warning (bug #4 above) into the
    # banner placeholder rendered right under the entity_id drill-in control
    # on the Expense form (see renderers.py render_form_card, entity=="expense"
    # branch). Amber when TDS applies but no PAN is on file (or a hard block,
    # per society policy), hidden otherwise.
    @app.callback(
        Output({"type": "tds-pan-banner", "entity": "expense"}, "children"),
        Input({"type": "tds-autofill", "entity": "expense"}, "data"),
        prevent_initial_call=True,
    )
    @require_session
    def expense_tds_pan_banner(data):
        data = data or {}
        warning = data.get("pan_warning")
        # No rate row exists for the chosen section: say so on the form instead of quietly showing 0%.
        config_warning = data.get("tds_config_warning")
        if not warning and not config_warning:
            return None
        blocked = data.get("pan_action") == "block"

        def _alert(text, color):
            return dbc.Alert(
                [html.I(className="fas fa-exclamation-triangle me-2"), text],
                color=color,
                style={"fontSize": "12px", "borderRadius": "10px",
                       "padding": "8px 14px", "marginTop": "-4px", "marginBottom": "10px"},
            )

        alerts = []
        if config_warning:
            alerts.append(_alert(config_warning, "warning"))
        if warning:
            alerts.append(_alert(warning, "danger" if blocked else "warning"))
        return alerts

    # ── 3b. CASHBOOK / LEDGER FY EXPORT ─────────────────────────────────────────
    # Full-FY workbook in the CB2025-2026.xlsx reference layout — distinct from
    # the generic XLSX buttons above, which just dump whatever page of rows
    # is currently on-screen. Cashbook needs no account_id (society + FY +
    # entity scoping); Ledger needs the account_id the drilldown is currently
    # scoped to (set when navigating in via Account profile -> "View Ledger").
    def _resolve_tds_quarter(store: dict | None) -> int:
        """Quarter (1..4) for the TDS 26Q export. Defaults to the quarter
        containing today; overridable via store['tds_quarter']."""
        raw = (store or {}).get("tds_quarter")
        if raw not in (None, ""):
            try:
                q = int(raw)
                if 1 <= q <= 4:
                    return q
            except (TypeError, ValueError):
                pass
        from datetime import date as _date
        month = _date.today().month  # noqa: DTZ011
        # FY runs Apr-Mar: Q1=Apr-Jun, Q2=Jul-Sep, Q3=Oct-Dec, Q4=Jan-Mar.
        return ((month - 4) % 12) // 3 + 1

    @app.callback(
        Output({"type": "fy-export-trigger", "entity": MATCH}, "data"),
        Input({"type": "btn-fy-export", "entity": MATCH}, "n_clicks"),
        State("drilldown-store", "data"),
        State("auth-store", "data"),
        State("op-token-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def download_fy_export(n_clicks, store, auth, op_token=None):
        if not n_clicks:
            return no_update
        from app.services import op_progress
        with op_progress.begin(op_token, "fy_export", "Preparing your report", steps_total=3,
                               society_id=get_current_society_id()) as _trk:
            _trk.step(1, "Collecting the figures from the ledger")
            return _download_fy_export_impl(store, auth, _trk)

    def _download_fy_export_impl(store, auth, _trk):
        entity = ctx.triggered_id.get("entity")
        store = store or {}
        sid = get_current_society_id()
        if not sid:
            return no_update
        filters = nav_state.get_filters(store)
        filters = _apply_portal_filters(filters, auth or {})
        fy = (store.get("list_fy") or {}).get(entity)
        if not fy:
            fy_options = loaders.get_available_financial_years(sid)
            fy = fy_options[-1] if fy_options else None
        if not fy:
            return no_update

        if entity == "cashbook":
            entity_id = (filters.get("apartment_id") or filters.get("vendor_id")
                         or filters.get("security_id") or filters.get("entity_id"))
            entity_role = (
                "apartment" if filters.get("apartment_id")
                else "vendor" if filters.get("vendor_id")
                else "security" if filters.get("security_id") else None
            )
            data = cashbook_export.generate_cashbook_excel_fy(
                None, sid, fy, entity_id=entity_id, entity_role=entity_role
            )
            filename = f"Cashbook_{fy}-{fy+1}.xlsx"
        elif entity == "ledger":
            account_id = filters.get("account_id")
            if not account_id:
                return no_update
            data = ledger_export.generate_ledger_excel(None, sid, fy, account_id)
            acc = db._execute(
                "SELECT tab_name FROM accounts WHERE id=%s AND society_id=%s",
                (account_id, sid), fetch_one=True,
            ) or {}
            tab = acc.get("tab_name") or "Account"
            filename = f"Ledger_{tab}_{fy}-{fy+1}.xlsx"
        elif entity == "ledger_index":
            # Full ledger book — Index + a sheet per account (Dep/InExp/
            # CapAc included, since they're just ordinary accounts) + a
            # closing Bal sheet — matching the CB2024-2025.xlsx reference
            # layout (2026-08). Was generate_fy_closing_excel (a single
            # flat summary sheet); that's still available standalone.
            data = ledger_export.generate_ledger_index_excel(None, sid, fy)
            filename = f"Ledger_{fy}-{fy+1}.xlsx"
        elif entity == "tds_summary":
            # Quarterly TDS return (Form 26Q) — structured rows the society's
            # CA transcribes into the filing tool. Defaults to the quarter
            # containing today; override via store["tds_quarter"] (1..4).
            data = tds_export.generate_tds_summary_excel(None, sid, fy, quarter=_resolve_tds_quarter(store))
            filename = f"TDS26Q_FY{fy}-Q{_resolve_tds_quarter(store)}.xlsx"
        elif entity == "gst_summary":
            data = gst_export.generate_gst_summary_excel(None, sid, fy)
            filename = f"GSTSummary_FY{fy}-{fy+1}.xlsx"
        elif entity == "rcm_liability":
            data = rcm_export.generate_rcm_excel(None, sid, fy)
            filename = f"RCMLiability_FY{fy}-{fy+1}.xlsx"
        elif entity == "fixed_asset_register":
            data = asset_export.generate_fixed_asset_register_excel(None, sid, fy)
            filename = f"FixedAssetRegister_FY{fy}-{fy+1}.xlsx"
        elif entity == "mutuality_summary":
            # Income Tax — Principle of Mutuality breakup (mutual vs
            # non_mutual income/expense). Same in-Dash dcc.Download pattern
            # as every other export here — replaces the earlier standalone
            # Flask route, which used a mismatched JWT auth mechanism the
            # browser download link could never actually satisfy.
            data = income_tax_export.generate_income_tax_summary_excel(None, sid, fy)
            filename = f"MutualitySummary_FY{fy}-{fy+1}.xlsx"
        elif entity in ("financial_statements", "4_statements", "5_statements", "6_statements"):
            # 6 Statements Financial Report:
            # 1. ALL Holdings (complete asset register, active + disposed)
            # 2. ALL Deposits
            # 3. Depreciation Account (Fixed Assets WDV schedule)
            # 4. Income & Expenditure (Accrual basis)
            # 5. ALL Equity (Corpus/Capital/Sinking/Repair — Funds Account)
            # 6. Balance Sheet (2-column format with parent_account_id hierarchy)
            data = financial_statements_export.export_all_six_statements(None, sid, fy)
            filename = f"6Statements_FY{fy}-{fy+1}.xlsx"
        elif entity == "asset_holdings":
            data = financial_statements_export.export_asset_holdings(None, sid, fy)
            filename = f"AllHoldings_FY{fy}-{fy+1}.xlsx"
        elif entity == "deposit_holdings":
            data = financial_statements_export.export_deposit_holdings(None, sid, fy)
            filename = f"AllDeposits_FY{fy}-{fy+1}.xlsx"
        elif entity == "depreciation_account":
            data = financial_statements_export.export_depreciation_account(None, sid, fy)
            filename = f"DepreciationAccount_FY{fy}-{fy+1}.xlsx"
        elif entity == "funds_account":
            data = financial_statements_export.export_funds_account(None, sid, fy)
            filename = f"AllEquity_FY{fy}-{fy+1}.xlsx"
        elif entity == "capital_account":
            data = financial_statements_export.export_capital_account(None, sid, fy)
            filename = f"CapitalAccount_FY{fy}-{fy+1}.xlsx"
        elif entity == "receipts_payments":
            data = financial_statements_export.export_receipts_payments(None, sid, fy)
            filename = f"ReceiptsPayments_FY{fy}-{fy+1}.xlsx"
        elif entity == "income_expenditure":
            data = financial_statements_export.export_income_expenditure(None, sid, fy)
            filename = f"IncomeExpenditure_FY{fy}-{fy+1}.xlsx"
        elif entity == "balance_sheet":
            data = financial_statements_export.export_balance_sheet(None, sid, fy)
            filename = f"BalanceSheet_FY{fy}-{fy+1}.xlsx"
        elif entity == "member_ledger":
            
            prefill = nav_state.get_prefill(store)
            caller_role = get_current_user_role()
            if caller_role in ("admin", "master"):
                entity_id = prefill.get("entity_id") or prefill.get("apartment_id") or prefill.get("vendor_id") or prefill.get("security_id")
                member_role = "apartment"
                if prefill.get("vendor_id"): member_role = "vendor"
                elif prefill.get("security_id"): member_role = "security"
            else:
                member_role = "apartment" if caller_role == "apartment" else caller_role
                entity_id = get_current_linked_id()
                
            if not entity_id:
                return no_update
                
            rows, _, _ = loaders.get_member_ledger(sid, entity_id, member_role, page=1, page_size=10000, financial_year=fy)
            
            df = pd.DataFrame(rows)
            export_df = pd.DataFrame()
            if not df.empty:
                export_df["Date"] = df["trx_date"]
                export_df["Particulars"] = df["acc_particulars"]
                export_df["Breakdown"] = df["breakdown"]
                export_df["Billed (Dr)"] = df.apply(lambda r: r["amount"] if r["entry_side"] == "Dr" else "", axis=1)
                export_df["Paid (Cr)"] = df.apply(lambda r: r["amount"] if r["entry_side"] == "Cr" else "", axis=1)
                export_df["Balance Owed"] = df["running_balance"]

            _log_export("member_ledger", sid, fy, {"entity": "member_ledger", "fy": fy})
            return dcc.send_data_frame(export_df.to_excel, f"My_Transactions_FY{fy}-{fy+1}.xlsx", index=False)
        else:
            return no_update

        _trk.step(2, "Writing the workbook")
        _log_export(entity, sid, fy, {"entity": entity, "fy": fy, "filters": dict(filters or {})})
        return dcc.send_bytes(lambda buf: buf.write(data), filename=filename)

    # ── 4. XLS DOWNLOAD ───────────────────────────────────────────────────────
    @app.callback(
        Output({"type": "xls-download-trigger", "entity": MATCH}, "data"),
        Input({"type": "btn-xls-download", "entity": MATCH}, "n_clicks"),
        State("drilldown-store", "data"),
        State("auth-store", "data"),
        State("op-token-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def download_xls(n_clicks, store, auth, op_token=None):
        if not n_clicks:
            return no_update
        from app.services import op_progress
        with op_progress.begin(op_token, "xls_export", "Preparing your download", steps_total=3,
                               society_id=get_current_society_id()) as _trk:
            _trk.step(1, "Reading the rows")
            return _download_xls_impl(store, auth, _trk)

    def _download_xls_impl(store, auth, _trk):
        entity = ctx.triggered_id.get("entity", "data")
        if not read_scope.may_read_entity(get_current_user_role(), entity):
            log.warning("export gate: role=%s denied entity=%s", get_current_user_role(), entity)
            return no_update
        sid = get_current_society_id()
        filters = nav_state.get_filters(store or {})
        filters["society_id"] = sid
        filters = _apply_portal_filters(filters, auth or {})
        rows, _ = loaders.load_list(entity, filters, page=1, page_size=10_000)
        if not rows:
            return no_update
        _trk.step(2, "Writing the workbook")
        df = pd.DataFrame(rows)
        try:
            get_current_user_id()
            role = get_current_user_role()
        except Exception:  # noqa: BLE001
            role = None
        df = read_scope.redact_export(df, role)
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            df.to_excel(writer, sheet_name=entity.title(), index=False)
        output.seek(0)
        try:
            _log_export(entity, sid, None, {"entity": entity, "filters": dict(filters or {}),
                                            "_export_rows": df})
        except Exception:  # noqa: BLE001, S110
            pass
        return dcc.send_bytes(
            output.getvalue(), filename=f"{entity}_{dt_date.today()}.xlsx"  # noqa: DTZ011
        )

    # ── RCM: Mark GSTR Filed ────────────────────────────────────
    @app.callback(
        Output({"type": "btn-rcm-gstr-file", "entity": MATCH}, "color"),
        Input({"type": "btn-rcm-gstr-file", "entity": MATCH}, "n_clicks"),
        State("drilldown-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def mark_rcm_gstr_filed(n_clicks, store):
        if not n_clicks:
            return no_update
        sid = get_current_society_id()
        if not sid:
            return no_update
        # This writes the society's tax records. The button only appears on the FY Closing card, but a callback can be
        # posted to directly, so the server decides who may: the admin session (committee seats ride it) and the CA's
        # accountant login. Residents, vendors, guards, staff, supervisors, auditors, advisers and the platform
        # operator never mark a return filed.
        if get_current_user_role() not in ("admin", "accountant"):
            return no_update
        import datetime
        today = today_ist()
        month_start = today.replace(day=1)
        month_end = (month_start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        db._execute(
            "UPDATE rcm_liability SET gstr_filed = TRUE, gstr_filed_date = %s "
            "WHERE society_id = %s AND liability_date >= %s AND liability_date <= %s AND NOT gstr_filed",
            (today, sid, month_start.isoformat(), month_end.isoformat()),
        )
        from app.security.service_guard import audit_event as _audit_event
        _audit_event("rcm.gstr_filed", "rcm_liability", month_start.strftime("%Y-%m"),
                     after={"gstr_filed_date": today.isoformat()}, society_id=sid, source="drilldown")
        return "success"

    # ── Vendor Pass type card selection ──────────────────────────────────
    @app.callback(
        Output({"type": "form-field", "entity": "vendor_pass", "field": "pass_type"}, "value"),
        Output({"type": "pass-type-card", "entity": "vendor_pass", "field": "pass_type", "value": ALL}, "style"),
        Input({"type": "pass-type-card", "entity": "vendor_pass", "field": "pass_type", "value": ALL}, "n_clicks"),
        State({"type": "pass-type-card", "entity": "vendor_pass", "field": "pass_type", "value": ALL}, "id"),
        State({"type": "pass-type-card", "entity": "vendor_pass", "field": "pass_type", "value": ALL}, "style"),
        State({"type": "form-field", "entity": "vendor_pass", "field": "pass_type"}, "value"),
        prevent_initial_call=True,
    )
    @require_session
    def select_pass_type(n_clicks_list, card_ids, card_styles, current_value):
        if not ctx.triggered or not ctx.triggered[0]["value"]:
            return no_update, no_update
        triggered_id = json.loads(ctx.triggered[0]["prop_id"].split(".")[0])
        selected = triggered_id["value"]
        if selected == current_value:
            selected = ""
            
        new_styles = []
        for cid, cstyle in zip(card_ids, card_styles):
            cstyle = cstyle.copy() if cstyle else {}
            if cid["value"] == selected:
                cstyle["border"] = "2px solid #17976e"
                cstyle["background"] = "#f0faf6"
            else:
                cstyle["border"] = "2px solid #e8edf5"
                cstyle["background"] = "white"
            new_styles.append(cstyle)
            
        return selected, new_styles

    # ── Poll vote (inline on profile card) ─────────────────────────────────
    # NOTE (fixed 2026-08): this callback used to be defined AFTER
    # _apply_portal_filters()'s `return f`, at the same indentation as
    # that function's body — meaning the @app.callback(...) decorator was
    # unreachable dead code (lexically still inside _apply_portal_filters,
    # but past its return statement) and NEVER ACTUALLY REGISTERED with
    # Dash. That's the real reason voting produced zero feedback: nothing
    # was listening for poll-vote-btn clicks at all, not even an error.
    # Moved here, inside register_drilldown_callbacks(app), where app is
    # actually in scope and the decorator runs at import time.
    @app.callback(
        Output("drilldown-store", "data", allow_duplicate=True),
        Output("drill-content", "children", allow_duplicate=True),
        Output("drill-breadcrumb", "children", allow_duplicate=True),
        Output("profile-action-trigger", "data", allow_duplicate=True),
        Input({"type": "poll-vote-btn", "poll_id": ALL, "choice": ALL}, "n_clicks"),
        State("drilldown-store", "data"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def handle_poll_vote(n_clicks_list, store, auth):
        if not ctx.triggered or not any(n_clicks_list):
            return no_update, no_update, no_update, no_update

        user_id = get_current_user_id()
        society_id = get_current_society_id()
        if not user_id or not society_id:
            return no_update, no_update, no_update, no_update

        try:
            prop_id = ctx.triggered[0]["prop_id"].split(".")[0]
            parsed = json.loads(prop_id)
            poll_id = int(parsed["poll_id"])
            choice = int(parsed["choice"])
        except Exception:  # noqa: BLE001
            return no_update, no_update, no_update, no_update

        if store is None:
            store = {}

        banner_color, banner_icon, banner_text = "success", "fa-check-circle", "Vote recorded"

        # Action-level authorization (RWA3 WP4/WP5): the poll is resolved in
        # the caller's own society and the vote is cast for the caller's own
        # server-resolved apartment. Starts in shadow mode (policy: owners only).
        from app.security.audit_context import get_current_linked_id as _linked
        from app.security.authorization import Cap as _Cap
        from app.security.service_guard import authorize_resource as _authz_res
        from app.security.service_guard import blocks as _blocks
        _decision, _ = _authz_res(_Cap.POLL_VOTE, "poll", "polls", poll_id,
                                  extra={"voter_unit_id": _linked()})
        if _blocks(_decision):
            content, bc, db_err = _render_current(store, auth)  # noqa: RUF059
            banner = dbc.Alert(
                [html.I(className="fas fa-lock me-2"), "You are not eligible to vote on this poll."],
                color="warning",
                style={"fontSize": "13px", "fontWeight": "600", "padding": "10px 14px",
                       "borderRadius": "8px", "marginBottom": "10px"},
            )
            return store, html.Div([banner, content]), bc, no_update
        try:
            # fn_cast_vote RETURNS TABLE(success, message, total_votes) —
            # must be selected with "SELECT * FROM ..." (not
            # "SELECT fn_cast_vote(...) AS success", which doesn't expand
            # a set-returning function's columns).
            result = db._execute(
                "SELECT * FROM fn_cast_vote(%s::INT, %s::INT, %s::INT, %s::SMALLINT)",
                (poll_id, user_id, society_id, choice), fetch_one=True
            )
            ok = bool((result or {}).get("success"))
            msg = (result or {}).get("message") or ("Vote recorded" if ok else "Your vote could not be recorded")
            if ok:
                # Secret ballot: record THAT a vote was cast, never which choice.
                from app.security.service_guard import audit_event as _audit
                _audit("poll.vote", "poll", poll_id, after={"cast": True},
                       permission_used=_Cap.POLL_VOTE)
                invalidate_kpi_cache()
                store["refresh"] = True
                banner_color, banner_icon, banner_text = "success", "fa-check-circle", msg
            else:
                banner_color, banner_icon, banner_text = "warning", "fa-exclamation-triangle", msg
        except Exception as e:
            import logging
            logging.getLogger(__name__).exception(f"Poll vote failed (poll_id={poll_id}): {e}")  # noqa: TRY401
            banner_color, banner_icon, banner_text = "danger", "fa-exclamation-circle", "Something went wrong recording your vote. Please try again."

        content, bc, _db_err = _render_current(store, auth)
        banner = dbc.Alert(
            [html.I(className=f"fas {banner_icon} me-2"), banner_text],
            color=banner_color,
            style={"fontSize": "13px", "fontWeight": "600", "padding": "10px 14px",
                   "borderRadius": "8px", "marginBottom": "10px"},
        )
        content = html.Div([banner, content])
        toast = {"_toast": {"type": "success" if banner_color == "success" else "error", "message": banner_text}}
        return store, content, bc, toast

    print("✓ Drilldown callbacks registered (portal-aware)")


# ════════════════════════════════════════════════════════════════════════════
# INTERNAL RENDER ENGINE  — now forwards auth to renderers
# ════════════════════════════════════════════════════════════════════════════


def _render_current(store: dict, auth: dict) -> tuple:
    # Renderers decide permissions and ownership from this dict, so it must
    # come from the server session, not the browser's editable auth-store.
    auth = get_server_auth(auth)
    active = store.get("active_card", "")
    filters = dict(nav_state.get_filters(store))
    prefill = nav_state.get_prefill(store)
    sid = get_current_society_id()
    if sid:
        filters["society_id"] = sid

    # Portal-level data scoping
    filters = _apply_portal_filters(filters, auth or {})

    try:
        content = _render_card(active, filters, prefill, store, auth)
        breadcrumb = renderers.render_breadcrumb(store.get("stack", []))
        return content, breadcrumb, None
    except Exception as e:  # noqa: BLE001
        error_str = str(e).lower()
        friendly = error_toast(e, "Unable to load this view.")["message"]
        if any(kw in error_str for kw in DB_ERROR_KEYWORDS):
            return _empty_state("Database connection error"), [], friendly
        return _empty_state(friendly), [], None


def _sort_key(row, col):
    """Produce a type-aware sort key; None always sorts last."""
    rd = row.to_dict(include_calculated=True) if hasattr(row, "to_dict") else dict(row)
    val = renderers._display_value(col, rd)
    if val is None:
        return (1, "")
    if isinstance(val, bool):
        return (0, int(val))
    if isinstance(val, (int, float, Decimal)):
        return (0, float(val))
    if isinstance(val, (date, datetime)):
        return (0, val.isoformat())
    return (0, str(val).lower())


def _build_filter_options(rows, columns) -> dict:
    """Distinct, sorted display values per column key for filter dropdowns."""
    opts: dict = {}
    for c in columns:
        key = c.get("field") or c.get("name") or ""
        if not key:
            continue
        seen, vals = set(), []
        for r in rows:
            rd = r.to_dict(include_calculated=True) if hasattr(r, "to_dict") else dict(r)
            v = renderers._display_value(key, rd)
            if v is None:
                continue
            s = str(v)
            if s not in seen:
                seen.add(s)
                vals.append(s)
        opts[key] = sorted(vals)
    return opts


def _render_card(
    card_id: str, filters: dict, prefill: dict, store: dict, auth: dict
) -> html.Div:

    # ── READ GATE ────────────────────────────────────────────────────────────
    # _PORTAL_PERMS only shows or hides action buttons; this is the check on what a role may open at all.
    if not read_scope.may_open_card(get_current_user_role(), card_id, to_plural):
        log.warning("read gate: role=%s denied card=%s", get_current_user_role(), card_id)
        return html.Div(
            "Access denied — your role cannot open this view",
            style={"color": "#de5c52", "padding": "20px"},
        )

    # ── SOCIETIES LIST ───────────────────────────────────────────────────────
    # Master sees every society (no society_id). Admin is scoped to their OWN
    # society (filters["society_id"], set by initial_state/_apply_portal_filters),
    # so the loader's WHERE id=%s returns the single row they're allowed to see.
    # Every other role (apartment/vendor/security) must be blocked — they have no
    # business viewing the societies list at all.
    if card_id.startswith("list_societies"):  # noqa: SIM102
        if get_current_user_role() not in ("master", "admin"):
            return html.Div(
                "Access denied — only master admin can view societies",
                style={"color": "#de5c52", "padding": "20px"},
            )

    # ── list ─────────────────────────────────────────────────────────────────
    if card_id.startswith("list_"):
        entity = card_id[5:]
        meta = get_entity_meta().get(entity, {})
        page = (store.get("list_pages") or {}).get(entity, 1)
        search = (store.get("list_search") or {}).get(entity, "")
        sort = (store.get("list_sort") or {}).get(entity, {})
        col_filters = (store.get("list_filter") or {}).get(entity, {})
        page_size = loaders.PAGE_SIZE

        # Cashbook and Ledger are the two list entities whose query is
        # itself FY-scoped (fn_cashbook_paired_v3 / fn_account_ledger_fy
        # both take financial_year as a real SQL argument, unlike the
        # column filters above which only filter already-loaded rows).
        # This has to be resolved and merged into `filters` before ANY
        # loaders.load_list call below, including the filter_options
        # prefetch, or the FY select would silently do nothing.
        fy_options, selected_fy = [], None
        if entity in ("cashbook", "ledger", "ledger_index"):
            fy_sid = get_current_society_id()
            fy_options = loaders.get_available_financial_years(fy_sid) if fy_sid else []
            selected_fy = (store.get("list_fy") or {}).get(entity)
            if selected_fy not in fy_options:
                selected_fy = fy_options[-1] if fy_options else None
            if selected_fy:
                filters = dict(filters)
                filters["financial_year"] = selected_fy

        # Month Selector — cashbook only. No default month: an unset
        # selection means "All months" (the plain whole-FY
        # fn_cashbook_paired_v3 view, no B/F/C/F rows), same as it behaved
        # before this feature existed — so, unlike selected_fy above, this
        # is only merged into `filters["month"]` when the person has
        # actually picked one from the store.
        month_options, selected_month = [], None
        if entity == "cashbook":
            month_options = loaders.get_month_options()
            selected_month = (store.get("list_month") or {}).get(entity)
            if selected_month:
                filters = dict(filters)
                filters["month"] = selected_month

        # Ledger Account selector — ledger only. account_id can already be
        # set two ways by this point: the store (this dropdown, once
        # used) or filters itself (registry.py's profile_account
        # "show_ledger" action prefilled it via navigate_to, the original
        # and only path before this dropdown existed). The store takes
        # priority once set; falling back to whatever's already in
        # filters keeps the drill-down entry path working exactly as
        # before for anyone who hasn't touched the dropdown yet.
        account_options, selected_account_id = [], None
        if entity == "ledger":
            led_sid = get_current_society_id()
            account_options = loaders.get_account_options(led_sid) if led_sid else []
            selected_account_id = (store.get("list_account") or {}).get(entity)
            if selected_account_id is None:
                selected_account_id = filters.get("account_id")
            if selected_account_id:
                filters = dict(filters)
                filters["account_id"] = selected_account_id

        # Distinct filter options per column (cached in store so we don't
        # re-fetch the full set on every pagination/sort interaction).
        filter_options = (store.get("list_filter_options") or {}).get(entity)
        if filter_options is None:
            all_rows, _ = loaders.load_list(
                entity, filters, page=1, search="", page_size=100_000
            )
            filter_options = _build_filter_options(
                all_rows, meta.get("list_columns", [])
            )
            store.setdefault("list_filter_options", {})[entity] = filter_options

        # When sorting/filtering is active, fetch the whole set so the
        # operations and pagination run against the filtered result.
        active = bool(sort) or bool([v for v in (col_filters or {}).values() if v])

        if active:
            rows, _ = loaders.load_list(
                entity, filters, page=1, search=search, page_size=100_000
            )

            # Cashbook's 'CiH' B/F and C/F rows are synthetic markers, not
            # real transactions — they must stay pinned at the very
            # top/bottom regardless of sort direction or active filters,
            # not get shuffled in among whatever they're sorted/filtered
            # against. Pull them out before filtering/sorting runs on
            # `rows` below, and re-attach them after slicing.
            #
            # Two shapes to detect here (2026-08): the Month Selector view
            # tags them with row_type='bf'/'closing' (see
            # _shape_cashbook_month_rows in loaders.py); the whole-FY view
            # (no month selected) gets them straight from
            # fn_cashbook_paired_v3 itself now (see that function's header
            # comment in estatehub.sql) with no row_type at all — detected
            # there by cr_account_name/dr_account_name == 'CiH' instead,
            # since that's the one account name that function guarantees
            # never appears on a real transaction row (see
            # fn_resolve_bank_leg — CiH itself never gets its own leg).
            bf_row = closing_row = None
            if entity == "cashbook":
                txn_rows = []
                for r in rows:
                    rd = r.to_dict(include_calculated=True) if hasattr(r, "to_dict") else dict(r)
                    row_type = rd.get("row_type")
                    if row_type == "bf" or rd.get("cr_account_name") == "CiH":
                        bf_row = r
                    elif row_type == "closing" or rd.get("dr_account_name") == "CiH":
                        closing_row = r
                    else:
                        txn_rows.append(r)
                rows = txn_rows

            # ── Column-level filtering (case-insensitive substring on display value) ──
            col_filters = {
                k: v for k, v in (col_filters or {}).items() if v not in (None, "")
            }
            if col_filters and rows:
                filtered = []
                for r in rows:
                    rd = r.to_dict(include_calculated=True) if hasattr(r, "to_dict") else dict(r)
                    match = True
                    for col, val in col_filters.items():
                        cell = renderers._display_value(col, rd)
                        if cell is None:
                            cell = "—"
                        if val and str(cell).lower().find(str(val).lower()) == -1:
                            match = False
                            break
                    if match:
                        filtered.append(r)
                rows = filtered

            # ── Column sorting ──────────────────────────────────────────────
            if sort and rows:
                col = sort.get("column")
                rev = sort.get("direction", "asc") == "desc"
                try:
                    rows = sorted(rows, key=lambda x: _sort_key(x, col), reverse=rev)
                except Exception:  # noqa: BLE001, S110
                    pass

            # The filtered/sorted set size is now the authoritative total.
            total = len(rows)
            start = (page - 1) * page_size
            page_rows = rows[start: start + page_size]

            # Re-pin B/F at the top of the first page and C/F at the bottom
            # of the last page — same placement as the non-sorted path
            # (_shape_cashbook_month_rows / renderers.py), just computed
            # against the post-filter/sort page count instead of
            # fn_cashbook_month_page's own is_first_page/is_last_page.
            if entity == "cashbook":
                total_pages = max(1, -(-total // page_size))
                if bf_row is not None and page == 1:
                    page_rows = [bf_row] + page_rows
                if closing_row is not None and page >= total_pages:
                    page_rows = page_rows + [closing_row]
        else:
            rows, total = loaders.load_list(
                entity, filters, page=page, search=search, page_size=page_size
            )
            page_rows = rows

        if entity == "ledger_index":
            return renderers.render_ledger_index_card(
                rows=rows, fy_options=fy_options, selected_fy=selected_fy,
                society_id=filters.get("society_id"),
            )

        return renderers.render_list_card(
            card_id=card_id,
            title=meta.get("list_title", entity.title()),
            icon=meta.get("list_icon", "fa-list"),
            columns=meta.get("list_columns", []),
            rows=page_rows,
            entity=entity,
            page=page,
            total_rows=total,
            auth_data=auth,
            filters=filters,
            sort=sort,
            col_filters=col_filters,
            filter_options=filter_options,
            fy_options=fy_options,
            selected_fy=selected_fy,
            month_options=month_options,
            selected_month=selected_month,
            account_options=account_options,
            selected_account_id=selected_account_id,
            search=search,
        )

    # ── profile ───────────────────────────────────────────────────────────────
    if card_id.startswith("profile_"):
        singular = card_id[8:]
        entity_key = to_plural(singular)
        meta = get_entity_meta().get(entity_key, {})
        pk = (store.get("stack") or [{}])[-1].get("entity_pk")
        user_id = get_current_user_id() 
        record = loaders.load_profile(singular, pk, filters.get("society_id"), user_id=user_id)
        if not record or not _owner_may_see_profile(singular, pk, record):
            return _empty_state("Record not found")

        if singular == "account":
            sid_val = filters.get("society_id")
            fy_opts = loaders.get_available_financial_years(sid_val) if sid_val else []
            sel_fy = prefill.get("fy") or (fy_opts[-1] if fy_opts else None)
            ledger_rows = []
            if sid_val and pk and sel_fy:
                ledger_rows = loaders.load_list(
                    "ledger", {"society_id": sid_val, "account_id": pk, "financial_year": sel_fy},
                    page=1, search="", page_size=10_000,
                )[0] if False else []
                # load_list returns (rows, total); fetch directly for full-year view
                ledger_rows = db._execute(
                    "SELECT * FROM fn_account_ledger_fy(%s,%s,%s) ORDER BY row_date, particulars",
                    (sid_val, pk, sel_fy),
                    fetch_all=True,
                ) or []

            return renderers.render_account_profile_card(
                card_id=card_id,
                title=meta.get("profile_title", singular.title()),
                icon=meta.get("profile_icon", "fa-user"),
                entity=singular,
                record=record,
                fields=meta.get("profile_fields", []),
                actions=meta.get("profile_actions", []),
                color=meta.get("profile_color", "#1d74d8"),
                auth_data=auth,
                filters=filters,
                ledger_rows=ledger_rows,
                fy_options=fy_opts,
                selected_fy=sel_fy,
                society_id=sid_val,
            )

        return renderers.render_profile_card(
            card_id=card_id,
            title=meta.get("profile_title", singular.title()),
            icon=meta.get("profile_icon", "fa-user"),
            entity=singular,
            record=record,
            fields=meta.get("profile_fields", []),
            actions=meta.get("profile_actions", []),
            color=meta.get("profile_color", "#1d74d8"),
            auth_data=auth,
            filters=filters,
        )

    # ── form ──────────────────────────────────────────────────────────────────
    if card_id.startswith("form_"):

        # ── To Do Tasks: reject a payment / a guard's cash hand-over ─────────
        if card_id == "form_todo_reject":
            return renderers.render_todo_reject_card(prefill)
        if card_id == "form_cash_handover_new":
            return renderers.render_cash_handover_card(prefill)
        if card_id == "form_reverse_entry":
            return renderers.render_reverse_entry_card(prefill)
        if card_id == "form_check_decide":
            return renderers.render_check_decide_card(prefill)

        # ── Verify Receivable — amount-entry form (not schema-driven) ────────
        if card_id == "form_verify_receivable":
            rec_id  = (store.get("stack") or [{}])[-1].get("entity_pk")
            sid_val = filters.get("society_id")
            rec = loaders.load_profile("receivable", rec_id, sid_val) or {} if rec_id and sid_val else {}
            residual = D(rec.get("amount") or 0) - D(rec.get("paid_amount") or 0)
            return renderers.render_verify_receivable_card(
                receivable_id=rec_id,
                description=rec.get("description", "Receivable"),
                residual=money(max(residual, 0)),
                prefill_amount=D(prefill.get("amount") or max(residual, 0)),
                prefill_mode=prefill.get("mode", "cash"),
            )

        # ── FY Closing Report — custom card (not schema-driven) ──────────────
        if card_id == "form_fy_closing_report":
            sid_val = filters.get("society_id")
            fy_options = loaders.get_available_financial_years(sid_val) if sid_val else []
            selected_fy = prefill.get("fy") or (fy_options[-1] if fy_options else None)
            rows, err = (loaders.get_fy_closing_report(sid_val, selected_fy)
                         if sid_val and selected_fy else ([], "Society not resolved"))
            mutuality_summary = (
                loaders.get_income_tax_mutuality_summary(sid_val, selected_fy)
                if sid_val and selected_fy else None
            )
            # Statutory reserve appropriation. The preview is read-only and
            # harmless for any role, so it is always fetched; it carries its
            # own `can_close` / `blockers` so a non-admin still sees exactly
            # what the close would do, just without the button.
            reserve_preview = reserve_err = None
            reserve_history = []
            if sid_val and selected_fy:
                reserve_preview, reserve_err = loaders.get_fy_close_preview(sid_val, selected_fy)
                reserve_history = loaders.get_fy_closure_history(sid_val)
            # The lock panel. The state is read-only and harmless for any role; whether the button is live depends
            # on the capability finance.period.close (the Treasurer), asked of the server-side policy engine.
            lock_state, can_lock, can_close_year = None, False, False
            if sid_val and selected_fy:
                try:
                    from app.security import service_guard as _sg
                    from app.security.authorization import Cap as _LockCap
                    from app.services import fy_lock_service
                    lock_state = fy_lock_service.get_lock_state(sid_val, selected_fy)
                    can_lock = _sg.check(_LockCap.FINANCE_PERIOD_CLOSE, "fy_lock", target_society_id=sid_val,
                                         audit_denials=False).allowed
                    can_close_year = _sg.check(_LockCap.FINANCE_YEAR_CLOSE, "fy_close", target_society_id=sid_val,
                                               audit_denials=False).allowed
                except Exception:
                    import logging as _lg
                    _lg.getLogger(__name__).exception("FY lock panel unavailable")
            return renderers.render_fy_closing_card(
                rows=rows, error=err,
                fy_options=fy_options, selected_fy=selected_fy,
                mutuality_summary=mutuality_summary,
                society_id=sid_val,
                reserve_preview=reserve_preview,
                reserve_history=reserve_history,
                reserve_error=reserve_err,
                can_post_reserve=bool(can_close_year),
                lock_state=lock_state, can_lock=can_lock,
            )

# ── 6 Statements Financial Report — custom card
        # Loads data for the 6 statements: Holdings, Deposits, Dep, Income &
        # Expenditure, Equity (Funds Account), Bal (2-column parent_account
        # hierarchy). The old standalone Capital Account & Equity Schedule
        # is superseded by ALL Equity and no longer part of this card (see
        # render_financial_statements_card's docstring) — its loader is
        # left untouched for other callers.
        # left untouched for other callers.
        if card_id in ("form_financial_statements", "form_4_statements"):
            if get_current_user_role() != "admin":
                return html.Div("Admin only.", className="text-danger p-3")
            sid_val = filters.get("society_id")
            fy_options = loaders.get_available_financial_years(sid_val) if sid_val else []
            selected_fy = prefill.get("fy") or (fy_options[-1] if fy_options else None)

            holdings_rows, _holdings_err = (loaders.get_asset_holdings_fy(sid_val, selected_fy)
                                           if sid_val else ([], "Society not resolved"))
            deposits_rows, _deposits_err = (loaders.get_deposit_holdings_fy(sid_val, selected_fy)
                                           if sid_val else ([], "Society not resolved"))
            dep_rows, dep_err = (loaders.get_depreciation_account_fy(sid_val, selected_fy)
                                   if sid_val and selected_fy else ([], "Society not resolved"))
            ie_rows, ie_err = (loaders.get_income_expenditure_fy(sid_val, selected_fy)
                                if sid_val and selected_fy else ([], "Society not resolved"))
            funds_rows, funds_err = (loaders.get_funds_account_fy(sid_val, selected_fy)
                                     if sid_val and selected_fy else ([], "Society not resolved"))
            bs_rows, bs_err = (loaders.get_balance_sheet_fy(sid_val, selected_fy)
                               if sid_val and selected_fy else ([], "Society not resolved"))

            # Get society name for header
            society_row = db._execute("SELECT name FROM societies WHERE id=%s", (sid_val,), fetch_one=True) if sid_val else None
            society_name = society_row.get("name", "Society") if society_row else "Society"

            return renderers.render_financial_statements_card(
                holdings_rows=holdings_rows, deposits_rows=deposits_rows,
                dep_rows=dep_rows, ie_rows=ie_rows, funds_rows=funds_rows, bs_rows=bs_rows,
                error=dep_err or ie_err or funds_err or bs_err,
                fy_options=fy_options, selected_fy=selected_fy,
                society_name=society_name, society_id=sid_val,
            )

        # ── UP AOA Compliance — custom card (Admin only)
        if card_id == "form_up_compliance":
            if get_current_user_role() != "admin":
                return html.Div("Admin only.", className="text-danger p-3")
            sid_val = filters.get("society_id")
            if not sid_val:
                return html.Div("Society not resolved.", className="text-danger p-3")
            from app.dash_apps.pages.up_compliance_card import render_up_compliance_card
            from app.services import up_aoa_actions
            return render_up_compliance_card(up_aoa_actions.load_card_data(sid_val))

        # ── Fund Management — custom card (Admin only)
        if card_id == "form_fund_management":
            if get_current_user_role() != "admin":
                return html.Div("Admin only.", className="text-danger p-3")
            sid_val = filters.get("society_id")
            
            # Get fund balances
            fund_balances = loaders.get_fund_balances(sid_val) if sid_val else []
            
            # Get utilization log
            utilization_log = loaders.get_fund_utilization_log(sid_val, limit=20) if sid_val else []
            
            # Get society name for header
            society_row = db._execute("SELECT name FROM societies WHERE id=%s", (sid_val,), fetch_one=True) if sid_val else None
            society_name = society_row.get("name", "Society") if society_row else "Society"
            
            # Get expense/bank accounts for dropdown
            expense_accounts = loaders.get_expense_bank_accounts(sid_val) if sid_val else []

            # Appropriation + fund->bank routing surfaces. These are separate
            # loaders (not extra queries bolted onto get_fund_balances)
            # because they serve different sections of the card and each one
            # swallows its own errors — a society with no income accounts
            # should still get a working utilization form, not an error
            # card for the whole page.
            income_accounts = loaders.get_income_accounts_for_appropriation(sid_val) if sid_val else []
            fund_mappings = loaders.get_fund_bank_mappings(sid_val) if sid_val else []
            appropriation_log = loaders.get_fund_appropriation_log(sid_val, limit=20) if sid_val else []
            bank_account_options = _fund_bank_mapping_options(sid_val) if sid_val else []

            return renderers.render_fund_management_card(
                fund_balances=fund_balances,
                utilization_log=utilization_log,
                expense_accounts=expense_accounts,
                society_name=society_name,
                income_accounts=income_accounts,
                fund_mappings=fund_mappings,
                appropriation_log=appropriation_log,
                bank_account_options=bank_account_options,
            )

        # ── My Transactions — member's own Sundry Debtors passbook ───────────
        # entity_id is resolved server-side from the verified session, never
        # trusted from prefill/client state — same pattern as the event-
        # ticket "Buyer is the logged-in apartment" branch above.
        if card_id == "form_my_ledger":
            sid_val = filters.get("society_id")
            caller_role = get_current_user_role()
            
            if caller_role in ("admin", "master"):
                entity_id = prefill.get("entity_id") or prefill.get("apartment_id") or prefill.get("vendor_id") or prefill.get("security_id")
                member_role = "apartment"
                if prefill.get("vendor_id"): member_role = "vendor"
                elif prefill.get("security_id"): member_role = "security"
            else:
                member_role = "apartment" if caller_role == "apartment" else caller_role
                entity_id = get_current_linked_id()
            
            page = int(filters.get("member_ledger_page", 1))
            page_size = 50
            fy_options = loaders.get_available_financial_years(sid_val) if sid_val else []
            selected_fy = filters.get("financial_year", loaders._current_fy())
            
            member_label = ""
            if entity_id and sid_val and member_role == "apartment":
                apt = loaders.load_profile("apartment", entity_id, sid_val) or {}
                member_label = f"Flat {apt.get('flat_number', '')} — {apt.get('owner_name', '')}".strip(" —")
            
            if sid_val and entity_id:
                rows, total_count, err = loaders.get_member_ledger(
                    sid_val, entity_id, member_role, page, page_size, selected_fy
                )
            else:
                rows, total_count, err = [], 0, "Could not resolve your account"
                
            return renderers.render_member_ledger_card(
                rows=rows, total_count=total_count, error=err, member_label=member_label,
                page=page, page_size=page_size, fy_options=fy_options, selected_fy=selected_fy,
                entity_id=entity_id
            )

        # ── Re-issue QR — Settings tab, admin-only. Entity is resolved via
        # either manual role+id lookup or a pasted QR string, both handled
        # by qr_reissue_callbacks.py; this branch only renders the initial
        # empty form plus the recent-actions log. Admin-only is enforced
        # again here (not just at the KPI-click dispatch above), same
        # belt-and-suspenders pattern as confirm_revoke_and_reissue used to
        # follow for the in-modal version this replaces.
        if card_id == "form_qr_reissue":
            if get_current_user_role() != "admin":
                return html.Div("Admin only.", className="text-danger p-3")
            sid_val = filters.get("society_id")
            log_rows = loaders.get_qr_reissue_log(sid_val) if sid_val else []
            return renderers.render_qr_reissue_card(log_rows=log_rows)

        # ── Pay Dues — special FIFO form (not schema-driven) ─────────────────
        if card_id == "form_pay_dues_new":
            apt_id  = prefill.get("entity_id") or prefill.get("apartment_id")
            sid_val = filters.get("society_id")
            apt = loaders.load_profile("apartment", apt_id, sid_val) or {} if apt_id and sid_val else {}
            pending = D(apt.get("pending_dues") or 0)
            overdue = D(apt.get("overdue_dues") or 0)
            # Fetch bill groups
            bill_groups = []
            if apt_id and sid_val:
                try:
                    bill_groups = db._execute("""
                        SELECT bill_group_id, 
                               SUM(amount - paid_amount)::FLOAT as amount,
                               MIN(period_month)::TEXT as period_month,
                               STRING_AGG(description, ', ') as desc
                          FROM receivables
                         WHERE society_id = %s AND entity_id = %s AND role = 'apartment'
                           AND status IN ('pending', 'partial')
                         GROUP BY bill_group_id
                         ORDER BY MIN(period_month) ASC
                    """, (sid_val, apt_id), fetch_all=True) or []
                except Exception as e:  # noqa: BLE001
                    print(f"Error fetching bill groups: {e}")
                    
            return renderers.render_pay_dues_card(
                entity_id=apt_id,
                flat_number=apt.get("flat_number", ""),
                owner_name=apt.get("owner_name", ""),
                pending_dues=pending,
                overdue_dues=overdue,
                prefill_amount=D(prefill.get("amount") or pending),
                prefill_mode=prefill.get("mode", "cash"),
                prefill_particulars=prefill.get("particulars", f"Maintenance Payment — {apt.get('flat_number','')}"),
                society_id=sid_val,
                bill_groups=bill_groups,
            )

        # ── Vendor Pass form — dedicated renderer (bypasses to_singular mangling) ──
        if card_id == "form_vendor_pass_new":
            vendor_user_id = prefill.get("vendor_user_id") or prefill.get("user_id")
            sid_val        = filters.get("society_id")
            caller_role    = get_current_user_role()

            # load_profile("vendor", ...) now expects vendors.id (see
            # estatehub.sql), so resolve it from the login's
            # users.id up front — reused below for the rates lookup too.
            ven_id = None
            if vendor_user_id and sid_val:
                u = db._execute(
                    "SELECT linked_id FROM users WHERE id=%s AND society_id=%s",
                    (vendor_user_id, sid_val), fetch_one=True,
                )
                ven_id = (u or {}).get("linked_id")

            record = loaders.load_profile("vendor", ven_id, sid_val) or {} if ven_id else {}
            # Load pass rates from ven_charges_fines_basis
            rates = {"1day": 0.0, "7day": 0.0, "1mth": 0.0, "free_1mth": 0.0}
            if sid_val:
                try:
                    row = db._execute(
                        "SELECT vendor_1day, vendor_7day, vendor_1mth "
                        "FROM ven_charges_fines_basis "
                        "WHERE society_id=%s AND ven_status=TRUE "
                        "AND (ven_id=%s OR ven_id IS NULL) "
                        "ORDER BY ven_id NULLS LAST, start_date DESC LIMIT 1",
                        (sid_val, ven_id), fetch_one=True,
                    ) or {}
                    rates = {
                        "1day": D(row.get("vendor_1day") or 0),
                        "7day": D(row.get("vendor_7day") or 0),
                        "1mth": D(row.get("vendor_1mth") or 0),
                        "free_1mth": 0.0,
                    }
                except Exception as _e:  # noqa: BLE001
                    print(f"⚠️  vendor pass rates: {_e}")
            return renderers.render_vendor_pass_card(
                user_id=vendor_user_id,
                vendor_name=record.get("name", "Vendor"),
                service_type=record.get("service_type", ""),
                pass_expiry=record.get("pass_expiry"),
                active_passes=int(record.get("active_passes") or 0),
                rates=rates,
                society_id=sid_val,
                caller_role=caller_role,
            )

        # ── Event Ticket form — dedicated renderer (bypasses to_singular mangling) ──
        if card_id == "form_event_ticket_new":
            event_id    = prefill.get("event_id")
            sid_val     = filters.get("society_id")
            caller_role = get_current_user_role()
            event = loaders.load_profile("event", event_id, sid_val) or {} \
                    if event_id and sid_val else {}

            apt_user_id = None
            flat_number = ""
            owner_name  = ""
            buyer_label = ""
            if caller_role == "apartment":
                # Buyer is the logged-in apartment — pull their own identity
                # from the server session (get_current_user_id()), not
                # auth-store. This value is only a display prefill; the real
                # enforcement is the merged["apt_user_id"] override at save
                # time above (search "Owner-initiated event ticket
                # purchases"), which is what actually stops a tampered
                # hidden-field resubmission — this fix is what makes the
                # form show the right thing in the first place.
                apt_user_id = get_current_user_id()
                apt_id = get_current_linked_id()
                apt = loaders.load_profile("apartment", apt_id, sid_val) or {} \
                      if apt_id and sid_val else {}
                flat_number = apt.get("flat_number", "")
                owner_name  = apt.get("owner_name", "")
            elif caller_role in ("vendor", "security"):
                # 2026-08: Event Tickets opened to vendor/security too —
                # same self-buy shape as apartment above (own identity only,
                # same merged[...] override at save time), just resolving a
                # different profile table. Actual eligibility for THIS event
                # (open_to) is enforced
                # server-side in fn_sell_event_ticket, not here — this is
                # display only.
                apt_user_id = get_current_user_id()
                linked_id = get_current_linked_id()
                if caller_role == "vendor":
                    rec = loaders.load_profile("vendor", linked_id, sid_val) or {} \
                          if linked_id and sid_val else {}
                    buyer_label = rec.get("business_name") or rec.get("name") or "Vendor"
                else:
                    rec = loaders.load_profile("security", linked_id, sid_val) or {} \
                          if linked_id and sid_val else {}
                    buyer_label = rec.get("name") or "Security"
            elif caller_role in ("staff", "supervisor", "accountant", "auditor", "ca", "adviser"):
                # Staff roles can self-buy if the event open_to permits it.
                apt_user_id = get_current_user_id()
                buyer_label = caller_role.title()
            # else: admin — buyer is now picked via the entity_id/role
            # drill-in (Tweak 1, 2026-08) instead of a flat apartment-only
            # dropdown; drillin_navigate() in drillin_callbacks.py scopes
            # the role cards it offers to this specific event's open_to at
            # the moment the picker is opened (looked up fresh each time,
            # not baked into this render), so no apartment_options query
            # is needed here any more.

            return renderers.render_event_ticket_card(
                event_id=event_id,
                event_title=event.get("title", "Event"),
                event_date=event.get("event_date"),
                ticket_name=event.get("ticket_name", "Adult"),
                ticket_name2=event.get("ticket_name2", "Child"),
                ticket_price=D(event.get("ticket_price") or 0),
                ticket_price2=D(event.get("ticket_price2") or 0),
                society_id=sid_val,
                apt_user_id=apt_user_id,
                flat_number=flat_number,
                owner_name=owner_name,
                buyer_label=buyer_label,
                open_to=event.get("open_to") or "all",
                caller_role=caller_role,
            )

        # ── Receipt Print — formatted receipt + Print/Save/Email (bypasses schema-driven form) ──
        if card_id == "form_receipt_print":
            receipt_id = prefill.get("receipt_id") or prefill.get("id")
            sid_val    = filters.get("society_id")
            receipt = {}
            if receipt_id and sid_val and not _caller_may_see_receipt(receipt_id, sid_val):
                return html.Div("You can only open your own receipts.", style={"color": "#de5c52", "padding": "20px"})
            if receipt_id and sid_val:
                # Reuse fn_receipts_list's existing name-resolution (entity_name,
                # account_name, etc.) instead of duplicating that join here —
                # same "single call site" approach used for gate-pass evaluation.
                receipt = db._execute(
                    "SELECT * FROM fn_receipts_list(%s,NULL,NULL,NULL) f WHERE f.id = %s",
                    (sid_val, receipt_id), fetch_one=True,
                ) or {}
            society = loaders.load_profile("society", sid_val, None) or {} if sid_val else {}
            return renderers.render_receipt_card(receipt=receipt, society=society)

        # ── Maintenance invoice / demand letter — own flat only for owners ──
        if card_id in ("form_invoice_print", "form_demand_print"):
            from app.services import bill_documents as bd
            rid, sid_val = prefill.get("receivable_id") or prefill.get("id"), filters.get("society_id")
            if not (rid and sid_val):
                return html.Div("Bill not found.", style={"color": "#de5c52", "padding": "20px"})
            apt_id = bd.bill_apartment_id(db, sid_val, rid)
            role = get_current_user_role()
            if not apt_id or role in ("vendor", "security") or (
                    role == "apartment" and (card_id == "form_demand_print" or apt_id != get_current_linked_id())):
                return html.Div("You can only open your own bills.", style={"color": "#de5c52", "padding": "20px"})
            return renderers.render_bill_document_card(card_id, db, sid_val, rid, apt_id)

        # ── Expense Print — formatted expense + Print/Save/Email (bypasses schema-driven form) ──
        if card_id == "form_expense_print":
            expense_id = prefill.get("expense_id") or prefill.get("id")
            sid_val    = filters.get("society_id")
            expense = {}
            if expense_id and sid_val:
                expense = db._execute(
                    "SELECT * FROM fn_expenses_list(%s,NULL,NULL,NULL) f WHERE f.id = %s",
                    (sid_val, expense_id), fetch_one=True,
                ) or {}
            society = loaders.load_profile("society", sid_val, None) or {} if sid_val else {}
            return renderers.render_expense_card(expense=expense, society=society)

        # ── Asset Dispose — sell/dispose form (bypasses schema-driven form) ──
        if card_id == "form_asset_dispose_new":
            asset_id = prefill.get("asset_id") or prefill.get("id")
            sid_val  = filters.get("society_id")
            asset    = {}
            if asset_id and sid_val:
                asset = loaders.load_profile("asset", asset_id, sid_val) or {}
            return renderers.render_asset_dispose_card(asset=asset, society_id=sid_val)

        # ── Deposits and disposal reversal — dedicated forms (admin only; the save re-checks) ──
        if card_id in ("form_deposit_new", "form_deposit_dispose_new", "form_disposal_reverse_new"):
            sid_val = filters.get("society_id")
            if get_current_user_role() != "admin" or not sid_val:
                return html.Div("Only the society admin can do this.", style={"color": "#de5c52", "padding": "20px"})
            if card_id == "form_deposit_new":
                accs = db._execute(
                    "SELECT id, name FROM accounts WHERE society_id=%s AND is_active "
                    "AND fn_account_in_branch(society_id, id, ARRAY['Inv','Dp']) ORDER BY id",
                    (sid_val,), fetch_all=True) or []
                return asset_deposit_forms.render_deposit_new_card(
                    [{"label": a["name"], "value": a["id"]} for a in accs])
            if card_id == "form_deposit_dispose_new":
                dep_id = prefill.get("deposit_id") or prefill.get("id")
                dep = db._execute(
                    "SELECT id, deposit_name, isin, purchase_value FROM deposits "
                    "WHERE id=%s AND society_id=%s AND NOT disposed", (dep_id, sid_val), fetch_one=True) if dep_id else None
                inc = db._execute(
                    "SELECT id, name FROM accounts WHERE society_id=%s AND is_active AND drcr_account='Cr' "
                    "AND fn_account_in_branch(society_id, id, ARRAY['IncInt','SellAs']) ORDER BY id",
                    (sid_val,), fetch_all=True) or []
                return asset_deposit_forms.render_deposit_dispose_card(
                    dep or {}, [{"label": a["name"], "value": a["id"]} for a in inc])
            kind = prefill.get("kind")
            row_id = prefill.get("row_id")
            row = None
            if kind in ("asset", "deposit") and row_id:
                row = db._execute(
                    f"SELECT id, {kind}_name FROM {kind}s WHERE id=%s AND society_id=%s AND disposed",
                    (row_id, sid_val), fetch_one=True)
            return asset_deposit_forms.render_disposal_reverse_card(kind, row or {})

        # ── NOC Print — rich-text editor with eligibility banner ──────────────
        if card_id == "form_noc_print":
            apt_id  = prefill.get("apartment_id") or prefill.get("entity_id")
            sid_val = filters.get("society_id")
            apt     = loaders.load_profile("apartment", apt_id, sid_val) or {} if apt_id and sid_val else {}
            society = loaders.load_profile("society", sid_val, None) or {} if sid_val else {}
            eligible = prefill.get("eligible", True)
            # Persist the NOC the moment an eligible apartment's NOC is
            # opened, so it has a real id/certificate_no for the
            # verification QR to point at (mirrors receipts/expenses,
            # which already exist as DB rows before they're ever printed).
            # Reuses any still-valid NOC already issued for this apartment
            # instead of minting a new certificate every time the admin
            # reopens the same apartment's NOC card.
            noc_record = None
            if eligible and apt_id and sid_val:
                try:
                    noc_record = _get_or_create_active_noc(db, sid_val, apt_id)
                except Exception as e:  # noqa: BLE001
                    print(f"⚠️  NOC issuance failed: {e}")
            return renderers.render_noc_card(
                apt=apt,
                society=society,
                eligible=eligible,
                reason=prefill.get("reason", ""),
                outstanding=D(prefill.get("outstanding") or 0),
                noc_record=noc_record,
            )

        # ── Create / Edit Poll — dedicated form (bypasses schema-driven form,
        # see poll_page.py's module docstring for why) ─────────────────────────
        if card_id in ("form_poll_new", "form_poll_edit"):
            sid_val = filters.get("society_id")
            role = get_current_user_role()
            from app.dash_apps.pages.poll_page import poll_form
            edit_prefill = prefill if card_id == "form_poll_edit" else None
            return poll_form(sid_val, get_current_user_id(), role, prefill=edit_prefill)

        # ── Create Master Society — dedicated form ─────────────
        if card_id == "form_master_society_new":
            return renderers.render_form_master_society_new()

        # ── Create Channel — dedicated form (bypasses schema-driven form,
        # needs apartment_id validation for Taxi/Visitor channels) ─────────────
        if card_id == "form_channel_new":
            sid_val = filters.get("society_id")
            role = get_current_user_role()
            if role not in ("admin", "master", "apartment"):
                return html.Div("Only admin or apartment owners can create channels.", style={"color": "#de5c52", "padding": "20px"})
            apt_rows = []
            caller_apartment_id = None
            if role == "apartment":
                caller_apartment_id = get_current_linked_id()
                if caller_apartment_id and sid_val:
                    apt_row = db._execute(
                        "SELECT id, flat_number FROM apartments WHERE id=%s AND society_id=%s",
                        (caller_apartment_id, sid_val), fetch_one=True,
                    )
                    if apt_row:
                        apt_rows = [apt_row]
            elif sid_val:
                try:
                    apt_rows = db._execute(
                        "SELECT id, flat_number FROM apartments WHERE society_id=%s ORDER BY flat_number",
                        (sid_val,), fetch_all=True,
                    ) or []
                except Exception:  # noqa: BLE001, S110
                    pass
            return renderers.render_form_channel_new(
                society_id=sid_val,
                apartment_options=[{"label": f"Flat {r['flat_number']}", "value": r["id"]} for r in apt_rows],
                caller_apartment_id=caller_apartment_id,
            )

        rest = card_id[5:]
        parts = rest.rsplit("_", 1)
        entity_raw = to_singular(parts[0])
        action = parts[1] if len(parts) > 1 else "new"
        entity_key = to_plural(entity_raw)
        meta = get_entity_meta().get(entity_key, {})
        fields = (meta.get("form_fields") or {}).get(
            action, (meta.get("form_fields") or {}).get("new", [])
        )
        titles = {
            "new": f"New {entity_raw.replace('_', ' ').title()}",
            "edit": f"Edit {entity_raw.replace('_', ' ').title()}",
        }

        # NOTE: a "Master Society Creation" intercept used to live here,
        # duplicating create_society's validation + call. It was dead code —
        # card_id == "form_master_society_new" already returns earlier in
        # this function (see "Create Master Society — dedicated form" above,
        # which calls renderers.render_form_master_society_new()), so this
        # branch could never execute. The one live create-society path is
        # the "Master Society Creation Intercept" in handle_form_submit
        # above, which runs on actual form submission. Removed 2026-09.

        # ── INTERCEPT: Verify Receivable / Accept Payment ────────────────────────
        if entity_raw in ("verify_receivable_amt", "reject_receivable_amt"):
            return None # Logic handled elsewhere

        return renderers.render_form_card(
            card_id=card_id,
            title=titles.get(action, card_id),
            icon=meta.get("profile_icon", "fa-plus"),
            entity=entity_raw,
            fields=fields,
            submit_label="Save" if action == "edit" else "Create",
            prefill=prefill,
            color=meta.get("profile_color", "#1d74d8"),
            society_id=filters.get("society_id"),
            role=get_current_user_role(),
            auth_data=auth,
        )

    return _empty_state(f"No content for: {card_id}")


def _empty_state(msg: str, action: dict | None = None) -> html.Div:
    """
    Create an empty state component with optional CTA action.

    Args:
        msg: Message to display
        action: Optional dict with keys 'label' and 'href' or 'id' (for callback)
    """
    children = [
        html.I(
            className="fas fa-compass fa-3x mb-3",
            style={"color": "rgba(29,116,216,0.2)"},
        ),
        html.P(msg, className="text-muted", style={"fontSize": "13px"}),
    ]

    if action:
        if action.get("href"):
            children.append(
                html.A(
                    action["label"],
                    href=action["href"],
                    className="btn btn-primary btn-sm mt-2",
                    style={"textDecoration": "none"},
                )
            )
        elif action.get("id"):
            children.append(
                dbc.Button(
                    action["label"],
                    id=action["id"],
                    color="primary",
                    size="sm",
                    className="mt-2",
                )
            )

    return html.Div(
        children,
        className="text-center",
        style={"padding": "60px 20px"},
    )


def _label_for(entity_plural: str, record: dict) -> str:
    _LABEL_FIELDS = {
        "apartments": ("flat_number", "owner_name"),
        "vendors": ("name", "email"),
        "security": ("name", "email"),
        "events": ("title",),
        "concerns": ("apartment_id", "concern_type"),
        "societies": ("name",),
        "receipts": ("acc_particulars",),
        "expenses": ("acc_particulars",),
        "gate_logs": ("entity_id",),  #to do
        "accounts": ("name",),
    }
    for f in _LABEL_FIELDS.get(entity_plural, ("id",)):
        v = record.get(f)
        if v:
            return str(v)[:24]
    return f"#{record.get('id', '?')}"


# ════════════════════════════════════════════════════════════════════════════
# DB SAVE HELPERS  (unchanged from previous version)
# ════════════════════════════════════════════════════════════════════════════


def _move_temp_images(entity, new_id, society_id, form_data):

    temp_dir = (ASSETS_ROOT / "default") / entity
    if not temp_dir.exists():
        return
    if entity == "society":
        final_dir = ASSETS_ROOT / str(society_id)
    elif entity in ("apartment", "vendor", "security", "concern", "event"):
        final_dir = ASSETS_ROOT / str(society_id) / entity / str(new_id)
    else:
        final_dir = ASSETS_ROOT / str(society_id) / f"{entity}_{new_id}"
    final_dir.mkdir(parents=True, exist_ok=True)
    for filename in form_data.values():
        if isinstance(filename, str) and "/" not in filename and "." in filename:
            src = temp_dir / filename
            if src.exists():
                dst = final_dir / filename
                if dst.exists():
                    dst.unlink()
                src.rename(dst)


def _build_receipt_prefill(
    prefill: dict,
    record: dict,
    entity: str,
    society_id,
) -> dict:
    """
    Enrich a receipt pre-fill dict with smart defaults:
      - trx_date      → today
      - acc_id        → the 'Society Charges' Cr account (fallback: first Cr)
      - acc_particulars → context-dependent label
    Called only when action == "pay_dues".
    """
    from datetime import date as _date

    p = dict(prefill)

    # ── Date default ─────────────────────────────────────────────────────────
    p.setdefault("trx_date", _date.today().isoformat())  # noqa: DTZ011

    # ── Find the right income account ────────────────────────────────────────
    acc = None
    if society_id:
        acc = _get_account_by_name(society_id, "Society Charge")

    if acc:
        p["acc_id"] = acc["id"]

    # ── Particulars and entity link ───────────────────────────────────────────
    if entity == "apartment":
        flat = record.get("flat_number", "")
        owner = record.get("owner_name", "")
        p.setdefault(
            "acc_particulars",
            f"Maintenance - Flat {flat}" + (f" ({owner})" if owner else ""),
        )
        p.setdefault("entity_id", record.get("id"))
        p.setdefault("mode", "cash")

    elif entity == "vendor":
        name = record.get("name", "")
        stype = record.get("service_type", "")
        p.setdefault(
            "acc_particulars", f"Pass Fees - {name}" + (f" [{stype}]" if stype else "")
        )
        p.setdefault("entity_id", record.get("id"))
        p.setdefault("mode", "cash")

    elif entity == "security":
        name = record.get("name", "")
        p.setdefault("acc_particulars", f"Others - {name}")
        p.setdefault("entity_id", record.get("id"))
        p.setdefault("mode", "cash")

    else:
        p.setdefault("acc_particulars", "Receipt")

    return p


# ════════════════════════════════════════════════════════════════════════════
# 1.  _save_entity  — complete replacement (drop this into drilldown_callbacks.py)
# ════════════════════════════════════════════════════════════════════════════

_PUSH_WARN_MARKER = "[[warn]]"


def _report_push_problem(message):
    """Tell the acting user a notification step failed (never raises)."""
    try:
        PushService.report_push_problem(message)
    except Exception:  # noqa: BLE001, S110
        pass


def _save_entity(entity, card_id, data):
    """Run the save handler and, if it saved but a notification step failed,
    flag the success message so the post-save toast is shown as a warning
    (e.g. "Event 'X' created ⚠️ …[[warn]]"). The marker is stripped by the
    save callback, like the [[receipt:<id>]] markers."""
    with PushService.collect_push_problems() as push_problems:
        ok, msg, new_id = _save_entity_impl(entity, card_id, data)
    if ok and push_problems:
        details = " ".join(push_problems[:2])
        msg = f"{msg or 'Saved.'} ⚠️ {details}{_PUSH_WARN_MARKER}"
    return ok, msg, new_id


def _save_entity_impl(entity, card_id, data):
    """Route to the correct save handler based on entity type."""
    sid     = data.get("society_id")
    is_edit = "edit" in card_id
    pk      = data.get("id")
    try:
        if entity == "apartment":       return _save_user_entity(db, data, sid, "apartment", is_edit, pk)
        if entity == "apartment_user":  return _save_apartment_user(db, data, sid, is_edit, pk)
        if entity == "vendor":          return _save_user_entity(db, data, sid, "vendor",   is_edit, pk)
        if entity == "security":        return _save_user_entity(db, data, sid, "security", is_edit, pk)
        if entity == "event":           return _save_event(db, data, sid, is_edit, pk)
        if entity == "concern":         return _save_concern(db, data, sid, is_edit, pk)
        if entity == "channel":         return _save_channel(db, data, sid, is_edit, pk)
        if entity == "receipt":
            if is_edit:
                return False, "A receipt cannot be edited. Cancel it and record a corrected receipt.", None
            return _save_receipt_v3(db, data, sid)
        if entity == "expense":
            # EXP-H3: like receipts, a recorded expense is not edited in place (it used to INSERT a second expense
            # and leave the original, so "Edit" duplicated the payment). A wrong expense is cancelled and re-entered.
            if is_edit:
                return False, "An expense cannot be edited. Cancel it and record a corrected expense.", None
            return _save_expense_v3(db, data, sid)
        if entity == "asset":           return _save_asset(db, data, sid, is_edit, pk)
        if entity == "gate_log":        return _save_gate_log(db, data, sid)
        if entity in ("society", "master_society"): return _save_society(db, data, sid, is_edit, pk)
        if entity == "account":         return _save_account(db, data, sid, is_edit, pk)
        if entity == "compliance_setting": return _save_compliance_settings(db, data, sid, is_edit, pk)
        if entity == "apt_charge":      return _save_apt_charge(db, data, sid, is_edit, pk)
        if entity == "ven_charge":      return _save_ven_charge(db, data, sid, is_edit, pk)
        if entity == "security_roster": return _save_security_roster(db, data, sid, is_edit, pk)
        if entity in ("payable", "payables"): return _save_payable_shift_fraction(db, data, pk)
        if entity in ("accountant", "supervisor", "staff"):
            return _save_team_login(entity, data, is_edit, pk)
        if entity == "committee_bearer": return _save_committee_bearer(db, data, sid, is_edit, pk)
        if entity == "tds_rate":        return _save_tds_rate(db, data, sid, is_edit, pk)
        if entity == "sec_charge":
            return False, "Security charge rules have been removed. Use manual expenses for security payables.", None
        # ── PATCH: previously missing branches ──────────────────────────
        if entity in ("pay_due", "pay_dues"):
            return _save_pay_dues(db, data, sid)
        if entity == "pay_due_bg":
            return _save_pay_due_bg(db, data, sid)
        if entity == "pay_due_selective":
            return _save_pay_due_selective(db, data, sid)
        if entity == "verify_receivable_amt":
            return _save_verify_receivable_amt(db, data, sid)
        if entity == "reject_receivable_amt":
            return _save_reject_receivable_amt(db, data, sid)
        if entity == "todo_reject":
            return _save_todo_reject(db, data, sid)
        if entity == "cash_handover":
            return _save_cash_handover(db, data, sid)
        if entity == "reverse_entry":
            return _save_reverse_entry(db, data, sid)
        if entity == "check_decide":
            return _save_check_decide(db, data, sid)
        if entity in ("asset_dispose", "asset_dispose_new"):
            return _save_asset_dispose(db, data, sid)
        if entity in ("deposit", "deposit_new"):
            return _save_deposit(db, data, sid)
        if entity in ("deposit_dispose", "deposit_dispose_new"):
            return _save_deposit_dispose(db, data, sid)
        if entity in ("disposal_reverse", "disposal_reverse_new"):
            return _save_disposal_reverse(db, data, sid)
        if entity in ("vendor_pass", "vendor_pass_new"):
            return _save_vendor_pass(db, data, sid)
        if entity in ("event_ticket", "event_ticket_new"):
            return _save_event_ticket(db, data, sid)
        if entity in ("patrol_location", "patrol_location_new"):
            return _save_patrol_location(db, data, sid, is_edit, pk)
        # ────────────────────────────────────────────────────────────────
        return False, f"No save handler for '{entity}'", None
    except Exception as e:  # noqa: BLE001
        # normalize_toast() turns any "... does not exist" / "... violates ..."
        # message into a generic "Something went wrong", so without this line a
        # broken query (e.g. a renamed column) is invisible to the operator.
        log.exception("save handler failed: entity=%s card_id=%s", entity, card_id)
        return False, _clean_pg_error(e), None

def _save_patrol_location(db, data, sid, is_edit, pk):
    loc_name = data.get("location_name")
    description = data.get("description")
    active = data.get("active", True)
    scan_interval = data.get("scan_interval")
    lat = None if data.get("latitude") == "" else data.get("latitude")
    lon = None if data.get("longitude") == "" else data.get("longitude")
    nfc = data.get("nfc_enabled", False)

    if not loc_name:
        return False, "Location name is required", None

    if not is_edit:
        db._execute(
            """INSERT INTO patrol_locations (society_id, location_name, description, active, scan_interval, latitude, longitude, nfc_enabled)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (sid, loc_name, description, active, scan_interval, lat, lon, nfc)
        )
        msg = f"Patrol location '{loc_name}' created."
        return True, msg, None
    else:
        db._execute(
            """UPDATE patrol_locations
               SET location_name=%s, description=%s, active=%s, scan_interval=%s, latitude=%s, longitude=%s, nfc_enabled=%s
               WHERE id=%s AND society_id=%s""",
            (loc_name, description, active, scan_interval, lat, lon, nfc, pk, sid)
        )
        msg = f"Patrol location '{loc_name}' updated."
        return True, msg, pk

# ════════════════════════════════════════════════════════════════════════════
# 2.  NEW: Receipt save using fn_save_receipt
# ════════════════════════════════════════════════════════════════════════════

def _receipt_post_gate(receipt_id):
    """Policy check for posting a receipt (finance.post, maker/checker aware).

    Runs in shadow mode today (see SHADOW_BY_DEFAULT): a denial is audited but does not block, so
    the staging replay can show who the capability policy would stop. The binding maker/checker and
    tenant rules are enforced in the database by fn_verify_receipt. Never raises."""
    try:
        from app.security.authorization import Cap as _Cap
        from app.security.service_guard import check as _check
        row = db._execute(
            "SELECT created_by FROM receipts WHERE id = %s AND society_id = %s",
            (receipt_id, get_current_society_id()), fetch_one=True,
        ) or {}
        _check(_Cap.FINANCE_POST, "receipt", receipt_id, target_society_id=get_current_society_id(),
               attributes={"maker_user_id": row.get("created_by")})
    except Exception:  # noqa: BLE001
        log.exception("receipt post policy check failed for %s", receipt_id)


def _notify_receipt_verified(receipt_id):
    """Tell the payer their payment has now been received, once the receipt is verified."""
    try:
        r = db._execute(
            "SELECT society_id, entity_id, role, amount, particulars, status FROM receipts "
            "WHERE id = %s AND society_id = %s",
            (receipt_id, get_current_society_id()), fetch_one=True,
        )
        if not r or r.get("status") != "confirmed" or not r.get("entity_id"):
            return
        if r.get("role") not in ("apartment", "vendor"):
            return
        u = db._execute(
            "SELECT id FROM users WHERE linked_id = %s AND society_id = %s AND role = %s",
            (r["entity_id"], r["society_id"], r["role"]), fetch_one=True,
        )
        if u and u.get("id"):
            PushService.notify_payment_received(u["id"], r["amount"], r["particulars"])
    except Exception as e:  # noqa: BLE001
        log.warning("payment-received notification failed for receipt %s: %s", receipt_id, e)


def _notify_payment_awaiting(sid, apt_id, amt, mode, ref, actor_id, officer=False, bill_group_id=None):
    """An owner reported a payment (or an admin raised one for their own flat): tell whoever can verify it."""
    try:
        if not apt_id and bill_group_id:
            row = db._execute("SELECT entity_id FROM receivables WHERE bill_group_id = %s AND society_id = %s LIMIT 1",
                              (bill_group_id, sid), fetch_one=True) or {}
            apt_id = row.get("entity_id")
        flat = None
        if apt_id:
            row = db._execute("SELECT flat_number FROM apartments WHERE id = %s AND society_id = %s",
                              (apt_id, sid), fetch_one=True) or {}
            flat = f"Flat {row['flat_number']}" if row.get("flat_number") else None
        PushService.notify_owner_payment_reported(sid, flat, amt, mode, ref, officer_only=officer,
                                                  exclude_user_id=actor_id)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️  payment-to-verify notify failed: {e}")
        _report_push_problem("A notification could not be sent.")


def _notify_receipt_saved(db, sid, d, amt, particulars, use_pending):
    """
    Shared post-save notification for both fn_save_receipt and
    fn_save_receipt_pending paths — was previously duplicated in each
    branch, which is how the vendor-payer gap (item 3.3 / #14) went
    unnoticed: the apartment lookup existed in both copies, but neither
    had the equivalent vendor lookup, so a vendor-role receipt (e.g.
    security recording a vendor's pass payment) never notified the vendor
    at all, only admins.
    """
    try:
        entity_id = d.get("entity_id")
        role      = d.get("role")
        payer_user_id = None
        if entity_id and role == "apartment":
            payer_user = db._execute(
                "SELECT u.id AS user_id FROM users u "
                "WHERE u.linked_id = %s AND u.society_id = %s AND u.role='apartment'",
                (entity_id, sid), fetch_one=True,
            )
            payer_user_id = (payer_user or {}).get("user_id")
        elif entity_id and role == "vendor":
            payer_user = db._execute(
                "SELECT u.id AS user_id FROM users u "
                "WHERE u.linked_id = %s AND u.society_id = %s AND u.role='vendor'",
                (entity_id, sid), fetch_one=True,
            )
            payer_user_id = (payer_user or {}).get("user_id")
        # A pending receipt is not yet a received payment: the payer is notified when it is
        # verified (_notify_receipt_verified), never at creation.
        if payer_user_id and not use_pending:
            PushService.notify_payment_received(payer_user_id, amt, particulars)
        if use_pending:
            officer = False
            if role == "apartment" and entity_id:
                row = db._execute("SELECT fn_receipt_needs_officer(%s, %s, %s) AS x",
                                  (sid, d.get("user_id"), entity_id), fetch_one=True) or {}
                officer = bool(row.get("x"))
            if officer:
                PushService.notify_owner_payment_reported(sid, None, amt, d.get("mode"), d.get("transaction_id"),
                                                          officer_only=True, exclude_user_id=d.get("user_id"))
            else:
                PushService.notify_admin_payment_recorded(sid, amt, particulars, exclude_user_id=d.get("user_id"))
    except Exception as e:  # noqa: BLE001
        print(f"⚠️  payment push notify failed: {e}")
        _report_push_problem("A notification could not be sent.")


_RECEIPT_MODES = ("cash", "cheque", "upi", "card", "bank", "crypto", "neft", "rtgs", "imp", "other")
# Same list as receipts_mode_check in the database (neft/rtgs/imp were missing here, so a bank transfer
# could not be recorded at all).
_RECEIPT_REFERENCE_FOR_MODE = {
    "cheque": ("cheque_no", "Cheque number"),
    "upi": ("transaction_id", "UPI transaction / UTR reference"),
    "card": ("transaction_id", "Card transaction reference"),
    "bank": ("transaction_id", "Bank transaction reference"),
    "neft": ("transaction_id", "NEFT UTR reference"),
    "rtgs": ("transaction_id", "RTGS UTR reference"),
    "imp": ("transaction_id", "IMPS reference"),
}
_RECEIPT_MAX_LEN = {"particulars": 500, "cheque_no": 50, "transaction_id": 255, "source_reference": 255}
_RECEIPT_DEFAULT_CEILING = Decimal("1000000")
_RECEIPT_CASH_PAYER_THRESHOLD = Decimal("10000")


def _as_date(v):
    """date / datetime / ISO string -> date. Raises ValueError for anything else."""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, dt_date):
        return v
    return dt_date.fromisoformat(str(v).strip()[:10])


def _save_receipt_v3(db, d, sid):
    # Every check below fails CLOSED: if a rule cannot be evaluated the receipt is refused, it is not
    # silently let through (these used to sit inside bare `except: pass`).
    amt, amt_err = validate_amount(d.get("amount"))
    if amt_err:
        return False, amt_err, None

    # ── R1: Server-set created_by; reject client-supplied user_id ──────────
    server_user_id = get_current_user_id()
    if server_user_id is None:
        return False, "Authentication required", None
    client_user_id = d.get("user_id")
    if client_user_id is not None and str(client_user_id) != str(server_user_id):
        return False, "user_id does not match authenticated user", None
    if sid is None:
        return False, "No society in the current session", None

    server_role = get_current_user_role()

    # Capability check for the admin slice (shadow mode: audited, not blocking - see SHADOW_BY_DEFAULT).
    if server_role == "admin":
        try:
            from app.security.authorization import Cap as _Cap
            from app.security.service_guard import blocks as _blocks
            from app.security.service_guard import check as _check
            if _blocks(_check(_Cap.FINANCE_RECEIPT_PREPARE, "receipt", target_society_id=sid)):
                return False, "You don't have permission to do that.", None
        except Exception:  # noqa: BLE001
            log.exception("receipt prepare policy check failed")

    acc_id = d.get("acc_id")
    if not acc_id:
        return False, "Account is required", None
    try:
        acc_id = int(acc_id)
    except (ValueError, TypeError):
        return False, "Invalid account ID", None

    particulars = (d.get("particulars") or d.get("acc_particulars") or "").strip()
    if not particulars:
        return False, "Particulars are required", None

    # ── L4: free-text length caps (match the column sizes) ─────────────────
    cheque_no = (d.get("cheque_no") or "").strip() or None
    transaction_id = (d.get("transaction_id") or "").strip() or None
    source_reference = (d.get("source_reference") or "").strip() or None
    for _field, _val in (("particulars", particulars), ("cheque_no", cheque_no),
                         ("transaction_id", transaction_id), ("source_reference", source_reference)):
        if _val is not None and len(_val) > _RECEIPT_MAX_LEN[_field]:
            return False, f"{_field.replace('_', ' ').capitalize()} is too long (max {_RECEIPT_MAX_LEN[_field]} characters)", None

    raw_entity = d.get("entity_id")
    try:
        entity_id = int(raw_entity) if raw_entity not in (None, "") else None
    except (ValueError, TypeError):
        return False, "Invalid entity ID", None

    from app.utils import today_ist    # the server clock is UTC; "today" means today in India

    # ── Dates are parsed, not compared as strings ──────────────────────────
    try:
        receipt_date_obj = _as_date(d.get("receipt_date") or today_ist())
    except (ValueError, TypeError):
        return False, "Invalid receipt date", None
    receipt_date = receipt_date_obj.isoformat()
    if receipt_date_obj > today_ist():
        return False, "Receipt date cannot be in the future", None

    try:
        soc_info = db._execute(
            "SELECT calc_start_date, max_receipt_amount FROM societies WHERE id = %s", (sid,), fetch_one=True)
    except Exception:  # noqa: BLE001
        log.exception("receipt: could not read society settings (society %s)", sid)
        return False, "Could not check the society's receipt settings. Please try again.", None
    if not soc_info:
        return False, "Society not found", None
    try:
        if soc_info.get("calc_start_date") and receipt_date_obj < _as_date(soc_info["calc_start_date"]):
            return False, f"Receipt date cannot be earlier than {soc_info['calc_start_date']}", None
        # ── R6: Society-configurable amount ceiling ────────────────────────
        ceiling = _RECEIPT_DEFAULT_CEILING
        if soc_info.get("max_receipt_amount") is not None:
            ceiling = D(soc_info["max_receipt_amount"])
    except (ValueError, TypeError, ArithmeticError):
        log.exception("receipt: society settings unreadable (society %s)", sid)
        return False, "The society's receipt settings are invalid. Contact support.", None
    if amt > ceiling:
        return False, f"Amount exceeds maximum limit (₹{ceiling:,.2f})", None

    # ── L1: closed / locked accounting period, caught here and not at verification ──
    try:
        lock = db._execute("SELECT fn_check_fy_lock(%s, %s) AS m", (sid, receipt_date), fetch_one=True)
    except Exception:  # noqa: BLE001
        log.exception("receipt: FY lock check failed (society %s)", sid)
        return False, "Could not check the accounting period lock. Please try again.", None
    if lock and lock.get("m"):
        return False, lock["m"], None

    # ── R2: Server-validate role against actor's server-resolved role ──────
    client_role = d.get("role", "other")
    _ROLE_MAP = {
        "apartment": ("apartment",),
        "vendor": ("vendor",),
        # A guard collects at the gate: from a flat, a vendor, or a visitor (role "other" with the flat visited as the
        # entity). fn_save_receipt re-checks the entity and the visitor's name in SQL.
        "security": ("apartment", "vendor", "other"),
        "admin": ("apartment", "vendor", "security", "assets", "deposits", "other"),
        "master": ("apartment", "vendor", "security", "assets", "deposits", "other"),
        # The society's accountant prepares receipts for every payer type (verification stays maker-checker).
        "accountant": ("apartment", "vendor", "security", "assets", "deposits", "other"),
    }
    allowed_roles = _ROLE_MAP.get(server_role or "other", ("other",))
    if client_role not in allowed_roles:
        return False, f"Role '{client_role}' not permitted for this user", None

    # ── R3: Server-validate mode against the same allowlist as the database ─
    client_mode = d.get("mode", "cash")
    if client_mode not in _RECEIPT_MODES:
        return False, f"Invalid payment mode '{client_mode}'", None

    # ── M4: non-cash receipts must carry their payment reference ───────────
    needs = _RECEIPT_REFERENCE_FOR_MODE.get(client_mode)
    if needs and not {"cheque_no": cheque_no, "transaction_id": transaction_id}[needs[0]]:
        return False, f"{needs[1]} is required for {client_mode.upper()} payments", None

    # ── L2: a sizeable cash receipt must say who paid (the s.186 daily cash total is per payer) ──
    if client_mode == "cash" and amt >= _RECEIPT_CASH_PAYER_THRESHOLD and entity_id is None and not source_reference:
        return False, ("Cash receipts of ₹10,000 or more need a payer: pick the apartment, vendor or "
                       "staff member, or enter the payer's name in Source reference."), None

    # ── M1: server-side account rules (income / fund account, not bank, not inactive) ──
    ok_acc, why_acc = _validate_transaction_account(db, acc_id, sid, "receipt", role=client_role)
    if not ok_acc:
        return False, why_acc, None

    # Duplicate detection (same payer/amount/date/particulars in 24h, same bank reference) and the
    # concurrency lock that makes it reliable now live in fn_save_receipt, in one place.
    try:
        r = db._execute(
            "SELECT * FROM fn_save_receipt(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                sid,               # p_society_id
                acc_id,            # p_acc_id
                particulars,       # p_particulars
                amt,               # p_amount
                entity_id,         # p_entity_id
                client_role,       # p_role (server-validated)
                client_mode,       # p_mode (server-validated)
                receipt_date,
                server_user_id,    # p_created_by (server-set)
                cheque_no,
                transaction_id,
                source_reference,
            ),
            fetch_one=True,
        )
    except Exception as e:  # noqa: BLE001
        return False, _clean_pg_error(e), None

    receipt_id = (r or {}).get("receipt_id")
    receipt_status = (r or {}).get("status", "unknown")
    cash_warning = (r or {}).get("cash_warning")
    _notify_receipt_saved(db, sid, d, amt, particulars, use_pending=(receipt_status == 'pending'))

    # ── R8: Audit event. The call used the wrong signature before (positional db/sid/user, an
    # `after_value=` keyword), raised TypeError into a bare `except: pass`, and so no receipt
    # creation was ever audited. A failed audit write is now logged and shown to the user. ──
    audit_failed = False
    try:
        from app.security.authorization import Cap as _Cap
        from app.security.service_guard import audit_event as _audit_event
        audit_failed = not _audit_event(
            "receipt.create", "receipt", receipt_id,
            after={
                "amount": str(amt),
                "particulars": particulars,
                "entity_id": entity_id,
                "role": client_role,
                "mode": client_mode,
                "receipt_date": receipt_date,
                "status": receipt_status,
            },
            permission_used=_Cap.FINANCE_RECEIPT_PREPARE,
            actor_role=server_role or "unknown",
            society_id=sid,
            source="app",
        )
    except Exception:  # noqa: BLE001
        log.exception("audit write failed for receipt.create %s", receipt_id)
        audit_failed = True

    if receipt_status == 'confirmed':
        msg = f"Receipt of ₹{amt:,.2f} saved and confirmed [[receipt:{receipt_id}]]"
    else:
        msg = f"Receipt of ₹{amt:,.2f} saved — pending admin verification [[receipt:{receipt_id}]]"
    if cash_warning:
        msg += f" ⚠️ {cash_warning}"
    if audit_failed:
        msg += " ⚠️ The audit trail entry could not be written. Please tell your platform operator."
    return True, msg, receipt_id

# ════════════════════════════════════════════════════════════════════════════
# 3.  NEW: Expense save using fn_save_expense
# ════════════════════════════════════════════════════════════════════════════

_EXPENSE_ROLES = ("vendor", "security", "other", "assets", "deposits")
_EXPENSE_MAX_AMOUNT = Decimal("99999999.99")   # the expenses.amount column is NUMERIC(10,2); the approval ladder, not a cap, governs size
_EXPENSE_MAX_LEN = {"particulars": 500, "cheque_no": 50, "transaction_id": 255, "source_reference": 255}


def _save_expense_v3(db, d, sid):
    """
    Save a manual expense via fn_save_expense.
    acc_id IS the category — chosen by the user from the account dropdown.

    Mirrors the hardened receipt path: every check fails CLOSED, the creator is the authenticated user (never a
    client-supplied id), and the rules are enforced again inside fn_save_expense so a crafted request cannot skip them.
    """
    # ── EXP-L3: amount. NaN / Infinity / 3 decimals used to reach the database or raise uncaught errors ──
    raw_amt = d.get("amount")
    if raw_amt in (None, ""):
        return False, "Amount is required", None
    try:
        amt = D(raw_amt)
        if not amt.is_finite():
            raise ValueError("not finite")
        if amt != amt.quantize(Decimal("0.01")):
            return False, "Amount can have at most 2 decimal places", None
        if amt <= 0:
            return False, "Amount must be > 0", None
        # EXP-L1: the old ₹10 lakh hard cap blocked genuine lift / painting contracts. Size is now governed by the
        # approval ladder (expense_approval), and this only guards the column width.
        if amt > _EXPENSE_MAX_AMOUNT:
            return False, "Amount cannot exceed ₹99,999,999.99", None
    except (ValueError, TypeError, ArithmeticError):
        return False, "Invalid amount", None

    # ── Creator is the authenticated user, set on the server (never the form's user_id) ──
    server_user_id = get_current_user_id()
    if server_user_id is None:
        return False, "Authentication required", None
    client_user_id = d.get("user_id")
    if client_user_id is not None and str(client_user_id) != str(server_user_id):
        return False, "user_id does not match authenticated user", None
    if sid is None:
        return False, "No society in the current session", None
    server_role = get_current_user_role()

    # ── EXP-M7: capability check (shadow mode: audited, not blocking - see SHADOW_BY_DEFAULT) ──
    if server_role == "admin":
        try:
            from app.security.authorization import Cap as _Cap
            from app.security.service_guard import blocks as _blocks
            from app.security.service_guard import check as _check
            if _blocks(_check(_Cap.FINANCE_PAYMENT_PREPARE, "payment", target_society_id=sid)):
                return False, "You don't have permission to do that.", None
        except Exception:  # noqa: BLE001
            log.exception("expense prepare policy check failed")

    acc_id = d.get("acc_id")
    if not acc_id:
        return False, "Account is required", None
    try:
        acc_id = int(acc_id)
    except (ValueError, TypeError):
        return False, "Invalid account ID", None

    particulars = (d.get("particulars") or d.get("acc_particulars") or "").strip()
    if not particulars:
        return False, "Particulars are required", None
    cheque_no = (d.get("cheque_no") or "").strip() or None
    transaction_id = (d.get("transaction_id") or "").strip() or None
    source_reference = (d.get("source_reference") or "").strip() or None
    for _field, _val in (("particulars", particulars), ("cheque_no", cheque_no),
                         ("transaction_id", transaction_id), ("source_reference", source_reference)):
        if _val is not None and len(_val) > _EXPENSE_MAX_LEN[_field]:
            return False, f"{_field.replace('_', ' ').capitalize()} is too long (max {_EXPENSE_MAX_LEN[_field]} characters)", None

    # ── EXP-M9: role and mode are checked against the same lists the database uses, with a clear message ──
    client_role = (d.get("role") or "other").strip().lower()
    if client_role not in _EXPENSE_ROLES:
        return False, f"Invalid payee type '{client_role}'", None
    client_mode = (d.get("mode") or "cash").strip().lower()
    if client_mode not in _RECEIPT_MODES:
        return False, f"Invalid payment mode '{client_mode}'", None
    needs = _RECEIPT_REFERENCE_FOR_MODE.get(client_mode)
    if needs and not {"cheque_no": cheque_no, "transaction_id": transaction_id}[needs[0]]:
        return False, f"{needs[1]} is required for {client_mode.upper()} payments", None

    # ── EXP-M2: entity_id means different things for different payee types. It is a vendor ONLY when the payee
    # type is 'vendor'; a security-staff id used to be looked up as a vendor (wrong RCM class, wrong TDS payee). ──
    raw_entity = d.get("entity_id")
    try:
        entity_id = int(raw_entity) if raw_entity not in (None, "") else None
    except (ValueError, TypeError):
        return False, "Invalid payee ID", None
    vendor_id = entity_id if client_role == "vendor" else None

    # ── EXP-M1: account rules (income / liability account, bank account, inactive account) ──
    ok_acc, why_acc = _validate_transaction_account(db, acc_id, sid, "expense", role=client_role)
    if not ok_acc:
        return False, why_acc, None

    # ── Date ──
    try:
        expense_date = _as_date(d.get("expense_date") or dt_date.today()).isoformat()  # noqa: DTZ011
    except (ValueError, TypeError):
        return False, "Invalid expense date", None
    try:
        soc_info = db._execute("SELECT calc_start_date FROM societies WHERE id = %s", (sid,), fetch_one=True)
    except Exception:  # noqa: BLE001
        log.exception("expense date check could not be evaluated")
        return False, "Could not validate the expense date. Please try again.", None
    if soc_info and soc_info.get("calc_start_date") and expense_date < str(soc_info["calc_start_date"]):
        return False, f"Expense date cannot be earlier than {soc_info['calc_start_date']}", None

    # ── TDS %: blank means "use the computed rate" (the old default of 10 is gone) ──
    tds_pct_raw = d.get("tds_pct")
    try:
        tds_pct = D(tds_pct_raw) if tds_pct_raw not in (None, "") else Decimal(0)
        if not tds_pct.is_finite():
            raise ValueError("not finite")
    except (ValueError, TypeError, ArithmeticError):
        return False, "Invalid TDS %", None
    if tds_pct < 0 or tds_pct > 100:
        return False, "TDS % must be between 0 and 100", None

    # ── EXP-M3: the TDS section the person picked on the form is honoured (it used to be ignored at save, so the
    # form's own computed % was then refused as a mismatch). Only a section that has a rate table is accepted. ──
    override_section = (d.get("tds_section") or "").strip() or None
    if override_section is not None:
        acc_row = db._execute("SELECT tds_section FROM accounts WHERE id=%s AND society_id=%s",
                              (acc_id, sid), fetch_one=True)
        if override_section != ((acc_row or {}).get("tds_section") or None):
            # A section other than the account's own must exist in this society's rate table. (The account's own
            # section may be unconfigured: that case is saved and flagged for the CA below.)
            known = db._execute(
                "SELECT 1 AS ok FROM tds_section_rates WHERE society_id = %s AND section = %s LIMIT 1",
                (sid, override_section), fetch_one=True)
            if not known:
                return False, f"TDS section '{override_section}' is not configured for this society", None

    # RCM autofill: when a vendor is selected with a pre-classified rcm_category, auto-check RCM
    # (GSTRCM.md §B). Only for a real vendor payee (EXP-M2).
    rcm_applicable = bool(d.get("rcm_applicable"))
    rcm_category = d.get("rcm_category") or None
    if not rcm_applicable and vendor_id:
        v_rcm = db._execute(
            "SELECT rcm_category FROM vendors WHERE id=%s AND society_id=%s",
            (vendor_id, sid), fetch_one=True,
        )
        if v_rcm and v_rcm.get("rcm_category"):
            rcm_applicable = True
            rcm_category = v_rcm["rcm_category"]

    payment_nature = d.get("payment_nature")
    tds_sug = tds_compliance.suggest_expense_tax_fields(
        db, sid, acc_id, vendor_id, amt, expense_date=expense_date,
        override_section=override_section, payment_nature=payment_nature,
    )
    tds_section = tds_sug["tds_section"] or override_section
    if tds_sug["tds_applies"] and not tds_sug["pan_captured"] and tds_sug["pan_action"] == "block":
        return False, tds_sug["pan_warning"], None

    # P0 Item 2: the TDS % must equal the computed rate. A different value is refused with a clear message.
    computed_pct = tds_sug["tds_pct"] if tds_sug["tds_applies"] else Decimal(0)
    if tds_pct_raw not in (None, ""):
        if abs(tds_pct - computed_pct) > Decimal("0.001"):
            return False, (
                f"Entered TDS % ({tds_pct:.2f}%) does not match the computed rate "
                f"({computed_pct:.2f}%) for section {tds_sug['tds_section']} "
                f"(basis: {tds_sug['tds_basis']}). Correct the entry or contact admin "
                f"to adjust the TDS section rate configuration."
            ), None
    else:
        tds_pct = computed_pct

    # Phase 5.2: a capital expense booked against a depreciable BS account needs an explicit depreciation-rate confirmation.
    dep = tds_compliance.account_is_depreciable(db, sid, acc_id)
    if tds_sug["is_capital"] and dep["is_depreciable"] and not d.get("depreciation_confirmed"):
        return (
            False,
            (f"This expense is CAPITAL (Balance-Sheet asset) against a depreciable "
             f"account ({dep['depreciation_percent']}% depreciation). Confirm the "
             f"depreciation rate before saving so the asset isn't left under-depreciated."),
            None,
        )

    # Duplicate detection, the payee / creator / account / cash-limit / period-lock rules and the concurrency lock
    # live in fn_save_expense, in one place, so they cannot be bypassed by a different caller.
    try:
        r = db._execute(
            "SELECT * FROM fn_save_expense(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                sid, acc_id, particulars, amt,
                entity_id,           # a vendor, security-staff or asset id depending on `role` (checked in SQL)
                client_role, client_mode, expense_date,
                server_user_id,      # p_created_by (server-set)
                cheque_no, transaction_id, source_reference,
                tds_pct, tds_section, rcm_applicable, rcm_category,
            ),
            fetch_one=True,
        )
    except Exception as e:  # noqa: BLE001
        return False, _clean_pg_error(e), None

    expense_id = (r or {}).get("expense_id")
    expense_status = (r or {}).get("status", "unknown")
    cash_warning = (r or {}).get("cash_warning")
    msg = (f"Expense of ₹{amt:,.2f} recorded and confirmed [[expense:{expense_id}]]" if expense_status == "confirmed"
           else f"Expense of ₹{amt:,.2f} recorded — pending verification by another admin or the accountant [[expense:{expense_id}]]")
    if cash_warning:
        msg += f" ⚠️ {cash_warning}"

    # fn_compute_tds_pct returns 0% quietly when the section has no rate row. Never let that pass unseen.
    if tds_sug.get("tds_basis") == "section-not-configured":
        try:
            tds_compliance.flag_unconfigured_section(
                db, sid, expense_id, tds_sug.get("tds_section") or tds_section,
                tds_sug.get("tds_discriminator"), expense_date)
        except Exception:  # noqa: BLE001
            log.exception("could not flag unconfigured TDS section for expense %s", expense_id)
        msg += " ⚠️ No TDS rate is configured for this section; no TDS was deducted. Flagged for the CA."
    elif tds_sug.get("tds_basis") == "payee-required":
        msg += (" ⚠️ " + (tds_sug.get("tds_config_warning") or "Select the payee: the TDS rate depends on the payee type.")
                + " No TDS was deducted.")

    # ── EXP-M7: audit event (it was never written for expenses) and a notice to whoever can verify ──
    audit_failed = False
    try:
        from app.security.authorization import Cap as _Cap
        from app.security.service_guard import audit_event as _audit_event
        audit_failed = not _audit_event(
            "expense.create", "expense", expense_id,
            after={
                "amount": str(amt), "particulars": particulars, "entity_id": entity_id, "role": client_role,
                "mode": client_mode, "expense_date": expense_date, "acc_id": acc_id, "status": expense_status,
                "tds_pct": str(tds_pct), "tds_section": tds_section,
            },
            permission_used=_Cap.FINANCE_PAYMENT_PREPARE,
            actor_role=server_role or "unknown",
            society_id=sid,
            source="app",
        )
    except Exception:  # noqa: BLE001
        log.exception("audit write failed for expense.create %s", expense_id)
        audit_failed = True
    if expense_status == "pending":
        try:
            PushService.notify_admin_payment_recorded(sid, amt, particulars, exclude_user_id=server_user_id)
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  expense push notify failed: {e}")
    if audit_failed:
        msg += " ⚠️ The audit trail entry could not be written. Please tell your platform operator."
    return True, msg, expense_id


# ════════════════════════════════════════════════════════════════════════════
# 4.  NEW: Asset save (buy = fn_buy_asset, edit = UPDATE assets)
# ════════════════════════════════════════════════════════════════════════════

# ════════════════════════════════════════════════════════════════════════════
# 6.  Pay Dues form submit handler
#     Add this branch to _save_entity (entity == "pay_dues")
# ════════════════════════════════════════════════════════════════════════════

def _save_pay_dues(db, d, sid):
    """
    Handle form submission from the Pay Dues form.

    Flow:
      1. Recalculates total pending dues server-side (never trusts client amount).
      2. Caps the payment at pending dues — overpayment as advance credit is
         NOT allowed from this path (it needs an explicit admin flow).
      3. Calls fn_pay_apartment_dues_fifo(apartment_id, amount, mode,
         confirmed_by, particulars) in PostgreSQL.
      4. That function: iterates pending receivables FIFO, marks each paid/
         partial, sets confirmed_by/confirmed_at, creates receipt + transaction
         rows.

    receivables.confirmed_by / confirmed_at are declared inline in
    database/estatehub.sql; nothing to migrate.
    """
    apt_id = d.get("entity_id")
    if not apt_id:
        return False, "Apartment ID is required", None
    try:
        apt_id = int(apt_id)
    except (ValueError, TypeError):
        return False, "Invalid apartment ID", None

    # Server society scope — never the client-supplied data.society_id.
    sid = get_current_society_id()
    if not sid:
        return False, "No society session — log in again.", None

    # ── WHO IS PAYING — from the server session, never the form ──────────────
    # form_pay_dues_new is reachable by an 'apartment' login (the owner's
    # "Pay Now" button) as well as by admin, and fn_pay_apartment_dues_fifo has
    # no role check of its own: it settles the dues and posts a CONFIRMED
    # receipt for whatever apartment it is handed. So:
    #   * an apartment login is pinned to its OWN flat (entity_id from the
    #     form is ignored) and only ever *reports* a payment, which an admin
    #     then confirms — same contract as the Bill Group / Selective tabs;
    #   * only admin may post the payment directly;
    #   * everyone else (master has no society, vendor, security, ...) is refused.
    actor_role = get_current_user_role()
    if actor_role == "apartment":
        own_apt = get_current_linked_id()
        if not own_apt:
            return False, "Your login is not linked to an apartment.", None
        apt_id = int(own_apt)
    elif actor_role != "admin":
        return False, "You don't have permission to record a payment.", None

    # ── SERVER-SIDE AMOUNT AUTHORITY ─────────────────────────────────────────
    # Recalculate total pending dues from receivables. The client-supplied
    # amount is only accepted if it does not exceed pending dues plus an
    # explicit advance-payment allowance of 12 months' maintenance (so an owner
    # may prepay a full year ahead).
    pending_rows = db._execute(
        "SELECT SUM(amount - paid_amount)::NUMERIC(15,2) AS total_pending "
        "FROM receivables "
        "WHERE entity_id = %s AND role = 'apartment' "
        "  AND society_id = %s AND status IN ('pending','partial')",
        (apt_id, sid), fetch_one=True,
    ) or {}
    total_pending = D(pending_rows.get("total_pending") or 0)

    # Monthly charge for this apartment, used only for the 12-month advance
    # allowance. apartments has no maintenance column (the amount/rate/basis
    # live in apt_charges_fines_basis and the billing engine picks one of four
    # formulas), so take what billing actually produced for the flat in its most
    # recent billing month instead of re-deriving it here and drifting.
    # Advance-credit ('credit'), cancelled and rejected rows are not bills.
    apt_row = db._execute(
        "WITH m AS ( "
        "  SELECT COALESCE(period_month, DATE_TRUNC('month', due_date)::DATE) AS pm, "
        "         base_amount "
        "    FROM receivables "
        "   WHERE entity_id = %s AND role = 'apartment' AND society_id = %s "
        "     AND charge_kind = 'common_expense' "
        "     AND status IN ('pending','partial','unverified','paid') "
        ") "
        "SELECT COALESCE(SUM(base_amount), 0)::NUMERIC(15,2) AS monthly_maint "
        "  FROM m WHERE pm = (SELECT MAX(pm) FROM m)",
        (apt_id, sid), fetch_one=True,
    ) or {}
    monthly_maint = D(apt_row.get("monthly_maint") or 0)

    max_allowed = total_pending + (12 * monthly_maint)
    if max_allowed <= 0:
        return False, "No pending dues for this apartment", None

    amt, amt_err = validate_amount(d.get("amount"))
    if amt_err:
        return False, amt_err, None
    try:
        if amt > max_allowed:
            msg = (
                f"Amount ₹{amt:,.2f} exceeds the allowed limit "
                f"(pending dues ₹{total_pending:,.2f} + 12 months advance "
                f"₹{12 * monthly_maint:,.2f} = ₹{max_allowed:,.2f}). "
                "Pay within this limit or contact your society admin."
            )
            return False, msg, None
    except (ValueError, TypeError):
        return False, "Invalid amount", None

    # Attribution from the server session, never the client payload.
    confirmed_by = get_current_user_id()
    if not confirmed_by:
        return False, "No authenticated user — log in again.", None

    mode = d.get("mode", "cash")
    if mode not in ("cash", "cheque", "upi", "card", "bank", "crypto", "neft", "rtgs", "imp", "other"):
        return False, f"Invalid payment mode '{mode}'.", None
    particulars = d.get("particulars") or ""
    if mode != "cash":
        ref_bits = []
        if d.get("cheque_no"):      ref_bits.append(f"Cheque #{d['cheque_no']}")
        if d.get("transaction_id"): ref_bits.append(f"Txn {d['transaction_id']}")
        if ref_bits:
            particulars = (particulars + " — " if particulars else "") + " / ".join(ref_bits)

    # Owner: record a PENDING receipt only (no allocation, no ledger posting).
    # fn_report_apartment_payment_fifo re-checks in SQL that this user is the
    # apartment login linked to apt_id; an admin confirms it later through
    # fn_confirm_apartment_self_payment.
    if actor_role == "apartment":
        try:
            rep = db._execute(
                "SELECT * FROM fn_report_apartment_payment_fifo(%s,%s,%s,%s,%s,%s)",
                (apt_id, amt, mode, confirmed_by, particulars,
                 d.get("transaction_id") or d.get("cheque_no") or None),
                fetch_one=True,
            ) or {}
        except Exception as e:  # noqa: BLE001
            log.exception("pay_dues self-report failed (apartment_id=%s)", apt_id)
            return False, error_toast(e, "Unable to record this payment. Please try again.")["message"], None
        status_txt = str(rep.get("status") or "")
        if not status_txt.startswith("Success"):
            return False, (status_txt.replace("Error: ", "", 1)
                           or "Unable to record this payment. Please try again."), None
        _notify_payment_awaiting(sid, apt_id, amt, mode, d.get("transaction_id") or d.get("cheque_no"), confirmed_by)
        return True, f"Success: Payment reported (pending confirmation) [[receipt:{rep.get('receipt_id')}]]", None

    ok, msg, result = loaders.pay_apartment_dues_fifo(
        apartment_id=apt_id, amount=amt, mode=mode,
        confirmed_by=confirmed_by, particulars=particulars,
    )
    trx_id = result.get("transaction_id") if ok and result else None
    receipt_id = result.get("receipt_id") if ok and result else None
    if ok and receipt_id:
        msg = f"{msg} [[receipt:{receipt_id}]]"
    if ok and trx_id is None and receipt_id:
        # Raised for the treasurer / secretary / joint secretary to verify (an admin paying their own flat): nothing has
        # been received yet, so the payer is not told "payment received"; the officers are told to verify.
        _notify_payment_awaiting(sid, apt_id, amt, mode, None, confirmed_by, officer=True)
    elif ok:
        try:
            payer_user = db._execute(
                "SELECT id FROM users WHERE linked_id=%s AND society_id=%s AND role='apartment'",
                (apt_id, sid), fetch_one=True,
            )
            if payer_user:
                PushService.notify_payment_received(payer_user["id"], amt, d.get("particulars"))
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  notify_payment_received (pay_dues) failed: {e}")
            _report_push_problem("A notification could not be sent.")
    return ok, msg, trx_id


def _save_pay_due_bg(db, d, sid):
    bg_id = d.get("bill_group_id")
    if not bg_id: return False, "Bill group ID is required", None
    amt, amt_err = validate_amount(d.get("amount"))
    if amt_err:
        return False, amt_err, None

    mode = d.get("mode", "cash")
    ref = d.get("reference") or ""
    if mode != "cash":
        ref_bits = []
        if d.get("cheque_no"):      ref_bits.append(f"Cheque #{d['cheque_no']}")
        if d.get("transaction_id"): ref_bits.append(f"Txn {d['transaction_id']}")
        if ref_bits:
            ref = (ref + " — " if ref else "") + " / ".join(ref_bits)

    # Server society scope + authenticated actor (never the client payload).
    sid = get_current_society_id()
    user_id = get_current_user_id()
    if not sid or not user_id:
        return False, "No authenticated society session — log in again.", None

    # ── SERVER-SIDE AMOUNT AUTHORITY ─────────────────────────────────────────
    # Recalc the residual owed on this bill group; cap the payment at it.
    residual_rows = db._execute(
        "SELECT COALESCE(SUM(amount - paid_amount),0)::NUMERIC(15,2) AS residual "
        "FROM receivables WHERE bill_group_id = %s AND society_id = %s "
        "AND role = 'apartment' AND status IN ('pending','partial')",
        (bg_id, sid), fetch_one=True,
    ) or {}
    residual = D(residual_rows.get("residual") or 0)
    if residual <= 0:
        return False, "No pending amount on this bill group", None
    if amt > residual:
        return False, f"Amount ₹{amt:,.2f} exceeds bill-group residual ₹{residual:,.2f}", None

    actor_role = None
    actor_user = db._execute("SELECT role FROM users WHERE id = %s", (user_id,), fetch_one=True)
    actor_role = actor_user["role"] if actor_user else None

    if actor_role in ("admin", "master"):
        ok, msg, receipt_id = loaders.verify_receivable_bill_group(
            bg_id, confirmed_by=user_id, mode=mode, amount=amt
        )
        if ok and receipt_id:
            msg = f"{msg} [[receipt:{receipt_id}]]"
        return ok, msg, None

    try:
        res = db._execute(
            "SELECT fn_self_report_receivable_by_bill_group(%s, %s, %s, %s, %s) as msg",
            (bg_id, user_id, mode, amt, ref), fetch_one=True
        )
        msg = res["msg"] if res else "Unknown error"
        if msg.startswith("Success"):
            _notify_payment_awaiting(sid, None, amt, mode, ref or None, user_id, bill_group_id=bg_id)
            return True, msg, None
        return False, msg, None
    except Exception as e:  # noqa: BLE001
        return False, error_toast(e, "Unable to process this payment. Please try again.")["message"], None

def _save_pay_due_selective(db, d, sid):
    apt_id = d.get("entity_id")
    if not apt_id: return False, "Apartment ID is required", None
    
    rec_ids_raw = d.get("receivable_ids", "")
    if not rec_ids_raw: return False, "Receivable IDs are required for selective payment", None
    
    try:
        rec_ids = [int(x.strip()) for x in rec_ids_raw.split(",") if x.strip()]
        if not rec_ids: raise ValueError
    except:  # noqa: E722
        return False, "Invalid receivable IDs (must be comma separated integers)", None

    amt, amt_err = validate_amount(d.get("amount"))
    if amt_err:
        return False, amt_err, None

    mode = d.get("mode", "cash")
    ref = d.get("reference") or ""
    if mode != "cash":
        ref_bits = []
        if d.get("cheque_no"):      ref_bits.append(f"Cheque #{d['cheque_no']}")
        if d.get("transaction_id"): ref_bits.append(f"Txn {d['transaction_id']}")
        if ref_bits:
            ref = (ref + " — " if ref else "") + " / ".join(ref_bits)

    # Server society scope + authenticated actor (never the client payload).
    sid = get_current_society_id()
    user_id = get_current_user_id()
    if not sid or not user_id:
        return False, "No authenticated society session — log in again.", None

    # ── SERVER-SIDE AMOUNT AUTHORITY ─────────────────────────────────────────
    # Recalc the sum of residuals for exactly the selected receivables; cap.
    placeholders = ",".join(["%s"] * len(rec_ids))
    residual_rows = db._execute(
        f"SELECT COALESCE(SUM(amount - paid_amount),0)::NUMERIC(15,2) AS residual "
        f"FROM receivables WHERE id IN ({placeholders}) AND society_id = %s "
        f"AND role = 'apartment' AND status IN ('pending','partial')",
        (*rec_ids, sid), fetch_one=True,
    ) or {}
    residual = D(residual_rows.get("residual") or 0)
    if residual <= 0:
        return False, "No pending amount on the selected receivables", None
    if amt > residual:
        return False, f"Amount ₹{amt:,.2f} exceeds selected receivables' residual ₹{residual:,.2f}", None

    actor_role = None
    actor_user = db._execute("SELECT role FROM users WHERE id = %s", (user_id,), fetch_one=True)
    actor_role = actor_user["role"] if actor_user else None

    if actor_role in ("admin", "master"):
        try:
            res = db._execute(
                "SELECT * FROM fn_pay_apartment_dues_selective(%s, %s, %s, %s, %s, %s)",
                (apt_id, amt, rec_ids, mode, user_id, ref), fetch_one=True
            )
            return True, f"Success: Selective payment posted — transaction #{res['transaction_id']}", res['transaction_id']
        except Exception as e:  # noqa: BLE001
            return False, error_toast(e, "Unable to process this payment. Please try again.")["message"], None

    # Owner self-reporting
    try:
        res = db._execute(
            "SELECT fn_report_apartment_payment_selective(%s, %s, %s, %s, %s, %s, %s) as receipt_id",
            (apt_id, amt, rec_ids, mode, user_id, d.get("cheque_no"), d.get("transaction_id")), fetch_one=True
        )
        _notify_payment_awaiting(sid, apt_id, amt, mode, d.get("transaction_id") or d.get("cheque_no"), user_id)
        return True, f"Success: Payment reported (pending confirmation) [[receipt:{res['receipt_id']}]]", None
    except Exception as e:  # noqa: BLE001
        return False, error_toast(e, "Unable to process this payment. Please try again.")["message"], None

def _save_todo_reject(db, d, sid):
    """Reject a payment from the To Do list. The task is re-read for THIS user from the database, so a forged task key
    cannot reject something they are not meant to verify; fn_reject_apartment_self_payment checks the verifier again."""
    uid = get_current_user_id()
    sid = get_current_society_id()
    if not (uid and sid):
        return False, "No authenticated user — log in again.", None
    task_key = str(d.get("task_key") or "")
    kind, _, ref = task_key.partition(":")
    p_type = {"receipt": "receipt", "billgroup": "bill_group"}.get(kind)
    if not p_type or not ref:
        return False, "This task cannot be rejected.", None
    reason = (d.get("reason") or "").strip()
    if not reason:
        return False, "Give a reason for rejecting this payment", None
    penalty = 0
    if d.get("penalty_amount") not in (None, ""):
        penalty, err = validate_amount(d.get("penalty_amount"))
        if err:
            return False, f"Penalty: {err}", None
    task = db._execute("SELECT 1 AS ok FROM fn_todo_tasks(%s, %s) t WHERE t.task_key = %s AND t.action_key = 'verify'",
                       (sid, uid, task_key), fetch_one=True)
    if not task:
        return False, "This task is no longer waiting for you.", None
    try:
        res = db._execute("SELECT fn_reject_apartment_self_payment(%s, %s, %s, %s, %s) AS msg",
                          (p_type, ref, uid, penalty, reason), fetch_one=True) or {}
    except Exception as e:  # noqa: BLE001
        return False, error_toast(e, "Unable to reject this payment. Please try again.")["message"], None
    msg = str(res.get("msg") or "")
    if not msg.startswith("Success"):
        return False, msg.replace("Error: ", "", 1) or "Unable to reject this payment.", None
    return True, "Payment rejected. [[back:2]]", None


def _save_reverse_entry(db, d, sid):
    """Start (or, for a maker whose table row needs no checker, complete) a reversal with a typed reason."""
    uid = get_current_user_id()
    sid = get_current_society_id()
    if not (uid and sid):
        return False, "No authenticated user — log in again.", None
    target = str(d.get("target") or "")
    try:
        pk = int(d.get("target_pk"))
    except (TypeError, ValueError):
        return False, "This entry cannot be reversed.", None
    if target not in _REVERSIBLE or not _may_start_reversal(target, pk, sid):
        return False, "You cannot reverse this entry.", None
    reason = (d.get("reason") or "").strip()
    if len(reason) < 10:
        return False, "Give a reason of at least 10 characters", None
    try:
        ok, msg = loaders.delete_entity(target, pk, sid, reason)
    except Exception as e:  # noqa: BLE001
        return False, error_toast(e, "Unable to start this reversal.")["message"], None
    invalidate_kpi_cache()
    return ok, (msg or "Reversal requested") + " [[back:2]]" if ok else (msg or "Unable to reverse this entry."), None


def _save_check_decide(db, d, sid):
    """A checker's signed decision on a To Do 'check' task: a reversal (reversal:<id>) or a non-financial check
    (check:<id>). The task is re-read for THIS user, so a forged key cannot decide something they may not check."""
    from app.services import maker_checker_service as mcs
    uid = get_current_user_id()
    sid = get_current_society_id()
    if not (uid and sid):
        return False, "No authenticated user — log in again.", None
    task_key = str(d.get("task_key") or "")
    kind, _, ref = task_key.partition(":")
    if kind not in ("reversal", "check") or not ref.isdigit():
        return False, "This task cannot be decided here.", None
    row = db._execute("SELECT 1 AS ok FROM fn_todo_tasks(%s, %s) t WHERE t.task_key = %s", (sid, uid, task_key),
                      fetch_one=True)
    if not row:
        return False, "This task is no longer waiting for you.", None
    approve = str(d.get("decision") or "approve") == "approve"
    reason = (d.get("reason") or "").strip()
    password = str(d.get("password") or "")
    try:
        if kind == "reversal":
            if approve:
                ok, msg, run = mcs.approve_reversal(sid, int(ref), uid, password)
                if ok and run:
                    done, dmsg = loaders.delete_entity(run[0], run[1], sid, None, signed=True)
                    msg = dmsg if done else (dmsg or msg)
                    ok = ok and done
            else:
                ok, msg = mcs.reject_reversal(sid, int(ref), uid, reason)
        else:
            ok, msg, _st = mcs.decide_check(sid, int(ref), uid, approve, reason, password)
            if ok and _st == "approved":
                ran, rmsg = mcs.run_approved_check(sid, int(ref))
                msg = rmsg or msg
                ok = ok and ran
    except Exception as e:  # noqa: BLE001
        return False, error_toast(e, "Unable to record this decision.")["message"], None
    invalidate_kpi_cache()
    return ok, (msg + " [[back:2]]") if ok else msg, None


def _save_cash_handover(db, d, sid):
    """A guard declares the cash in hand for a shift; the database compares it with the cash receipts they raised."""
    uid = get_current_user_id()
    sid = get_current_society_id()
    if not (uid and sid) or get_current_user_role() != "security":
        return False, "Only a security guard can hand over cash.", None
    try:
        shift = dt_date.fromisoformat(str(d.get("shift_date") or "")[:10])
    except ValueError:
        return False, "Enter the shift date", None
    declared, err = validate_amount(d.get("declared_cash"), allow_zero=True)
    if err:
        return False, f"Cash in hand: {err}", None
    try:
        row = db._execute("SELECT * FROM fn_guard_cash_handover_submit(%s, %s, %s, %s, %s)",
                          (sid, uid, shift, declared, (d.get("note") or "").strip() or None), fetch_one=True) or {}
    except Exception as e:  # noqa: BLE001
        return False, error_toast(e, "Unable to record this hand-over. It may already have been recorded for that day.")["message"], None
    expected = row.get("expected_cash")
    try:
        who = (db._execute("SELECT name FROM users WHERE id = %s", (uid,), fetch_one=True) or {}).get("name")
        PushService.notify_cash_handover(sid, who, shift.strftime("%d %b"), declared, expected, exclude_user_id=uid)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️  cash hand-over notify failed: {e}")
        _report_push_problem("A notification could not be sent.")
    if row.get("status") == "disputed":
        return True, "Hand-over recorded, but it does not match what the system expects. An admin will check it. [[back:2]]", None
    return True, "Hand-over recorded. The society will accept it. [[back:2]]", None


def _save_verify_receivable_amt(db, d, sid):
    """
    Handle form submission from the Verify Receivable form.

    Unlike the old one-click 'Verify' action (which always force-settled
    the full residual), this reads the amount the form's user actually
    entered and passes it through to fn_verify_receivable, which now
    accepts a partial amount and leaves the row 'partial' if it doesn't
    fully clear the balance.
    """
    rec_id = d.get("entity_id")
    if not rec_id:
        return False, "Receivable ID is required", None
    try:
        rec_id = int(rec_id)
    except (ValueError, TypeError):
        return False, "Invalid receivable ID", None

    amt = d.get("amount")
    if not amt:
        return False, "Amount is required", None
    try:
        amt = D(amt)
        if amt <= 0:
            return False, "Amount must be > 0", None
    except (ValueError, TypeError):
        return False, "Invalid amount", None

    confirmed_by = d.get("user_id")
    try:
        confirmed_by = int(confirmed_by) if confirmed_by else None
    except (ValueError, TypeError):
        confirmed_by = None

    ok, msg = loaders.verify_receivable(
        receivable_id=rec_id, confirmed_by=confirmed_by,
        mode=d.get("mode", "cash"), amount=amt,
    )
    return ok, msg, rec_id

def _save_reject_receivable_amt(db, d, sid):
    # Determine if it's a bill group or a receipt by checking the type of entity_id.
    p_id = d.get("entity_id")
    if not p_id: return False, "ID is required", None
    
    penalty = d.get("penalty_amount")
    try: penalty = D(penalty) if penalty else 0
    except: penalty = 0  # noqa: E722
    
    # Attribution from the server session, never the form payload; fn_reject_apartment_self_payment re-checks the verifier.
    confirmed_by = get_current_user_id()
    if not confirmed_by:
        return False, "No authenticated user — log in again.", None
    reason = (d.get("reason") or d.get("penalty_reason") or "").strip() or None

    is_uuid = "-" in str(p_id)
    p_type = 'bill_group' if is_uuid else 'receipt'
    
    try:
        res = db._execute(
            "SELECT fn_reject_apartment_self_payment(%s, %s, %s, %s, %s) as msg",
            (p_type, str(p_id), confirmed_by, penalty, reason), fetch_one=True
        )
        msg = res["msg"] if res else "Unknown error"
        if msg.startswith("Success"): return True, msg, None
        return False, msg, None
    except Exception as e:  # noqa: BLE001
        return False, error_toast(e, "Unable to process this payment. Please try again.")["message"], None


# ════════════════════════════════════════════════════════════════════════════
# 7.  Asset Dispose form submit handler
#     Add entity == "asset_dispose" to _save_entity
# ════════════════════════════════════════════════════════════════════════════

def _save_asset_dispose(db, d, sid):
    """Sell / dispose an asset. SECURITY (fixed 2026-12): asset_id comes from a hidden form field and the merged prefill,
    both client-controlled, and this handler used to pass it straight to fn_dispose_asset, which looked the asset up by
    id alone -- so an admin of one society could dispose of (and post ledger entries into) another society's asset. The
    service proves the asset is sid's first, and passes sid to the SQL function, which refuses a mismatch as well."""
    return asset_deposit_service.dispose_asset(db, sid, d.get("user_id"), d)


def _save_deposit(db, d, sid):
    return asset_deposit_service.buy_deposit(db, sid, d.get("user_id"), d)


def _save_deposit_dispose(db, d, sid):
    return asset_deposit_service.dispose_deposit(db, sid, d.get("user_id"), d)


def _save_disposal_reverse(db, d, sid):
    return asset_deposit_service.reverse_disposal(
        db, sid, d.get("user_id"), d.get("kind"), d.get("row_id") or d.get("id"), d.get("reason"))


# ════════════════════════════════════════════════════════════════════════════
# 8.  Vendor Pass form submit handler
# ════════════════════════════════════════════════════════════════════════════

def _save_vendor_pass(db, d, sid):
    caller_role = d.get("caller_role")
    created_by  = d.get("user_id")

    # ── SECURITY (fixed 2026-08): vendor_user_id was previously trusted
    # straight from client-submitted form/prefill data — merged =
    # {**prefill, **form_data} in handle_form_submit lets form_data win,
    # and unlike society_id/user_id this field is never re-stamped
    # server-side. It's also not covered by the row-ownership guard at
    # merge step 6b, which only fires when "edit" in card_id — this is a
    # "new" form (vendor_pass_new). fn_sell_vendor_pass derives
    # v_society_id purely from whichever p_user_id row exists, with no
    # comparison to the caller's own society or identity anywhere in that
    # function, so a tampered vendor_user_id (e.g. via devtools on the
    # hidden form field) could post a receipt + pass + ledger transaction
    # into a DIFFERENT society's books — or as a different vendor within
    # the same society — attributed to a vendor who never asked for it.
    # Re-derive the target vendor server-side instead of trusting the
    # client value, the same way owner-initiated receipts/concerns force
    # apartment_id back to the caller's own flat at merge step 5.
    if caller_role == "vendor":
        # Vendor buying their own pass — never trust vendor_user_id from
        # the form; force it to the caller's own (server-stamped) user_id.
        vendor_user_id = created_by
    else:
        # Admin selling a pass on a vendor's behalf — re-look-up the
        # target vendor's login by entity_id (vendors.id), scoped to the
        # caller's own society, rather than trusting a client-submitted
        # vendor_user_id.
        entity_id = d.get("entity_id")
        if not entity_id:
            return False, "Vendor is required", None
        row = db._execute(
            "SELECT u.id FROM users u "
            "WHERE u.linked_id=%s AND u.society_id=%s AND u.role='vendor'",
            (entity_id, sid), fetch_one=True,
        )
        vendor_user_id = (row or {}).get("id")

    if not vendor_user_id:
        return False, "Vendor user ID is required", None

    pass_type = (d.get("pass_type") or "").strip()
    if pass_type not in ("1day", "7day", "1mth", "free_1mth"):
        return False, "Please select a pass type (1-Day / 7-Day / Monthly / Free 1-Month)", None

    mode = d.get("mode", "cash")
    if pass_type != "free_1mth" and mode != "cash" and not (d.get("cheque_no") or d.get("transaction_id")):
        return False, "Cheque No. or Payment Gateway ID is required for non-cash payables", None

    acc_id = chart_ids.SOCIETY_CHARGE  # SocC

    particulars = (d.get("particulars") or "").strip()
    if not particulars:
        pass_labels = {"1day": "1-Day Pass", "7day": "7-Day Pass", "1mth": "Monthly Pass", "free_1mth": "Free 1-Month Pass"}
        particulars = pass_labels.get(pass_type, pass_type)

    if mode != "cash":
        ref_bits = []
        if d.get("cheque_no"):      ref_bits.append(f"Cheque #{d['cheque_no']}")
        if d.get("transaction_id"): ref_bits.append(f"Txn {d['transaction_id']}")
        if ref_bits:
            particulars = (particulars + " — " if particulars else "") + " / ".join(ref_bits)

    try:
        r = db._execute(
            "SELECT * FROM fn_sell_vendor_pass(%s,%s,%s,%s,%s,%s,%s)",
            (
                int(vendor_user_id),
                pass_type,
                acc_id,
                mode,
                created_by,
                d.get("issued_date") or dt_date.today().isoformat(),  # noqa: DTZ011
                particulars,
            ),
            fetch_one=True,
        )
        valid_until = (r or {}).get("valid_until")
        receipt_id  = (r or {}).get("receipt_id")
        pass_id     = (r or {}).get("pass_id")
        # Resolve the vendor's profile PK so the post-save router can open the
        # Vendor Pass profile (where the pass Print/Save/Email controls live).
        vrow = db._execute(
            "SELECT linked_id FROM users WHERE id=%s", (int(vendor_user_id),), fetch_one=True
        ) or {}
        vendor_pk = (vrow or {}).get("linked_id")
        msg = f"Pass sold — valid until {valid_until}"
        if pass_id:
            msg += f" [[pass:{pass_id}]]"
        if vendor_pk:
            msg += f" [[vendor:{vendor_pk}]]"
        if receipt_id:
            msg += f" [[receipt:{receipt_id}]]"
        return True, msg, pass_id
    except Exception as e:  # noqa: BLE001
        return False, _clean_pg_error(e), None


def _save_event_ticket(db, d, sid):
    apt_user_id = d.get("apt_user_id")
    event_id    = d.get("event_id")
    # Attribution from the server session — the client payload must never be
    # able to claim another user's id (or fake admin status via created_by).
    created_by = get_current_user_id()
    if not created_by:
        return False, "No authenticated user — log in again.", None

    # Tweak 1 (2026-08): admin's "Sell Tickets" now supplies entity_id +
    # role from the drill-in picker instead of apt_user_id directly (that
    # field only exists at all for the self-buy apartment/vendor/security
    # path — see render_event_ticket_card). Resolve it to the same
    # users.id fn_sell_event_ticket has always taken as p_user_id.
    if not apt_user_id:
        role = d.get("role")
        entity_id = d.get("entity_id")
        if role and entity_id:
            try:
                urow = db._execute(
                    "SELECT id FROM users WHERE role=%s AND linked_id=%s AND society_id=%s",
                    (role, entity_id, sid), fetch_one=True,
                )
            except Exception as e:  # noqa: BLE001
                return False, _clean_pg_error(e), None
            if not urow:
                return False, f"No {role} user account found for the selected {role}", None
            apt_user_id = urow["id"]

    if not apt_user_id:
        return False, "Buyer is required", None
    if not event_id:
        return False, "Event is required", None

    try:
        quantity_adult = int(d.get("quantity_adult") or 0)
        quantity_child = int(d.get("quantity_child") or 0)
        if quantity_adult < 0 or quantity_child < 0:
            raise ValueError
        if quantity_adult + quantity_child < 1:
            raise ValueError
    except (ValueError, TypeError):
        return False, "Ticket quantities must be whole numbers ≥ 0, with at least 1 total", None

    mode = d.get("mode", "cash")
    cheque_no = d.get("cheque_no") or None
    transaction_id = d.get("transaction_id") or None
    if mode != "cash" and not (cheque_no or transaction_id):
        return False, "Cheque No. or Payment Gateway ID is required for non-cash payments", None

    particulars = d.get("particulars") or ""
    acc_id = d.get("acc_id")
    if acc_id:
        try:
            acc_id = int(acc_id)
        except (ValueError, TypeError):
            acc_id = None

    try:
        # Tweak 3 (2026-08): cheque_no/transaction_id now travel as their
        # own params straight into receipts.cheque_no/receipts.
        # transaction_id (columns that already existed and are used by
        # every other receipt-writing flow) instead of being string-
        # concatenated into particulars, which was a display-only
        # workaround, not a real fix.
        result, msg = event_service.book_event_tickets(
            society_id=sid,
            event_id=event_id,
            user_id=apt_user_id,
            quantity_adult=quantity_adult,
            quantity_child=quantity_child,
            mode=mode,
            created_by=created_by,
            issued_date=d.get("issued_date") or dt_date.today().isoformat(),  # noqa: DTZ011
            particulars=particulars,
            cheque_no=cheque_no,
            transaction_id=transaction_id,
            acc_id=acc_id,
        )
        if not result:
            return False, msg, None

        ticket_id  = result.get("event_ticket_id")
        receipt_id = result.get("receipt_id")
        amount = result.get("total_amount")
        parts = []
        if quantity_adult > 0:
            parts.append(f"{quantity_adult} adult")
        if quantity_child > 0:
            parts.append(f"{quantity_child} child")
        qty_label  = " | ".join(parts) + " ticket" + ("s" if (quantity_adult + quantity_child) != 1 else "")
        amt_label  = f" — ₹{D(amount):,.2f}" if amount else " — free"
        msg = f"{qty_label} issued{amt_label}"
        if ticket_id:
            msg += f" [[ticket:{ticket_id}]]"
        if receipt_id:
            msg += f" [[receipt:{receipt_id}]]"
        return True, msg, ticket_id
    except Exception as e:  # noqa: BLE001
        return False, _clean_pg_error(e), None


def _save_asset(db, d, sid, is_edit, pk):
    asset_name = (d.get("asset_name") or "").strip()
    if not asset_name:
        return False, "Asset name is required", None

    if is_edit:
        # Descriptive fields only. The old branch that wrote disposed / sale_value / sale_acc_id straight into the table
        # (reachable through the client-held prefill) is gone: it marked an asset disposed with no ledger entries.
        # Disposal goes through fn_dispose_asset only, and a disposed asset is read-only.
        try:
            pk = int(pk)
            rate = d.get("depreciation_rate")
            rate = None if rate in (None, "") else D(rate)
        except (ValueError, TypeError):
            return False, "Invalid asset ID or depreciation rate", None
        if rate is not None and not (0 <= rate <= 100):
            return False, "Depreciation rate must be between 0 and 100", None
        row = db._execute("SELECT disposed FROM assets WHERE id=%s AND society_id=%s", (pk, sid), fetch_one=True)
        if not row:
            return False, "Asset not found", None
        if row["disposed"]:
            return False, "A disposed asset cannot be edited. Reverse the disposal first.", None
        db._execute(
            "UPDATE assets SET asset_name=%s, asset_SNo=%s, company_name=%s, "
            "depreciation_rate=COALESCE(%s, depreciation_rate) WHERE id=%s AND society_id=%s",
            (asset_name, d.get("asset_sno") or d.get("asset_SNo"), d.get("company_name"), rate, pk, sid),
        )
        return True, "Asset updated", pk

    # New purchase: one fn_buy_asset call (ITC and the depreciation-rate override are arguments of the function, so
    # there is no second UPDATE to half-succeed). gst_disposal_liability is computed at disposal and is never taken
    # from the form.
    return asset_deposit_service.buy_asset(db, sid, d.get("user_id"), d)

def _safe_int(val, default=0):
    try:
        return int(val)
    except (ValueError, TypeError):
        return default

def _safe_float(val, default=0.0):
    """A rupee amount from a form field as a Decimal (the name is kept for its callers)."""
    try:
        return money(val)
    except (ValueError, TypeError):
        return D(default)

def _save_user_entity(db, d, sid, role, is_edit, pk):
    from werkzeug.security import generate_password_hash

    # ── APARTMENT ────────────────────────────────────────────────────────
    # Unlike vendor/security, `pk` here is apartments.id, not users.id.
    # That's not an arbitrary choice — fn_apartments_list.id, every
    # receivables/receipts/gate_access.entity_id row for role='apartment',
    # and _apt_id(filters) throughout loaders.py all already use
    # apartments.id as THE identifier for an apartment. Re-pointing that at
    # users.id to match vendor/security's convention would mean touching
    # dues generation, gate-pass evaluation, and every apartment-scoped
    # query in the app — out of scope for this merge. So apartment gets its
    # own branch here instead of sharing vendor/security's pk assumption,
    # while still sharing the "create/update a paired users login" logic.
    if role == "apartment":
        if is_edit:
            email = (d.get("email") or "").strip().lower()
            pw = (d.get("password") or "").strip()
            # Only touch `users` if a value was actually given — apartments
            # created before this merge (or via a path that predates it)
            # may have no linked login yet, and a blank edit shouldn't wipe
            # an existing email.
            if email or pw:
                set_parts, params = [], []
                if email:
                    set_parts.append("email=%s"); params.append(email)
                if pw:
                    set_parts.append("password_hash=%s"); params.append(generate_password_hash(pw))
                    set_parts += ["pin_hash=NULL", "pattern_hash=NULL"]      # a new password voids quick sign-in
                params += [pk, sid]
                db._execute(
                    f"UPDATE users SET {', '.join(set_parts)} "
                    "WHERE linked_id=%s AND role='apartment' AND society_id=%s AND user_type='owner'",
                    params,
                )
                if pw:
                    from app.services import device_service
                    device_service.revoke_for_users_where(
                        "linked_id=%s AND role='apartment' AND society_id=%s AND user_type='owner'", [pk, sid])
            # Coerce boolean string from dropdown
            apt_active = d.get("active", True)
            if isinstance(apt_active, str):
                apt_active = apt_active.lower() == "true"
            # NOTE (2026-09 bugfix, unrelated to the admin-only created_by/
            # updated_by removal elsewhere in this file): apartments has
            # never had a created_by/updated_by column in the schema —
            # this UPDATE/INSERT pair previously referenced them anyway,
            # which would throw "column does not exist" on every apartment
            # create/edit. Removed here; not something this merge dropped.
            r = db._execute(
                "UPDATE apartments SET owner_name=%s,mobile=%s,apartment_size=%s,"
                "alt_mobile=%s,alt_address=%s,apt_calc_start_date=%s,active=%s,"
                "owner_photo=COALESCE(NULLIF(%s, ''), owner_photo),"
                "id_proof=COALESCE(NULLIF(%s, ''), id_proof) "
                "WHERE id=%s AND society_id=%s RETURNING id",
                (
                    d.get("owner_name"), d.get("mobile"), d.get("apartment_size") or 0,
                    d.get("alt_mobile"), d.get("alt_address"), d.get("apt_calc_start_date"),
                    apt_active, d.get("owner_photo"), d.get("id_proof"),
                    pk, sid,
                ),
                fetch_one=True,
            )
            return True, "Apartment updated", r["id"] if r else None

        # Owner enrolment never creates a flat. The builder's Declaration workbook (Stage 5) is what creates the society's
        # flats, so the owner is enrolled INTO one of them, picked with the Apartment drill-in. This check is the
        # authority; the picker's own filter is only a convenience (its config travels through a browser store).
        try:
            apt_id = int(d.get("apartment_id"))
        except (TypeError, ValueError):
            return False, "Pick the apartment from the Builder's Declaration", None
        email = (d.get("email") or "").strip().lower()
        if not email:
            return False, "Email is required", None
        pw = d.get("password", "")
        if not pw:
            return False, "Password is required", None
        if validate_password(pw):
            return False, validate_password(pw), None

        have = db._execute(
            "SELECT flat_number FROM apartments WHERE id=%s AND society_id=%s AND active",
            (apt_id, sid), fetch_one=True)
        if not have:
            return False, ("That apartment is not in this society's Builder's Declaration. Upload the Declaration "
                           "(Stage 5) before enrolling its owner."), None
        flat = have["flat_number"]

        # Fill the declared flat, then give it a login, in ONE transaction. The flat row is locked first so two
        # admins enrolling the same flat at once cannot both attach a login to it.
        try:
            with db._conn() as conn:
                cur = conn.cursor()
                cur.execute("SELECT id FROM apartments WHERE id=%s AND society_id=%s AND active FOR UPDATE", (apt_id, sid))
                if not cur.fetchone():
                    return False, "That apartment is no longer available", None
                cur.execute("SELECT 1 AS x FROM users WHERE society_id=%s AND role='apartment' AND linked_id=%s",
                            (sid, apt_id))
                if cur.fetchone():
                    return False, f"Flat {flat} already has an owner login", None
                # The Declaration's area is authoritative; the form's figure is used only if the flat has none.
                _area = _safe_int(d.get("apartment_size"))
                cur.execute(
                    "UPDATE apartments SET owner_name=COALESCE(NULLIF(%s,''), owner_name), "
                    "mobile=COALESCE(NULLIF(%s,''), mobile), alt_mobile=COALESCE(NULLIF(%s,''), alt_mobile), "
                    "alt_address=COALESCE(NULLIF(%s,''), alt_address), owner_photo=COALESCE(NULLIF(%s,''), owner_photo), "
                    "id_proof=COALESCE(NULLIF(%s,''), id_proof), "
                    "apartment_size=CASE WHEN apartment_size > 0 THEN apartment_size "
                    "                    WHEN %s > 0 THEN %s ELSE apartment_size END, "
                    "updated_at=NOW() WHERE id=%s AND society_id=%s",
                    (d.get("owner_name"), d.get("mobile"), d.get("alt_mobile"), d.get("alt_address"),
                     d.get("owner_photo"), d.get("id_proof"), _area, _area, apt_id, sid),
                )
                cur.execute(
                    "INSERT INTO users(society_id,email,password_hash,role,login_method,linked_id,created_by) "
                    "VALUES(%s,%s,%s,'apartment','password',%s,%s) RETURNING id",
                    (sid, email, generate_password_hash(pw), apt_id, d.get("user_id")),
                )
        except Exception as e:  # noqa: BLE001
            return False, f"User account creation failed (rolled back): {_clean_pg_error(e)}", None

        try:        # same two follow-ups as bulk enrolment: opening receivable for this flat, undivided-interest shares
            from app.services import onboarding_service as _ob
            _ob.link_opening_receivable(sid, apt_id, flat)
        except Exception:
            logging.getLogger(__name__).exception("could not link opening receivable for flat %s in society %s", flat, sid)
        try:
            from app.services.up_aoa_actions import fill_after_enrolment
            fill_after_enrolment(sid)
        except Exception:
            logging.getLogger(__name__).exception("undivided-interest fill after enrolment skipped for society %s", sid)

        _move_temp_images("apartment", apt_id, sid, d)
        return True, f"Owner enrolled in apartment '{flat}'", apt_id

    # ── VENDOR / SECURITY ────────────────────────────────────────────────
    # pk is now vendors.id / security_staff.id (matches fn_vendors_list.id /
    # fn_security_list.id, and receivables/payables/receipts/expenses
    # .entity_id for these roles). The linked login lives in `users`,
    # resolved via linked_id — same pattern as the apartment branch above.

    if is_edit:
        email = (d.get("email") or "").strip().lower()
        pw = (d.get("password") or "").strip()
        if email or pw:
            set_parts, params = [], []
            if email:
                set_parts.append("email=%s"); params.append(email)
            if pw:
                set_parts.append("password_hash=%s"); params.append(generate_password_hash(pw))
                set_parts += ["pin_hash=NULL", "pattern_hash=NULL"]          # a new password voids quick sign-in
            params += [pk, role, sid]
            db._execute(
                f"UPDATE users SET {', '.join(set_parts)} "
                "WHERE linked_id=%s AND role=%s AND society_id=%s",
                params,
            )
            if pw:
                from app.services import device_service
                device_service.revoke_for_users_where("linked_id=%s AND role=%s AND society_id=%s", [pk, role, sid])
        if role == "security":
            sec_active = d.get("active", True)
            if isinstance(sec_active, str):
                sec_active = sec_active.lower() == "true"
            db._execute(
                "UPDATE security_staff SET name=%s,mobile=%s,shift=%s,"
                "salary_per_shift=%s,joining_date=%s,active=%s,"
                "photo=COALESCE(NULLIF(%s, ''), photo),"
                "id_proof=COALESCE(NULLIF(%s, ''), id_proof),"
                "updated_by=%s "
                "WHERE id=%s AND society_id=%s RETURNING id",
                (d.get("name"), d.get("mobile"), d.get("shift"),
                 _safe_float(d.get("salary_per_shift")), d.get("joining_date"), sec_active,
                 d.get("photo"), d.get("id_proof"), d.get("user_id"), pk, sid),
            )
        else:
            pan = (d.get("pan_number") or "").strip().upper()
            gstin = (d.get("gstin") or "").strip().upper()
            if pan and not re.match(r'^[A-Z]{5}[0-9]{4}[A-Z]$', pan):
                return False, "Invalid PAN format (expected: ABCDE1234F)", None
            if gstin and not re.match(r'^[A-Z0-9]{15}$', gstin):
                return False, "Invalid GSTIN format (expected: 15 alphanumeric characters)", None
            ven_active = d.get("active", True)
            if isinstance(ven_active, str):
                ven_active = ven_active.lower() == "true"
            db._execute(
                "UPDATE vendors SET name=%s,business_name=%s,service_type=%s,mobile=%s,"
                "service_description=%s,active=%s,"
                "photo=COALESCE(NULLIF(%s, ''), photo),"
                "logo=COALESCE(NULLIF(%s, ''), logo),"
                "license=COALESCE(NULLIF(%s, ''), license),"
                "pan_number=COALESCE(NULLIF(%s, ''), pan_number),"
                "gstin=COALESCE(NULLIF(%s, ''), gstin),"
                "updated_by=%s "
                "WHERE id=%s AND society_id=%s RETURNING id",
                (d.get("name"), d.get("business_name"), d.get("service_type"), d.get("mobile"),
                 d.get("service_description"), ven_active,
                 d.get("photo"), d.get("logo"), d.get("license"),
                 pan, gstin, d.get("user_id"), pk, sid),
            )
        return True, f"{role.title()} updated", pk

    email = (d.get("email") or "").strip().lower()
    if not email:
        return False, "Email is required", None
    pw = d.get("password", "")
    if not pw:
        return False, "Password is required", None
    if validate_password(pw):
        return False, validate_password(pw), None
    if role == "vendor" and not (d.get("business_name") or "").strip():
        return False, "Business Name is required", None

    try:
        with db._conn() as conn:
            cur = conn.cursor()
            if role == "security":
                cur.execute(
                    "INSERT INTO security_staff(society_id,name,mobile,shift,salary_per_shift,joining_date,photo,id_proof,active) "
                    "VALUES(%s,%s,%s,%s,%s,CURRENT_DATE,%s,%s,TRUE) RETURNING id",
                    (sid, d.get("name"), d.get("mobile"), d.get("shift"),
                     _safe_float(d.get("salary_per_shift")),
                     d.get("photo"), d.get("id_proof"))
                )
                dr = cur.fetchone()
            else:
                pan = (d.get("pan_number") or "").strip().upper()
                gstin = (d.get("gstin") or "").strip().upper()
                if pan and not re.match(r'^[A-Z]{5}[0-9]{4}[A-Z]$', pan):
                    raise ValueError("Invalid PAN format (expected: ABCDE1234F)")
                if gstin and not re.match(r'^[A-Z0-9]{15}$', gstin):
                    raise ValueError("Invalid GSTIN format (expected: 15 alphanumeric characters)")
                cur.execute(
                    "INSERT INTO vendors(society_id,business_name,name,service_type,mobile,service_description,photo,logo,license,active,pan_number,gstin) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE,%s,%s) RETURNING id",
                    (sid, d.get("business_name"), d.get("name"), d.get("service_type"), d.get("mobile"),
                     d.get("service_description"),
                     d.get("photo"), d.get("logo"), d.get("license"),
                     pan or None, gstin or None)
                )
                dr = cur.fetchone()

            domain_id = dr["id"] if dr else None
            if not domain_id:
                raise Exception(f"{role.title()} insert failed")  # noqa: TRY002

            cur.execute(
                "INSERT INTO users(society_id,email,password_hash,role,login_method,linked_id,created_by) "
                "VALUES(%s,%s,%s,%s,'password',%s,%s) RETURNING id",
                (sid, email, generate_password_hash(pw), role, domain_id, d.get("user_id"))
            )
    except ValueError as ve:
        return False, str(ve), None
    except Exception as e:  # noqa: BLE001
        return False, f"User account creation failed ({role} rolled back): {_clean_pg_error(e)}", None

    _move_temp_images(role, domain_id, sid, d)
    return True, f"{role.title()} '{email}' created", domain_id

# Which login types each kind of caller may create/edit on the Members screen (README §4.3):
# the admin any type, an owner family/tenant/visitor, a family member or tenant visitors only, a visitor none.
_HOUSEHOLD_TYPES = ("family", "tenant", "visitor")
_ALL_RESIDENT_TYPES = ("owner",) + _HOUSEHOLD_TYPES


def _creatable_resident_types(actor_role, actor_type) -> tuple:
    if actor_role in ("admin", "master"):
        return _ALL_RESIDENT_TYPES
    if actor_role == "apartment":
        if actor_type == "owner":
            return _HOUSEHOLD_TYPES
        if actor_type in ("family", "tenant"):
            return ("visitor",)
    return ()


def _save_apartment_user(db, d, sid, is_edit, pk):
    from werkzeug.security import generate_password_hash

    from app.security.audit_context import get_current_linked_id, get_current_user_id
    from app.services.committee_service import clean_email

    actor_uid = get_current_user_id()
    actor_row = db._execute(
        "SELECT role, user_type, linked_id FROM users WHERE id=%s AND society_id=%s AND active IS NOT FALSE",
        (actor_uid, sid), fetch_one=True,
    ) if actor_uid else None
    if not actor_row:
        return False, "Unauthorised: Could not identify current user", None

    actor_role = actor_row["role"]
    actor_type = actor_row["user_type"]
    is_admin_actor = actor_role in ("admin", "master")
    allowed_types = _creatable_resident_types(actor_role, actor_type)
    if not allowed_types:
        if actor_role == "apartment" and actor_type == "visitor":
            return False, "Unauthorised: Visitors cannot create members.", None
        return False, "Unauthorised: You cannot add or edit members.", None

    # The flat: an admin names it; a resident always acts on their OWN flat, whatever the browser sent.
    if is_admin_actor:
        try:
            apt_id = int(d.get("apartment_id"))
        except (TypeError, ValueError):
            return False, "Apartment is required", None
    else:
        apt_id = actor_row.get("linked_id") or get_current_linked_id()
        if not apt_id:
            return False, "Unauthorised: Your login is not linked to a flat", None
    if not db._execute("SELECT 1 AS x FROM apartments WHERE id=%s AND society_id=%s", (apt_id, sid), fetch_one=True):
        return False, "Apartment not found in this society", None

    email = clean_email(d.get("email"))
    name = (d.get("name") or "").strip()
    pw = (d.get("password") or "").strip()
    user_type = (d.get("user_type") or "").strip().lower()

    if is_edit:
        # Load the row being edited and make sure this caller may touch it at all.
        target = db._execute(
            "SELECT id, user_type, linked_id FROM users WHERE id=%s AND society_id=%s AND role='apartment'",
            (pk, sid), fetch_one=True,
        ) if pk else None
        if not target:
            return False, "Member not found", None
        if not is_admin_actor:
            if target["linked_id"] != apt_id:
                return False, "Unauthorised: That member belongs to another flat.", None
            if target["id"] == actor_uid:
                return False, "Use Settings to change your own details.", None
            if target["user_type"] not in allowed_types:
                return False, f"Unauthorised: You cannot edit a {str(target['user_type']).title()} login.", None
        user_type = user_type or target["user_type"]
        if user_type != "family" and db._execute(
                "SELECT 1 AS x FROM consent_records WHERE society_id=%s AND person_key=%s AND purpose='guardian_consent' "
                "AND withdrawn_at IS NULL", (sid, f"minor:{pk}"), fetch_one=True):
            return False, "This is a child's login (guardian consent on file); it must stay a Family member.", None
    if user_type not in _ALL_RESIDENT_TYPES:
        return False, "Please choose the member's type (family, tenant or visitor)", None
    if user_type not in allowed_types:
        who = (actor_type or actor_role or "you").title()
        return False, (f"Unauthorised: {who} can only create 'visitor' members." if allowed_types == ("visitor",)
                       else f"Unauthorised: you cannot create a '{user_type}' login."), None

    if not email:
        return False, "Enter a valid email address", None
    if not name:
        return False, "Name is required", None
    clash = db._execute("SELECT id FROM users WHERE lower(email)=%s" + (" AND id<>%s" if is_edit else ""),
                        (email, pk) if is_edit else (email,), fetch_one=True)
    if clash:
        return False, "This email is already used by another login", None

    if is_edit:
        set_parts, params = ["email=%s", "name=%s", "user_type=%s"], [email, name, user_type]
        if pw:
            pw_err = validate_password(pw)
            if pw_err:
                return False, pw_err, None
            set_parts.append("password_hash=%s"); params.append(generate_password_hash(pw))
            set_parts.append("must_change_password=TRUE")
            set_parts += ["pin_hash=NULL", "pattern_hash=NULL"]              # a new password voids quick sign-in
        if is_admin_actor:
            set_parts.append("linked_id=%s"); params.append(apt_id)
        params += [pk, sid]
        try:
            db._execute(f"UPDATE users SET {', '.join(set_parts)} WHERE id=%s AND society_id=%s AND role='apartment'", params)
        except Exception as e:  # noqa: BLE001
            return False, _friendly_member_error(e), None
        if pw:
            from app.services import device_service
            device_service.revoke_for_users_where("id=%s AND society_id=%s AND role='apartment'", [pk, sid])
        return True, f"Member '{email}' updated", pk

    # ── create ──────────────────────────────────────────────────────────────
    if user_type == "owner":
        # Order: Builder's Declaration must be complete before OWNER enrollment (it does not gate household logins).
        from app.services import undivided_declaration as ud
        decl = ud.status(sid)
        if not decl["balanced"] or not decl["evidence"]:
            return False, ("Owner enrollment requires the Builder's Declaration to be complete first "
                           "(shares total 100% and the Declaration PDF on file)."), None
    is_child = False
    if user_type != "owner":
        age_group = str(d.get("age_group") or "").strip().lower()
        if age_group not in ("adult", "child"):
            return False, "Say whether the person is an adult (18 or over) or a child (under 18)", None
        if age_group == "child":
            # DPDP Act s.9: a child's data may be processed only with a parent/lawful guardian's verifiable consent.
            # The consent is the signed-in owner's own act (or the admin attesting to consent on file), and the
            # login is limited to a Family member so it cannot become a tenant/visitor/owner record.
            if user_type != "family":
                return False, "A child's login can only be a Family member.", None
            if str(d.get("guardian_consent") or "").strip().lower() not in ("yes", "y", "true", "1"):
                return False, ("A parent or lawful guardian must consent before a child's login is created. "
                               "Choose 'Yes' under Parent/guardian consent."), None
            is_child = True
    if not pw:
        return False, "Password is required for new member", None
    pw_err = validate_password(pw)
    if pw_err:
        return False, pw_err, None

    try:
        with db._conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO users(society_id, email, name, password_hash, role, login_method, linked_id, user_type, created_by) "
                "VALUES(%s, %s, %s, %s, 'apartment', 'password', %s, %s, %s) RETURNING id",
                (sid, email, name, generate_password_hash(pw), apt_id, user_type, actor_uid),
            )
            new_id = cur.fetchone()["id"]
            if is_child:
                # Same transaction as the login: no child login can exist without its consent record.
                from app.services import dpdp_service as dpdp
                notice = dpdp.ensure_notice(sid, actor_uid)
                cur.execute(
                    "INSERT INTO consent_records (society_id, person_key, person_role, purpose, notice_version, "
                    "lawful_basis, created_by, user_id) VALUES (%s, %s, 'family', 'guardian_consent', %s, 'consent', %s, %s)",
                    (sid, f"minor:{new_id}", notice["version"], actor_uid,
                     actor_uid if actor_role == "apartment" else None),
                )
    except Exception as e:  # noqa: BLE001
        return False, _friendly_member_error(e), None
    return True, f"Member '{email}' added as {user_type.title()}", new_id


def _friendly_member_error(e: Exception) -> str:
    low = str(e).lower()
    if "duplicate key" in low or "unique constraint" in low:
        return "This email is already used by another login"
    return f"Could not save the member: {_clean_pg_error(e)}"


def _save_event(db, d, sid, is_edit, pk):
    from app.security.audit_context import get_current_user_role
    if get_current_user_role() not in ("admin", "master"):
        return False, "Unauthorised: Only admins can create or edit events.", None

    _acc_id = d.get("account_id")
    _acc_id = int(_acc_id) if _acc_id not in (None, "", "None") else None

    try:
        _ticket_price = D(d.get("ticket_price") or 0)
    except (TypeError, ValueError):
        _ticket_price = 0

    try:
        _ticket_price2 = D(d.get("ticket_price2") or 0)
    except (TypeError, ValueError):
        _ticket_price2 = 0

    if _ticket_price < 0 or _ticket_price2 < 0:
        return False, "Ticket prices cannot be negative", None
    if not is_edit:
        _ev_date = d.get("event_date")
        if _ev_date:
            try:
                if dt_date.fromisoformat(str(_ev_date)[:10]) < today_ist():
                    return False, "Event date cannot be in the past", None
            except (ValueError, TypeError):
                return False, "Invalid event date", None

    _ticket_name = (d.get("ticket_name") or "Adult").strip()
    _ticket_name2 = (d.get("ticket_name2") or "Child").strip()

    import html
    title = html.escape((d.get("title") or "").strip())
    description = html.escape((d.get("description") or "").strip())
    venue = html.escape((d.get("venue") or "").strip())

    if is_edit:
        _img = d.get("image") or None
        _img_clause = ", image=%s" if _img else ""
        _img_param = (
            title,
            description,
            d.get("event_date"),
            d.get("event_time"),
            venue,
            d.get("open_to", "all"),
            _acc_id,
            _ticket_name,
            _ticket_price,
            _ticket_name2,
            _ticket_price2,
        )
        if _img:
            _img_param += (_img,)
        _img_param += (pk, sid)
        db._execute(
            "UPDATE events SET title=%s, description=%s, event_date=%s, "
            f"event_time=%s, venue=%s, open_to=%s, account_id=%s, "
            f"ticket_name=%s, ticket_price=%s, ticket_name2=%s, ticket_price2=%s"
            f"{_img_clause} "
            "WHERE id=%s AND society_id=%s",
            _img_param,
        )
        try:    
            PushService.notify_event_created(sid, title or "Event", d.get("open_to", "all"), d.get("event_date"))
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  notify_event_created failed: {e}")
            _report_push_problem("A notification could not be sent.")
        return True, "Event updated", pk
    if not title:
        return False, "Title is required", None

    event_id, msg = event_service.create_event(
        society_id=sid,
        title=title,
        event_date=d.get("event_date"),
        venue=venue,
        description=description,
        event_time=d.get("event_time"),
        ticket_price=_ticket_price,
        ticket_price2=_ticket_price2,
        ticket_name=_ticket_name,
        ticket_name2=_ticket_name2,
        account_id=_acc_id,
        open_to=d.get("open_to", "all"),
        image=d.get("image"),
    )
    if not event_id:
        return False, msg, None

    try:
        PushService.notify_event_created(sid, title, d.get("open_to", "all"), d.get("event_date"))
    except Exception as e:  # noqa: BLE001
        print(f"⚠️  notify_event_created failed: {e}")
        _report_push_problem("A notification could not be sent.")
    return True, f"Event '{title}' created", event_id


def _concern_time_value(raw):
    """Normalise a preferred_time form value for the concerns.preferred_time
    TIME column.

    The form is optional, and an untouched time input comes back as "" (or
    None). The column is TIME, so it must be NULL when unset — the old
    fallback wrote the literal string "anytime" into a TIME column, which
    Postgres rejects outright ("invalid input syntax for type time"), so a
    NEW concern submitted without a preferred time failed to insert at all.
    On edit the same bad default was applied and an empty string was passed
    through unchanged, so blanking the field on an existing concern raised
    the same error instead of clearing it.
    """
    if raw in (None, ""):
        return None
    text = str(raw).strip()
    return text or None


def _save_concern(db, d, sid, is_edit, pk):
    if is_edit:
        # concerns.status is a read-only aggregate synced by
        # trg_concerns_assigns_sync_status from concerns_assigns rows (see
        # fn_sync_concern_status in estatehub.sql) — this generic edit form
        # only ever touches the concern's own descriptive fields
        # (apartment/type/description/preferred_time/image) and must NEVER
        # write status itself.
        #
        # It previously did: new_status = d.get("status", "open") and wrote
        # that into the UPDATE below. But "status" is hidden from this form's
        # fields (_HIDDEN_ON_FORM["concerns"] in schema_introspect.py), so
        # d.get("status", "open") always fell through to the "open" default —
        # meaning EVERY edit via the auto-added "Edit" button (profile_concern
        # is not in NO_EDIT_ACTION, so it gets one) silently reset an
        # assigned/resolved/closed concern's status back to 'open', only for
        # the aggregate trigger to correct it again on the next concerns_assigns
        # change. Real status transitions belong to their own dedicated
        # actions instead: Invite (invite_to_callbacks.py), Assign
        # (assign_to_callbacks.py), Resolved (loaders.resolve_concern_assignment
        # via the "vendor_resolve" action), and Closed (loaders.close_concern
        # via the "close_concern" action) — none of which go through this
        # function's edit branch at all.
        #
        # ── Stage guard ────────────────────────────────────────────────────
        # The remaining problem is the CONTENT, not the status: once vendors
        # have bid, an admin has been assigned, or the concern is closed,
        # editing the description/type/time out from under everyone who
        # already committed to it is wrong — and it silently invalidates the
        # service_type match that decides which vendors are invited.
        # Frozen stages: anything with a bid in, an assignment, or any
        # resolution at all. 'open' with nobody invited yet stays editable.
        touched = db._execute(
            "SELECT 1 AS touched FROM concerns_assigns "
            "WHERE concern_id=%s AND society_id=%s "
            "AND status IN ('bid_submitted', 'assigned', 'accepted', 'resolved', 'closed') "
            "LIMIT 1",
            (pk, sid), fetch_one=True,
        )
        if touched:
            return False, (
                "This concern can no longer be edited — someone has already bid on or "
                "been assigned to it. Close it and raise a new concern instead."
            ), None
        # Ownership: the hidden "id" field is client-supplied like any other
        # input, and concerns.apartment_id is force-stamped to the caller's
        # own flat at merge step 5 — so without this an owner who edited that
        # id could rewrite a DIFFERENT owner's concern and re-point it at
        # their own flat. The 6b row-ownership block only covers apartment /
        # vendor / security PROFILES, so concerns needed its own check.
        caller_role = get_current_user_role()
        if caller_role not in ("admin", "master"):
            owner_row = db._execute(
                "SELECT created_by FROM concerns WHERE id=%s AND society_id=%s",
                (pk, sid), fetch_one=True,
            ) or {}
            if owner_row.get("created_by") != get_current_user_id():
                return False, "You can only edit a concern you raised yourself", None
        concern_type = (d.get("concern_type") or "").strip() or DEFAULT_CONCERN_TYPE
        _upd_by_clause = ", updated_by=%s"
        db._execute(
            "UPDATE concerns SET apartment_id=%s, concern_type=%s, description=%s, "
            "preferred_time=%s"
            + (", image=%s" if d.get("image") else "")
            + _upd_by_clause
            + " WHERE id=%s AND society_id=%s",
            (
                (d.get("apartment_id"), concern_type,
                 d.get("description"), _concern_time_value(d.get("preferred_time")),
                 d.get("image"), d.get("user_id"), pk, sid)
                if d.get("image")
                else (d.get("apartment_id"), concern_type,
                       d.get("description"), _concern_time_value(d.get("preferred_time")),
                       d.get("user_id"), pk, sid)
            ),
        )
        return True, "Concern updated", pk
    desc = (d.get("description") or "").strip()
    if not desc:
        return False, "Description is required", None
    # A concern has to be attributable to a flat. Apartment callers are
    # force-stamped to their own flat at merge step 5, so they always have
    # one; admin/master keep the free "pick any flat" picker (a society-level
    # concern with no flat is a legitimate admin choice, and the column is
    # nullable by design).
    #
    # Vendor/security have no apartment_id at all — the field is
    # ADMIN_ONLY-editable, so it renders read-only and empty for them — and
    # a concern with apartment_id NULL can never be seen, invited for, or
    # closed by an owner, while every owner-facing push still fires at a
    # missing flat. The Vendor portal no longer renders a New button for
    # concerns at all (("vendor","concerns") is view-only), so this is the
    # server-side backstop for a directly-posted callback. Admin is exempt so
    # the society-level case stays legal.
    #
    # field_config's "required" rules cannot catch any of this:
    # field_config.get_validation() has no callers — every _save_* handler
    # validates its own fields by hand.
    if get_current_user_role() not in ("admin", "master") and not d.get("apartment_id"):
        return False, (
            "A concern must be raised against a flat. Please pick the flat first."
        ), None
    concern_type = (d.get("concern_type") or "").strip() or DEFAULT_CONCERN_TYPE
    r = db._execute(
        "INSERT INTO concerns(society_id, apartment_id, concern_type, description, "
        "preferred_time, status, image, created_at, created_by) "
        "VALUES(%s,%s,%s,%s,%s,'open',%s,NOW(),%s) RETURNING id",
        (
            sid,
            d.get("apartment_id"),
            concern_type,
            desc,
            _concern_time_value(d.get("preferred_time")),
            d.get("image") or None,
            d.get("user_id"),
        ),
        fetch_one=True,
    )
    new_id = (r or {}).get("id")
    # NOTE: qr_payload is NOT set here — trg_concerns_qr (a BEFORE INSERT
    # trigger on concerns, see estatehub.sql) already stamps it atomically
    # as part of the INSERT itself ("<society_id>-CON-<id>"), the same
    # instant new_id is assigned. Redoing it here with a second UPDATE would
    # just duplicate that value at best, and race it at worst.
    if new_id:
        try:
            PushService.notify_concern_created(sid, d.get("apartment_id"), concern_type)
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  notify_concern_created failed: {e}")
            _report_push_problem("A notification could not be sent.")
    return True, "Concern submitted", new_id


def _save_channel(db, d, sid, is_edit, pk):
    from app.security.audit_context import get_current_linked_id, get_current_user_role
    from app.services.alert_service import create_alert_channel
    ch_type = d.get("channel_type", "school_bus")
    ch_name = (d.get("name") or "").strip()
    identifier = (d.get("identifier") or "").strip() or None
    is_recurring = bool(d.get("is_recurring"))
    caller_role = get_current_user_role() or (d or {}).get("caller_role", "admin")
    if not ch_name:
        return False, "Channel name is required", None
    if not ch_type:
        return False, "Channel type is required", None
    if caller_role == "apartment":
        caller_apt_id = get_current_linked_id()
        if not caller_apt_id:
            return False, "Apartment profile not found. Please log in again.", None
        if ch_type in ("taxi", "visitor"):
            apartment_id = caller_apt_id
        else:
            apartment_id = None
    else:
        apartment_id = d.get("apartment_id") if ch_type in ("taxi", "visitor") else None
    if ch_type in ("taxi", "visitor") and not apartment_id:
        return False, "Target apartment is required for Taxi / Visitor channels.", None
    if ch_type == "visitor":
        # A presumed visitor needs only a QR pass. Only the flat's own resident can issue one: an admin doing it
        # would pre-approve a guest into someone else's home.
        if caller_role != "apartment":
            return False, "Only the flat's resident can create a visitor pass.", None
        from app.security.audit_context import get_current_user_id
        from app.services.visitor_pass_service import create_visitor_pass
        visitor_id, _terms, msg = create_visitor_pass(
            sid, int(apartment_id), get_current_user_id(), ch_name, vehicle_number=identifier,
            pass_type=d.get("pass_type"), visit_date=d.get("visit_date"), valid_until=d.get("valid_until"),
            time_from=d.get("visit_time_from"), time_to=d.get("visit_time_to"),
        )
        return bool(visitor_id), msg, visitor_id
    ok, msg = create_alert_channel(
        society_id=sid,
        channel_type=ch_type,
        name=ch_name,
        identifier=identifier,
        apartment_id=apartment_id,
        is_recurring=is_recurring,
    )
    if ok:
        try:
            import app.services.push_service as PushService
            PushService.notify_channel_created(sid, ch_name, ch_type, apartment_id=apartment_id)
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  Channel creation push notify failed: {e}")
            _report_push_problem("A notification could not be sent.")
        return True, "Channel created", None
    return False, msg or "Failed to create channel.", None


def _get_or_create_active_noc(db, society_id, apartment_id):
    """
    Returns the apartment's currently-valid nocs row, creating one if none
    exists. This is what gives a printed NOC a real id/certificate_no for
    the verification QR (validate_noc_qr in qr_service.py) to check —
    previously NOCs were pure preview text with no DB record at all.

    No created_by param/column: "Issue NOC" is roles:["admin"] only, so
    tracking WHICH admin issued it added no value.

    certificate_no format: NOC/<society_id>/<year>/<id> — assigned after
    insert since it embeds the row's own id.
    """
    import calendar
    from datetime import date

    existing = db._execute(
        "SELECT * FROM nocs WHERE society_id=%s AND apartment_id=%s "
        "AND status='valid' AND valid_until >= CURRENT_DATE "
        "ORDER BY created_at DESC LIMIT 1",
        (society_id, apartment_id), fetch_one=True,
    )
    if existing:
        return dict(existing)

    issued = today_ist()
    last_day = calendar.monthrange(issued.year, issued.month)[1]
    valid_until = date(issued.year, issued.month, last_day)
    row = db._execute(
        "INSERT INTO nocs(society_id, apartment_id, body_text, status, "
        "issued_date, valid_until) "
        "VALUES(%s,%s,'',%s,%s,%s) RETURNING *",
        (society_id, apartment_id, "valid", issued, valid_until),
        fetch_one=True,
    )
    noc_id = row["id"]
    certificate_no = f"NOC/{society_id}/{issued.year}/{noc_id}"

    from app.services.qr_service import generate_qr_code
    _qr_img, qr_payload = generate_qr_code(society_id, "NOC", noc_id)

    updated = db._execute(
        "UPDATE nocs SET certificate_no=%s, qr_payload=%s WHERE id=%s RETURNING *",
        (certificate_no, qr_payload, noc_id), fetch_one=True,
    )
    return dict(updated)


def _get_or_create_agreement(db, society_id):
    """
    Returns the society's persisted Agreement record (society_agreements),
    creating it once if it doesn't exist yet. Called right after the Setup
    Wizard completes (submit_setup_wizard) to auto-show the Agreement, and
    again later by anyone reprinting it — get-or-create makes both callers
    safe to call unconditionally without a separate existence check.

    No created_by param/column: only ever created via the admin-only Setup
    Wizard, so tracking WHICH admin added no value.

    Snapshots society/secretary details onto the row at creation time
    (mirrors nocs' body_text pattern — see its comment) so a later edit to
    the society profile never rewrites what was actually agreed to at
    onboarding. UNIQUE(society_id) — one agreement per society, never
    reissued/regenerated by this function once created.

    agreement_no format: AGR/<society_id>/<year>/<id> — assigned after
    insert since it embeds the row's own id, same convention as nocs'
    certificate_no.

    No verification QR is generated here (unlike NOC/receipts) — the
    Agreement is an internal onboarding record, not something a third
    party scans to verify; qr_payload is left NULL, reserved for that if
    ever needed later.
    """
    existing = db._execute(
        "SELECT * FROM society_agreements WHERE society_id=%s", (society_id,), fetch_one=True,
    )
    if existing:
        return dict(existing)

    society = db._execute("SELECT * FROM societies WHERE id=%s", (society_id,), fetch_one=True) or {}
    row = db._execute(
        "INSERT INTO society_agreements("
        "society_id, body_text, society_name, society_address, registration_number, "
        "secretary_name, secretary_email, secretary_sign) "
        "VALUES(%s,'',%s,%s,%s,%s,%s,%s) RETURNING *",
        (
            society_id,
            society.get("name"), society.get("address"), society.get("registration_number"),
            society.get("secretary_name"), society.get("secretary_email"), society.get("secretary_sign"),
        ),
        fetch_one=True,
    )
    agreement_id = row["id"]
    agreement_no = f"AGR/{society_id}/{today_ist().year}/{agreement_id}"
    updated = db._execute(
        "UPDATE society_agreements SET agreement_no=%s WHERE id=%s RETURNING *",
        (agreement_no, agreement_id), fetch_one=True,
    )
    return dict(updated)


def _save_gate_log(db, d, sid):
    eid = d.get("entity_id")
    if not eid:
        return False, "Entity ID required", None
    db._execute(
        "INSERT INTO gate_access(society_id,role,entity_id,time_in,time_out,created_by) "
        "VALUES(%s,%s,%s,COALESCE(%s::timestamp, NOW()),%s,%s)",
        (sid, d.get("role", "v"), eid, d.get("time_in"), d.get("time_out"), d.get("user_id")),
    )
    return True, "Gate log created", None


def _save_society(db, d, sid, is_edit, pk):

    if is_edit:
        society_dir = ASSETS_ROOT / str(pk)
        society_dir.mkdir(parents=True, exist_ok=True)
        _missing_files = []
        for field in ["logo", "login_background", "secretary_sign", "payment_qr"]:
            filename = d.get(field)
            if (
                filename
                and isinstance(filename, str)
                and "/" not in filename
                and "." in filename
            ):
                tmp = (ASSETS_ROOT / "default" / "society") / filename
                dst = society_dir / filename
                if tmp.exists():
                    if dst.exists():
                        dst.unlink()
                    tmp.rename(dst)
                elif not dst.exists():
                    # Neither the freshly-uploaded temp file nor an
                    # already-placed file exists at this filename — writing
                    # it to the DB would leave this field pointing at a
                    # 404 (this is exactly how payment_qr went stale before).
                    # Drop it so COALESCE(NULLIF(...)) below keeps whatever
                    # was there previously, and surface a toast instead of
                    # silently saving a broken image reference.
                    print(f"⚠️  _save_society: {field} file '{filename}' not found in "
                          f"app/assets/default/society/ or {society_dir}/ — "
                          f"keeping existing {field} unchanged")
                    _missing_files.append(field)
                    d[field] = ""
        caller_role = d.get("caller_role", "admin")
        if caller_role == "master":
            db._execute(
                "UPDATE societies SET name=%s,email=%s,phone=%s,address=%s,plan=%s,"
                "logo=COALESCE(NULLIF(%s, ''), logo),"
                "login_background=COALESCE(NULLIF(%s, ''), login_background),"
                "secretary_sign=COALESCE(NULLIF(%s, ''), secretary_sign),"
                "secretary_name=%s,secretary_phone=%s,"
                "plan_validity=%s,calc_start_date=%s,PAN_number=%s,gstin=%s,"
                "registration_number=%s,tan_number=%s,"
                "payment_qr=COALESCE(NULLIF(%s, ''), payment_qr), "
                "secretary_email=%s, gate_logic=%s, duty_hrs=%s, primary_bank_account_id=%s "
                "WHERE id=%s",
                (
                    d.get("name"),
                    d.get("email"),
                    d.get("phone"),
                    d.get("address"),
                    d.get("plan", "Free"),
                    d.get("logo"),
                    d.get("login_background"),
                    d.get("secretary_sign"),
                    d.get("secretary_name"),
                    d.get("secretary_phone"),
                    d.get("plan_validity"),
                    d.get("calc_start_date"),
                    d.get("pan_number"),
                    d.get("gstin"),
                    d.get("registration_number"),
                    d.get("tan_number"),
                    d.get("payment_qr"),
                    d.get("secretary_email"),
                    d.get("gate_logic"),
                    d.get("duty_hrs"),
                    d.get("primary_bank_account_id"),
                    pk,
                ),
            )
        else:
            db._execute(
                "UPDATE societies SET email=%s,phone=%s,address=%s,"
                "logo=COALESCE(NULLIF(%s, ''), logo),"
                "login_background=COALESCE(NULLIF(%s, ''), login_background),"
                "secretary_sign=COALESCE(NULLIF(%s, ''), secretary_sign),"
                "secretary_name=%s,secretary_phone=%s,"
                "payment_qr=COALESCE(NULLIF(%s, ''), payment_qr), "
                "secretary_email=%s, gate_logic=%s, duty_hrs=%s, primary_bank_account_id=%s "
                "WHERE id=%s",
                (
                    d.get("email"),
                    d.get("phone"),
                    d.get("address"),
                    d.get("logo"),
                    d.get("login_background"),
                    d.get("secretary_sign"),
                    d.get("secretary_name"),
                    d.get("secretary_phone"),
                    d.get("payment_qr"),
                    d.get("secretary_email"),
                    d.get("gate_logic"),
                    d.get("duty_hrs"),
                    d.get("primary_bank_account_id"),
                    pk,
                ),
            )
        msg = "Society updated"
        if _missing_files:
            field_list = ", ".join(_missing_files)
            msg += f" — warning: {field_list} file not found on disk, previous image kept"
        return True, msg, pk
    return False, "New society creation handled elsewhere", None


def _current_fy() -> int:
    """Financial-year start year for 'today' (1-Apr..31-Mar cycle). Mirrors
    fn_current_financial_year() in estatehub.sql — keep both in sync."""
    today = today_ist()
    return today.year - 1 if today.month < 4 else today.year


def _upsert_brought_forward(db, sid, acc_id, drcr_bf, bf_amount):
    """Manual admin edit via Settings -> Accounts always wins over an
    auto-calculated year-end value — sets is_auto_calculated=FALSE.
    (fn_close_financial_year, the year-end-close function this flag was
    originally written to protect against, was removed 2026-08 — it had
    an unfixed entry_side bug and no callers. The is_auto_calculated flag
    is left in place since it's still meaningful: it distinguishes a
    hand-entered BF from anything a future auto-close might write.)

    No created_by/updated_by params: brought_forward is admin-only
    (Settings -> Accounts, or the admin-only Setup Wizard) — those
    columns were removed from the table since tracking WHICH admin
    added no value.
    """
    fy = _current_fy()
    db._execute(
        "INSERT INTO brought_forward "
        "(society_id, financial_year, acc_id, drcr_bf, bf_amount, is_auto_calculated, created_at) "
        "VALUES (%s,%s,%s,%s,%s,FALSE,NOW()) "
        "ON CONFLICT (society_id, financial_year, acc_id) DO UPDATE SET "
        "drcr_bf=EXCLUDED.drcr_bf, bf_amount=EXCLUDED.bf_amount, "
        "is_auto_calculated=FALSE, updated_at=NOW()",
        (sid, fy, acc_id, drcr_bf, bf_amount),
    )


def _save_compliance_settings(db, d, sid, is_edit, pk):
    if not is_edit:
        return False, "Compliance settings cannot be created directly — use the society profile", None

    def _bool(v):
        if isinstance(v, str):
            return v.lower() == "true"
        return bool(v) if v is not None else None

    fields = {
        "sinking_fund_rate_basis": d.get("sinking_fund_rate_basis"),
        "repair_fund_rate_basis": d.get("repair_fund_rate_basis"),
        "fund_gst_exempt": _bool(d.get("fund_gst_exempt")),
        "fund_charges_interest": _bool(d.get("fund_charges_interest")),
        "gst_filing_cadence": d.get("gst_filing_cadence"),
        "gst_registered": _bool(d.get("gst_registered")),
        "gstin": (d.get("gstin") or "").strip().upper() or None,
        "tds_no_pan_action": d.get("tds_no_pan_action"),
        "default_export_format": d.get("default_export_format"),
    }

    # Task 1.6: the exemption's authority (resolution, opinion, who gave it). A field absent from the form keeps its stored
    # value; switching the exemption ON without all three on file is refused here with a clear message, before the database
    # constraint would refuse it with a technical one.
    _auth_cols = ("fund_gst_exempt_resolution_ref", "fund_gst_exempt_opinion_ref", "fund_gst_exempt_opinion_by")
    stored = db._execute("SELECT fund_gst_exempt, " + ", ".join(_auth_cols) + " FROM society_compliance_settings "
                         "WHERE society_id=%s AND id=%s", (sid, pk), fetch_one=True) or {}
    for col in _auth_cols:
        if col in d:
            fields[col] = (d.get(col) or "").strip() or None
    exempt_after = fields["fund_gst_exempt"] if fields["fund_gst_exempt"] is not None else bool(stored.get("fund_gst_exempt"))
    if exempt_after:
        missing = [lbl for col, lbl in zip(_auth_cols, ("resolution reference", "opinion reference", "who gave the opinion"))
                   if not (fields.get(col) if col in fields else stored.get(col))]
        if missing:
            return False, "To treat the funds as GST-exempt, record the authority: " + ", ".join(missing) + ".", None

    set_parts, params = [], []
    for col, val in fields.items():
        set_parts.append(f"{col}=%s")
        params.append(val)
    params.extend([sid, pk])

    db._execute(
        f"UPDATE society_compliance_settings SET {', '.join(set_parts)}, updated_at=NOW() "
        "WHERE society_id=%s AND id=%s RETURNING id",
        params,
    )
    return True, "Compliance settings updated", pk


def _save_tds_rate(db, d, sid, is_edit, pk):
    # Who may edit TDS rates: the CA (accountant login), the Treasurer, or the Secretary when no Treasurer is seated
    # (app/services/tax_rate_service.py); Master keeps platform-level edit. The society is the SERVER session's,
    # never the browser's `society_id`. The role gate before _save_entity is a convenience; this is the real check.
    from app.services import tax_rate_service
    if get_current_user_role() != "master":
        sid = get_current_society_id()
        allowed, why = tax_rate_service.may_edit_tax_rates(sid)
        if not allowed:
            return False, why, None
    # Both paths go through tax_rate_service so the dated chain stays consistent: a new rate gets its Act version
    # and closes the previous rate's end date; an edit changes values only (section / date identify the rate).
    payload = {
        "section": d.get("section"), "discriminator": d.get("discriminator"),
        "nature_of_income": d.get("nature_of_income"), "rate": d.get("rate"), "rate_no_pan": d.get("rate_no_pan"),
        "single_bill_threshold": d.get("single_bill_threshold"),
        "annual_aggregate_threshold": d.get("annual_aggregate_threshold"),
        "effective_from": d.get("effective_from"), "act_version": d.get("act_version"),
    }
    try:
        if is_edit:
            tax_rate_service.update_tds_rate(sid, pk, payload)
            return True, "TDS rate updated. Pending confirmation.", None
        tax_rate_service.add_tds_rate(sid, payload)
        return True, "TDS rate added. Pending confirmation.", None
    except (ValueError, PermissionError) as e:
        return False, str(e), None
    except Exception as e:  # noqa: BLE001
        return False, _clean_pg_error(e), None


def _save_account(db, d, sid, is_edit, pk):
    if is_edit:
        # bf_amount, depreciation_percent, is_depreciable are editable by
        # admin. bf_amount now lives in brought_forward (FY-scoped), not
        # accounts directly — accounts.bf_amount has been retired.
        bf_amount = d.get("bf_amount")
        dep_pct   = d.get("depreciation_percent")
        is_dep    = d.get("is_depreciable")

        # Normalise boolean string from dropdown
        if isinstance(is_dep, str):
            is_dep = is_dep.lower() == "true"

        bf_val = D(bf_amount) if bf_amount not in (None, "") else 0

        db._execute(
            "UPDATE accounts SET "
            "has_bf=%s, depreciation_percent=%s, is_depreciable=%s, "
            "parent_account_id=%s, mutuality_nature=%s "
            "WHERE id=%s AND society_id=%s",
            (
                bf_val != 0 or d.get("has_bf", False),
                D(dep_pct)   if dep_pct   not in (None, "") else 100,
                bool(is_dep)     if is_dep is not None else False,
                d.get("parent_account_id"),
                d.get("mutuality_nature"),
                pk, sid,
            ),
        )

        # The brought-forward sign always mirrors the account's own
        # nature (accounts.drcr_account is the single source of truth
        # for Dr/Cr — there is no separate drcr_bf column to drift out
        # of sync with it).
        acc_row = db._execute(
            "SELECT drcr_account FROM accounts WHERE id=%s AND society_id=%s",
            (pk, sid), fetch_one=True,
        ) or {}
        _upsert_brought_forward(db, sid, pk, acc_row.get("drcr_account") or "Dr", bf_val)

        return True, "Account updated", pk

    # New account
    name = (d.get("name") or "").strip()
    if not name:
        return False, "Account name required", None

    drcr = d.get("drcr_account") or None
    if drcr not in ("Cr", "Dr", None):
        drcr = None

    bf_amount = D(d.get("bf_amount") or 0)
    dep_pct   = D(d.get("depreciation_percent") or 100)
    is_dep_raw = d.get("is_depreciable", "false")
    is_dep = str(is_dep_raw).lower() == "true" if is_dep_raw is not None else False
    bf_side = "Cr" if drcr == "Cr" else "Dr"  # brought_forward.drcr_bf mirrors the account's own nature

    # ID: use next available integer (accounts.id is not serial in seeded DBs)
    max_r  = db._execute(
        "SELECT COALESCE(MAX(id),0) AS max_id FROM accounts WHERE society_id=%s",
        (sid,), fetch_one=True,
    )
    next_id = (max_r.get("max_id") or 0) + 1

    db._execute(
        "INSERT INTO accounts("
        "id, society_id, name, tab_name, header, drcr_account, "
        "has_bf, depreciation_percent, is_depreciable, mutuality_nature, tds_section, parent_account_id"
        ") VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            next_id, sid, name,
            d.get("tab_name") or None,
            d.get("header")   or None,
            drcr,
            bf_amount != 0 or d.get("has_bf", False),
            dep_pct,
            is_dep,
            d.get("mutuality_nature") or "mutual",
            d.get("tds_section") or None,
            d.get("parent_account_id"),
        ),
    )
    _upsert_brought_forward(db, sid, next_id, bf_side, bf_amount)

    return True, f"Account '{name}' created", next_id


def _save_apt_charge(db, d, sid, is_edit, pk):
    # NOTE: apt_charges_fines_basis columns are id, society_id, apt_id,
    # start_date, end_date, apt_maintenance_amount, apt_maintenance_rate,
    # apt_due_day, apt_interest_pct, apt_status, apt_sinking_fund_rate,
    # apt_repair_fund_rate, charges_interest. created_by/updated_by were
    # removed (2026-09): this is an admin-only settings table with no
    # self-service, so tracking WHICH admin added no value.
    # There is no apt_delay_fine / apt_fine column — those were stale
    # leftovers from an older schema.
    apt_status = d.get("apt_status")
    if isinstance(apt_status, str):
        apt_status = apt_status.lower() == "true"

    charges_interest = d.get("charges_interest")
    if isinstance(charges_interest, str):
        charges_interest = charges_interest.lower() == "true"

    try:
        maint_amount = D(d.get("apt_maintenance_amount") or 0)
        rate         = D(d.get("apt_maintenance_rate") or 3.0)
        due_day      = int(d.get("apt_due_day") or 5)
        _ip = d.get("apt_interest_pct")      # no silent default: blank = no interest (bye-law 46(a): rate set by General Body)
        interest_pct = D(_ip) if _ip not in (None, "") else None
        sinking_rate = D(d.get("apt_sinking_fund_rate") or 0)
        repair_rate  = D(d.get("apt_repair_fund_rate") or 0)
    except ValueError:
        return False, "Invalid numeric value", None

    if is_edit:
        db._execute(
            "UPDATE apt_charges_fines_basis SET apt_id=%s, start_date=%s, end_date=%s,"
            " apt_maintenance_amount=%s, apt_maintenance_rate=%s, apt_due_day=%s,"
            " apt_interest_pct=%s, apt_status=%s, apt_sinking_fund_rate=%s,"
            " apt_repair_fund_rate=%s, charges_interest=%s, interest_resolution_ref=%s "
            " WHERE id=%s AND society_id=%s",
            (
                d.get("apt_id"),
                d.get("start_date"),
                d.get("end_date"),
                maint_amount,
                rate,
                due_day,
                interest_pct,
                apt_status if apt_status is not None else True,
                sinking_rate,
                repair_rate,
                charges_interest if charges_interest is not None else True,
                (d.get("interest_resolution_ref") or "").strip() or None,
                pk,
                sid,
            ),
        )
        return True, "Apartment charge rule updated", pk

    apt_id = d.get("apt_id")
    start_date = d.get("start_date") or dt_date.today().isoformat()  # noqa: DTZ011

    r = db._execute(
        "INSERT INTO apt_charges_fines_basis(society_id, apt_id, start_date, end_date,"
        " apt_maintenance_amount, apt_maintenance_rate, apt_due_day, apt_interest_pct,"
        " apt_status, apt_sinking_fund_rate, apt_repair_fund_rate, charges_interest, interest_resolution_ref)"
        " VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (
            sid,
            apt_id,
            start_date,
            d.get("end_date"),
            maint_amount,
            rate,
            due_day,
            interest_pct,
            apt_status if apt_status is not None else True,
            sinking_rate,
            repair_rate,
            charges_interest if charges_interest is not None else True,
            (d.get("interest_resolution_ref") or "").strip() or None,
        ),
        fetch_one=True,
    )
    return (
        True,
        "Charge rule created",
        (r or {}).get("id"),
    )


def _save_ven_charge(db, d, sid, is_edit, pk):
    if is_edit:
        # ven_status arrives as the string "true"/"false" from the
        # schema-driven select control; cast explicitly (same fix as
        # apt_status in _save_apt_charge) rather than relying on
        # implicit text→boolean coercion.
        ven_status = d.get("ven_status")
        if isinstance(ven_status, str):
            ven_status = ven_status.lower() == "true"

        db._execute(
            "UPDATE ven_charges_fines_basis SET ven_id=%s, start_date=%s, end_date=%s,"
            " vendor_1day=%s, vendor_7day=%s, vendor_1mth=%s, ven_status=%s "
            " WHERE id=%s AND society_id=%s",
            (
                d.get("ven_id"),
                d.get("start_date"),
                d.get("end_date"),
                d.get("vendor_1day"),
                d.get("vendor_7day"),
                d.get("vendor_1mth"),
                ven_status if ven_status is not None else True,
                pk,
                sid,
            ),
        )
        return True, "Vendor charge rule updated", pk
    ven_id = d.get("ven_id")
    start_date = d.get("start_date") or dt_date.today().isoformat()  # noqa: DTZ011
    try:
        v1day = D(d.get("vendor_1day") or 0)
        v7day = D(d.get("vendor_7day") or 0)
        v1mth = D(d.get("vendor_1mth") or 0)
        
    except ValueError:
        return False, "Invalid numeric value", None
    r = db._execute(
        "INSERT INTO ven_charges_fines_basis(society_id, ven_id, start_date, end_date,"
        " vendor_1day, vendor_7day, vendor_1mth, ven_status)"
        " VALUES(%s,%s,%s,%s,%s,%s,%s,TRUE) RETURNING id",
        (sid, ven_id, start_date, d.get("end_date"), v1day, v7day, v1mth),
        fetch_one=True,
    )
    return (
        True,
        "Charge rule created",
        (r or {}).get("id"),
    )

def _save_payable_shift_fraction(db, d, pk):
    """Admin edit of a pending security-salary payable: only the shift fraction can change.

    The trigger payable_update_amount recomputes the amount as salary_per_shift x fraction. That would silently drop a
    patrol-missed-scan penalty already deducted in the amount, so such a payable is refused here.
    Role and society come from the server session, never from the form.
    """
    from app.security.audit_context import get_current_society_id, get_current_user_role
    if get_current_user_role() != "admin":
        return False, "Only the society admin can change a shift fraction", None
    server_sid = get_current_society_id()
    if not pk or not server_sid:
        return False, "Salary entry not found", None
    try:
        frac = Decimal(str(d.get("shift_fraction")).strip())
    except Exception:  # noqa: BLE001
        return False, "Shift Fraction must be a number", None
    if not (Decimal(0) < frac <= Decimal(1)):
        return False, "Shift Fraction must be above 0 and at most 1 (for example 0.5 for a half shift)", None
    row = db._execute(
        "SELECT role, status, description FROM payables WHERE id=%s AND society_id=%s",
        (pk, server_sid), fetch_one=True)
    if not row:
        return False, "Salary entry not found", None
    if row.get("role") != "security":
        return False, "Shift Fraction applies to security salary entries only", None
    if row.get("status") != "pending":
        return False, "Only a pending salary entry can be changed; this one is already " + str(row.get("status")), None
    if "penalty" in str(row.get("description") or "").lower():
        return False, "This salary includes a patrol penalty, which a shift-fraction change would wipe out. Cancel and regenerate it instead", None
    db._execute("UPDATE payables SET shift_fraction=%s WHERE id=%s AND society_id=%s AND status='pending' AND role='security'",
                (frac, pk, server_sid))
    new = db._execute("SELECT amount FROM payables WHERE id=%s AND society_id=%s", (pk, server_sid), fetch_one=True) or {}
    return True, f"Shift fraction set to {frac}; salary is now ₹{Decimal(str(new.get('amount') or 0)):,.2f}", pk


def _save_security_roster(db, d, sid, is_edit, pk):
    # assigned_by is never a form field — it's always the logged-in
    # user, stamped generically as d["user_id"] before _save_entity
    # is called (see "Always stamp user_id from auth" above).
    from app.security.service_guard import Cap, audit_event, check

    security_id = d.get("security_id")
    roster_date = d.get("roster_date")
    shift_type  = d.get("shift_type")
    assigned_by = d.get("user_id")

    if not security_id or not roster_date or not shift_type:
        return False, "Guard, shift date, and shift type are all required", None

    # Supervisors act through the capability matrix; admin and master are already gated by _perms_for.
    if get_current_user_role() not in ("admin", "master"):
        # The policy's resource type for this capability is "staff_roster" (authorization._RES). It was passed as
        # "security_roster", which the policy rejects as an unknown resource type, so every supervisor write was denied.
        if not check(Cap.STAFF_ROSTER_MANAGE, "staff_roster", pk, target_society_id=sid).allowed:
            return False, "You are not allowed to change the roster", None

    # The guard must belong to THIS society. The table's FK only points at security_staff(id), so without
    # this a forged form could roster another society's guard and feed their pay into this society's payables.
    try:
        guard = db._execute(
            "SELECT id FROM security_staff WHERE id=%s AND society_id=%s",
            (security_id, sid), fetch_one=True,
        )
    except Exception:  # noqa: BLE001
        return False, "Could not verify the guard. Please try again.", None
    if not guard:
        return False, "That guard does not belong to this society", None

    if is_edit:
        try:
            before = db._execute(
                "SELECT security_id, roster_date, shift_type FROM security_roster WHERE id=%s AND society_id=%s",
                (pk, sid), fetch_one=True,
            )
            if not before:
                return False, "Roster entry not found", None
            # A shift already turned into a payable run must not be moved or reassigned after the fact.
            locked = db._execute(
                "SELECT 1 FROM payables WHERE roster_id=%s AND society_id=%s LIMIT 1",
                (pk, sid), fetch_one=True,
            )
            if locked:
                return False, "This shift is already part of a payable run and cannot be changed", None
            # The lock is part of the UPDATE itself, not only the SELECT above: payables can be generated between
            # the two statements (each db._execute commits on its own), and the SELECT alone would then let a paid
            # shift be moved. The database trigger roster_locked_by_payable is the last line behind this.
            updated = db._execute(
                "UPDATE security_roster SET security_id=%s, roster_date=%s, shift_type=%s "
                " WHERE id=%s AND society_id=%s "
                "   AND NOT EXISTS (SELECT 1 FROM payables p WHERE p.roster_id = security_roster.id) "
                "RETURNING id",
                (security_id, roster_date, shift_type, pk, sid), fetch_one=True,
            )
            if not updated:
                return False, "This shift is already part of a payable run and cannot be changed", None
        except Exception as e:
            low = str(e).lower()
            if "payable run" in low:
                return False, "This shift is already part of a payable run and cannot be changed", None
            if "duplicate key" in low or "unique" in low:
                return False, "This guard already has a shift assigned on that date", None
            raise
        audit_event("roster.edited", "security_roster", pk, society_id=sid,
                    before=dict(before) if before else None,
                    after={"security_id": security_id, "roster_date": str(roster_date), "shift_type": shift_type},
                    permission_used=Cap.STAFF_ROSTER_MANAGE)
        return True, "Roster updated", pk

    try:
        r = db._execute(
            "INSERT INTO security_roster(society_id, security_id, roster_date, shift_type, assigned_by)"
            " VALUES(%s,%s,%s,%s,%s) RETURNING id",
            (sid, security_id, roster_date, shift_type, assigned_by),
            fetch_one=True,
        )
    except Exception as e:
        if "duplicate key" in str(e).lower() or "unique" in str(e).lower():
            return False, "This guard already has a shift assigned on that date", None
        raise
    new_id = (r or {}).get("id")
    audit_event("roster.created", "security_roster", new_id, society_id=sid,
                after={"security_id": security_id, "roster_date": str(roster_date), "shift_type": shift_type},
                permission_used=Cap.STAFF_ROSTER_MANAGE)
    return True, "Shift assigned", new_id

def _team_actor():
    """((actor_id, society_id), None) for an admin holding roles.manage in their OWN society, else (None, message).

    The society is always the server-side session's, never the form's: a posted society_id is ignored."""
    from app.security.audit_context import (
        get_current_society_id,
        get_current_user_id,
        get_current_user_role,
    )
    from app.security.authorization import Cap
    from app.security.service_guard import blocks, check
    if get_current_user_role() != "admin":
        return None, "Admin role required."
    sid = get_current_society_id()
    if not sid:
        return None, "Society not resolved."
    if blocks(check(Cap.ROLES_MANAGE, "role_assignment", target_society_id=int(sid))):
        return None, "You don't have permission to do that."
    return (get_current_user_id(), int(sid)), None


def _save_team_login(role, d, is_edit, pk):
    """Accountant / Supervisor / Staff profile forms -> team_service (same rules as the Team Logins tab)."""
    from app.services import team_service as ts
    actor, err = _team_actor()
    if err:
        return False, err, None
    uid, sid = actor
    try:
        if is_edit:
            active = d.get("active")
            if isinstance(active, str):
                active = active.strip().lower() == "true"
            member = ts.get_member(sid, pk)
            if not member or member["role"] != role:
                return False, "That login was not found.", None
            ok, msg = ts.update_member(uid, "admin", sid, pk, name=d.get("name"), active=active,
                                       new_password=d.get("password"), actor_society_id=sid)
            return ok, msg, pk if ok else None
        ok, msg = ts.create_login(uid, "admin", sid, role, d.get("name"), d.get("email"), d.get("password"),
                                  actor_society_id=sid)
        if not ok:
            return False, msg, None
        row = db._execute("SELECT id FROM users WHERE society_id=%s AND lower(email)=%s",
                          (sid, (d.get("email") or "").strip().lower()), fetch_one=True)
        return True, msg, (row or {}).get("id")
    except PermissionError as exc:
        return False, str(exc), None


def _save_committee_bearer(db, d, sid, is_edit, pk):
    """Committee bearer forms -> committee_service (audited, grants/revokes the office's role)."""
    from app.services import committee_service as cs
    actor, err = _team_actor()
    if err:
        return False, err, None
    uid, sid = actor
    from app.security.audit_context import get_current_user_role
    if not cs.may_manage(sid, uid, get_current_user_role()):      # same rule as the Managing Committee tab
        return False, "Only the President can appoint or end office-bearers, from the Admin Portal.", None
    try:
        if is_edit:
            reason = (d.get("end_reason") or "").strip()
            ok, msg = cs.update_office(uid, "admin", sid, pk, holder_name=d.get("holder_name"),
                                       term_end=d.get("term_end") or "", resolution_ref=d.get("resolution_ref"),
                                       actor_society_id=sid, email=d.get("email"), phone=d.get("phone"),
                                       signature_image=d.get("signature_image"))
            if ok and reason:
                ok, msg = cs.end_office(uid, "admin", sid, pk, reason, actor_society_id=sid)
            return ok, msg, pk if ok else None
        apartment_id = d.get("apartment_id") or d.get("apt_id")
        if not apartment_id:
            return False, "Choose the flat the office-bearer represents.", None
        # The seat is only useful with a login (it confers the signing powers), so link the flat's owner login
        # when it is unambiguous; otherwise appoint without one and say so (appoint's own message does).
        user_id = d.get("user_id") or None
        if not user_id:
            flat = cs.flat_detail(sid, apartment_id) or {}
            owners = flat.get("users") or []
            if len(owners) == 1:
                user_id = owners[0]["id"]
        ok, msg = cs.appoint(uid, "admin", sid, apartment_id, (d.get("office_code") or "").strip().lower(),
                             d.get("holder_name"), user_id=user_id, term_start=d.get("term_start") or None,
                             term_end=d.get("term_end") or None, resolution_ref=d.get("resolution_ref"),
                             actor_society_id=sid, email=d.get("email"), phone=d.get("phone"),
                             signature_image=d.get("signature_image"))
        if not ok:
            return False, msg, None
        row = db._execute("SELECT id FROM committee_offices WHERE society_id=%s AND apartment_id=%s AND "
                          "office_code=%s AND status='active' ORDER BY id DESC LIMIT 1",
                          (sid, apartment_id, (d.get("office_code") or "").strip().lower()), fetch_one=True)
        return True, msg, (row or {}).get("id")
    except PermissionError as exc:
        return False, str(exc), None


def _get_account_by_name(society_id, account_name):
    try:
        return db._execute(
            "SELECT * FROM accounts WHERE society_id=%s " "AND name ILIKE %s LIMIT 1",
            (society_id, f"%{account_name}%"),
            fetch_one=True,
        )
    except Exception:  # noqa: BLE001
        return None

# ════════════════════════════════════════════════════════════════════════════
# 9.  _validate_transaction_account — v3 replacement
#     Handles drcr_account = '' (empty string) identically to NULL.
# ════════════════════════════════════════════════════════════════════════════

def _validate_transaction_account(db, acc_id, society_id, transaction_type, role=None):
    """
    Validate account for receipt/expense (called from _save_receipt_v3; the same rules are
    enforced again inside fn_save_receipt, so a crafted request cannot skip them).
    drcr_account = 'Cr'   → income / fund  → allowed for receipts, blocked for expenses
    drcr_account = 'Dr'   → expense        → allowed for expenses, blocked for receipts
    drcr_account = NULL or '' → balance-sheet account → for a RECEIPT only with role 'deposits' or
                                'assets'; never the society's own bank account; inactive refused.
    """
    try:
        acc = db._execute(
            "SELECT a.id, a.name, a.drcr_account, a.is_active, s.primary_bank_account_id "
            "FROM accounts a JOIN societies s ON s.id = a.society_id "
            "WHERE a.id=%s AND a.society_id=%s",
            (acc_id, society_id), fetch_one=True,
        )
        if not acc:
            return False, "Invalid account for this society"

        drcr = acc.get("drcr_account") or ""
        name = acc.get("name")
        if acc.get("is_active") is False:
            return False, f"Account '{name}' is inactive."

        if transaction_type == "receipt":
            if drcr == "Dr":
                return False, f"Cannot use Expense account '{name}' for receipts."
            if acc.get("primary_bank_account_id") == acc.get("id"):
                return False, f"'{name}' is the society's bank account. Choose the income or fund account the money belongs to."
            if drcr == "" and (role or "other") not in ("deposits", "assets"):
                return False, (f"'{name}' is a balance-sheet account. Choose an income or fund account "
                               "(balance-sheet accounts are for deposit and asset receipts only).")
        if transaction_type == "expense":
            if drcr == "Cr":
                return False, f"Cannot use '{name}' for expenses: it is an income, liability or fund account."
            if acc.get("primary_bank_account_id") == acc.get("id"):
                return False, f"'{name}' is the society's bank account. Choose the expense account the money was spent on."
        return True, ""
    except Exception as e:  # noqa: BLE001
        return False, error_toast(e, "Unable to validate this account.")["message"]


# ════════════════════════════════════════════════════════════════════════════
# 10. _apply_portal_filters — updated to include security portal
# ════════════════════════════════════════════════════════════════════════════

def _apply_portal_filters(filters: dict, auth: dict) -> dict:
    role = get_current_user_role()
    f = dict(filters)
    f["portal_role"] = role   # server-set (overwrites anything the browser sent); the receipts loader keys on it
    # The browser may send "triage"; only a caller holding concern.triage keeps it (Needs Triage queue).
    f.pop("triage", None)
    f.pop("spv_assignee_id", None)   # set below from the session, never taken from the browser
    f.pop("stf_assignee_id", None)
    # A guard's patrol lists match their own KPI cards: never another guard's rows.
    if role == "security":
        f["security_user_id"] = get_current_user_id() or -1
    # Owner, vendor and security only ever see their own concerns, on Total Concerns too.
    if role in ("apartment", "vendor", "security"):
        f.pop("society_wide", None)
    if filters.get("triage") and role in ("supervisor", "admin"):
        from app.security.authorization import Cap
        from app.security.service_guard import check
        if check(Cap.CONCERN_TRIAGE, "concern", None, target_society_id=get_current_society_id()).allowed:
            f["triage"] = True
    if role == "admin":
        adm_user_id = get_current_user_id()
        if adm_user_id and filters.get("assigned_status"):
            f["adm_assignee_id"] = adm_user_id
    elif role in ("supervisor", "staff"):
        # Supervisor / staff are users rows: concerns_assigns.entity_id = users.id (roles SPV / STF). Same rule
        # as admin: the "Assigned To Me" KPIs pass assigned_status; plain browsing stays society-wide.
        team_user_id = get_current_user_id()
        if team_user_id and filters.get("assigned_status"):
            f["spv_assignee_id" if role == "supervisor" else "stf_assignee_id"] = team_user_id
    if role == "apartment":
        apt_id = get_current_linked_id()
        # Own scope only: the loaders prefer entity_id over apartment_id, and both live in the browser's nav store.
        # A login with no flat matches nothing rather than everything.
        f["apartment_id"] = apt_id or -1
        f.pop("entity_id", None)
        f.pop("entity_role", None)
        # Owner portal: show concerns created by this owner (concern creator)
        owner_user_id = get_current_user_id()
        if owner_user_id:
            f["concern_creator_id"] = owner_user_id
            # Reused by owner-scoped lists that key off the buyer's users.id
            # (e.g. list_event_ticket_items → event_tickets.user_id).
            f["owner_user_id"] = owner_user_id
    elif role == "vendor":
        # A vendor's `linked_id` (auth.linked_id) points at vendors.id, and
        # fn_vendors_list now returns vendors.id as its `id` column (matches
        # receivables/payables/receipts/expenses.entity_id for role='vendor'
        # too), so that's the correct scoping value for vendor-scoped
        # list/receipt/payable queries.
        vendor_linked_id = get_current_linked_id()  
        if vendor_linked_id:
            f["vendor_id"] = vendor_linked_id
            # Vendor portal: show every concerns_assigns row for this vendor
            # at any lifecycle stage (invited/bid_submitted/assigned/
            # resolved), not just formally-assigned ones.
            f["vnd_assignee_id"] = vendor_linked_id
        # Vendor's own bought tickets: event_tickets.user_id = users.id.
        f["owner_user_id"] = get_current_user_id() or -1
    elif role == "security":
        # linked_id for security = security_staff.id, and fn_security_list
        # now returns security_staff.id as `id` too (previously returned
        # users.id, which meant this filter never actually matched
        # anything —).
        sec_staff_id = get_current_linked_id()
        if sec_staff_id:
            f["security_id"] = sec_staff_id
        # user_id is used for receipts (created_by = users.id)
        # Security's own bought tickets: event_tickets.user_id = users.id.
        f["owner_user_id"] = get_current_user_id() or -1
        sec_user_id = get_current_user_id()
        if sec_user_id:
            f["user_id"] = sec_user_id
        # Security portal: show every concerns_assigns row for this security
        # staff member at any lifecycle stage (invited/bid_submitted/
        # assigned/resolved), not just formally-assigned ones.
        if sec_staff_id:
            f["sec_assignee_id"] = sec_staff_id
    return f

# ════════════════════════════════════════════════════════════════════════════
# MEMBER LEDGER SPECIFIC CONTROLS
# ════════════════════════════════════════════════════════════════════════════

def register_member_ledger_callbacks(app):
    from dash import Input, Output, State, callback_context, no_update

    @app.callback(
        Output("drilldown-store", "data", allow_duplicate=True),
        Input({"type": "drill-filter", "field": "financial_year"}, "value"),
        Input({"type": "ledger-page-btn", "dir": "prev"}, "n_clicks"),
        Input({"type": "ledger-page-btn", "dir": "next"}, "n_clicks"),
        State("drilldown-store", "data"),
        prevent_initial_call=True
    )
    @require_session
    def update_member_ledger_state(fy_val, prev_clicks, next_clicks, store_data):
        ctx = callback_context
        if not ctx.triggered or not store_data:
            return no_update
        
        trigger_id = ctx.triggered[0]["prop_id"]
        filters = store_data.get("filters", {})
        
        if "financial_year" in trigger_id:
            filters["financial_year"] = fy_val if fy_val else ""
            filters["member_ledger_page"] = 1 # Reset page on FY change
        elif "ledger-page-btn" in trigger_id:
            current_page = int(filters.get("member_ledger_page", 1))
            if "prev" in trigger_id:
                filters["member_ledger_page"] = max(1, current_page - 1)
            elif "next" in trigger_id:
                filters["member_ledger_page"] = current_page + 1
                
        store_data["filters"] = filters
        # Bumping the trigger forces the main drilldown callback to re-render
        store_data["trigger"] = store_data.get("trigger", 0) + 1 
        return store_data


# ════════════════════════════════════════════════════════════════════════════
# STATUTORY RESERVE APPROPRIATION — the one writing action on the FY Closing
# card (UP AOA Model Bye-Laws: a fixed share of net surplus to the Reserve Fund)
# ════════════════════════════════════════════════════════════════════════════
# Deliberately separate from register_drilldown_callbacks so the write path is
# readable on its own: this posts to the ledger, so every guard is explicit.

def register_fy_close_callbacks(app):

    # Year close is a capability action (ENIP P1.4): finance.year.close, held by the Treasurer alone. The society admin
    # keeps the screen but not the button; role and society come from the server-side session, never from auth-store.
    # Named plainly (no aliases): scripts/inventory_endpoints.py recognises the guard by these exact names.
    from app.security.authorization import Cap
    from app.security.service_guard import require_action

    def _close_resolve(*_a, **_k):
        return {"resource_id": None, "target_society_id": get_current_society_id()}

    def _close_denied(_decision):
        return (no_update, no_update, no_update,
                {"_toast": {"type": "error", "message": "Only the Treasurer can close a financial year."}})

    @app.callback(
        Output("drilldown-store", "data", allow_duplicate=True),
        Output("drill-content", "children", allow_duplicate=True),
        Output("drill-breadcrumb", "children", allow_duplicate=True),
        Output("profile-action-trigger", "data", allow_duplicate=True),
        Input("fy-close-reserve-submit", "n_clicks"),
        State("drilldown-store", "data"),
        State("auth-store", "data"),
        State("op-token-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    @require_action(Cap.FINANCE_YEAR_CLOSE, "fy_close", resolve=_close_resolve, on_deny=_close_denied)
    def close_fy_with_reserve(n_clicks, store, auth, op_token=None):
        if not ctx.triggered or not n_clicks:
            return no_update, no_update, no_update, no_update

        if store is None:
            store = {}

        society_id = get_current_society_id()
        if not society_id:
            toast = {"_toast": {"type": "error", "message": "Society not resolved."}}
            return no_update, no_update, no_update, toast

        filters = dict(nav_state.get_filters(store))
        fy = filters.get("financial_year") or filters.get("fy")
        try:
            fy = int(str(fy).split("-")[0])
        except (TypeError, ValueError):
            toast = {"_toast": {"type": "error",
                                 "message": "No financial year is selected on this card."}}
            return no_update, no_update, no_update, toast

        # The share is the Model Bye-Laws constant, not a user input: the
        # input box on the panel is display-only, so a tampered client value
        # cannot change what gets appropriated.
        from app.services import op_progress
        with op_progress.begin(op_token, "fy_close", "Closing the financial year", steps_total=2,
                               society_id=society_id) as _trk:
            _trk.step(1, "Posting the reserve appropriation and closing the year")
            result, err = loaders.close_fy_with_reserve_appropriation(
                society_id, fy, created_by=get_current_user_id())

        if err or not result:
            message = err or "The financial year could not be closed."
            import logging
            logging.getLogger(__name__).exception(
                f"FY close failed (society={society_id}, fy={fy}): {message}")
            banner_color, _banner_icon = "danger", "fa-exclamation-circle"
        else:
            status = result.get("status")
            if status == "closed":
                banner_color, _banner_icon = "success", "fa-check-circle"
                message = (
                    f"FY {fy}-{str(fy + 1)[-2:]} closed. "
                    f"₹{D(result.get('reserve_transferred') or 0):,.2f} appropriated "
                    f"to {result.get('reserve_acc_name') or 'the Reserve Fund'} "
                    f"(journal #{result.get('journal_id')})."
                )
            elif status == "already_closed":
                # Not an error: a double-click or a second admin racing the
                # first. The SQL guard posted nothing, so say so plainly
                # rather than implying a second appropriation happened.
                banner_color, _banner_icon = "info", "fa-info-circle"
                message = (
                    f"FY {fy}-{str(fy + 1)[-2:]} was already closed — nothing was "
                    "posted a second time."
                )
            elif status == "no_surplus":
                banner_color, _banner_icon = "warning", "fa-exclamation-triangle"
                message = ("There is no net surplus for this year, so there is "
                           "nothing to appropriate. The year is still marked closed.")
            else:
                banner_color, _banner_icon = "warning", "fa-exclamation-triangle"
                message = result.get("message") or f"Unexpected close status: {status}."

        store["trigger"] = store.get("trigger", 0) + 1
        content, bc, db_err = _render_current(store, auth)
        if db_err:
            banner_color = "warning"
            message = f"{message} ({db_err})"
        toast = {"_toast": {"type": "success" if banner_color == "success" else "error",
                             "message": message}}
        return store, content, bc, toast


    # -- Lock a financial year ------------------------------------------------
    # Irreversible, so: the Treasurer's capability (finance.period.close) is checked by the policy engine, role
    # and society come from the server-side session, the year is the card's selected year, and the service
    # re-checks every condition before anything is written.
    def _lock_resolve(*_a, **_k):
        return {"resource_id": None, "target_society_id": get_current_society_id()}

    def _lock_denied(_decision):
        return (no_update, no_update, no_update,
                {"_toast": {"type": "error", "message": "Only the Treasurer can lock a financial year."}})

    @app.callback(
        Output("drilldown-store", "data", allow_duplicate=True),
        Output("drill-content", "children", allow_duplicate=True),
        Output("drill-breadcrumb", "children", allow_duplicate=True),
        Output("profile-action-trigger", "data", allow_duplicate=True),
        Input("fy-lock-submit", "n_clicks"),
        State("fy-lock-reason", "value"),
        State("fy-lock-resolution", "value"),
        State("fy-lock-understood", "value"),
        State("drilldown-store", "data"),
        State("auth-store", "data"),
        State("op-token-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    @require_action(Cap.FINANCE_PERIOD_CLOSE, "fy_lock", resolve=_lock_resolve, on_deny=_lock_denied)
    def lock_financial_year(n_clicks, reason, resolution, understood, store, auth, op_token=None):
        if not ctx.triggered or not n_clicks:
            return no_update, no_update, no_update, no_update
        store = store or {}
        society_id = get_current_society_id()
        if not society_id:
            return no_update, no_update, no_update, {"_toast": {"type": "error", "message": "Society not resolved."}}
        filters = dict(nav_state.get_filters(store))
        fy = filters.get("financial_year") or filters.get("fy")
        try:
            fy = int(str(fy).split("-")[0])
        except (TypeError, ValueError):
            return no_update, no_update, no_update, {"_toast": {"type": "error",
                                                                "message": "No financial year is selected on this card."}}
        try:
            res_id = int(resolution) if resolution not in (None, "") else None
        except (TypeError, ValueError):
            return no_update, no_update, no_update, {"_toast": {"type": "error",
                                                                "message": "The resolution number must be a whole number."}}
        from app.services import fy_lock_service, op_progress
        with op_progress.begin(op_token, "fy_lock", "Locking the financial year", steps_total=2,
                               society_id=society_id) as _trk:
            _trk.step(1, "Checking the year and sealing it")
            ok, message, _details = fy_lock_service.lock_fy(
                society_id, fy, get_current_user_id(), reason, bool(understood), res_id)
        if not ok:
            return no_update, no_update, no_update, {"_toast": {"type": "error", "message": message}}
        store["trigger"] = store.get("trigger", 0) + 1
        content, bc, db_err = _render_current(store, auth)
        if db_err:
            message = f"{message} ({db_err})"
        return store, content, bc, {"_toast": {"type": "success", "message": message}}


# ════════════════════════════════════════════════════════════════════════════
# FINANCIAL RECONCILIATION — live difference for Provisions / Donations / Funds
# ════════════════════════════════════════════════════════════════════════════


def _finrec_stmt_balances(sid: int) -> dict:
    """Current ledger balances for Provisions, Donations/Gifts and Funds accounts."""
    try:
        # The LIKE patterns are literal text inside a parameterised query, so every % is doubled.
        rows = db._execute(
            "SELECT name, current_balance "
            "FROM fn_accounts_hierarchy(%s, NULL) "
            "WHERE (name ILIKE '%%Provisions%%' OR name ILIKE '%%Gift%%' OR name ILIKE '%%Donation%%' "
            "   OR name ILIKE '%%Sinking Fund%%' OR name ILIKE '%%Repair Fund%%' "
            "   OR name ILIKE '%%Corpus Fund%%' OR name ILIKE '%%Depreciation Fund%%') "
            "ORDER BY name",
            (sid,), fetch_all=True,
        ) or []
        return {r["name"]: float(r.get("current_balance") or 0) for r in rows}
    except Exception:
        log.exception("finrec: could not read ledger balances for society %s", sid)
        return {}


def _finrec_sid(triggered_sid) -> int | None:
    """The society whose balances may be shown. The id in the component is client-supplied, so it is only
    honoured for the master; everyone else gets their own society from the session."""
    from app.security.audit_context import get_current_society_id
    own = get_current_society_id()
    try:
        asked = int(triggered_sid)
    except (TypeError, ValueError):
        return None
    if own is not None and asked == int(own):
        return asked
    return asked if get_current_user_role() == "master" else None


def register_finrec_callbacks(app):
    """Live 'difference' cells of the Financial Reconciliation grid (Provisions / Donations / Funds)."""

    @app.callback(
        Output({"type": "finrec-diff", "acct": MATCH, "sid": MATCH}, "children"),
        Input({"type": "finrec-cash", "acct": MATCH, "sid": MATCH}, "value"),
        prevent_initial_call=True,
    )
    @require_session
    def update_finrec_diff(cash_value):
        triggered = ctx.triggered_id
        sid = _finrec_sid(triggered["sid"])
        if sid is None:
            return no_update
        stmt = _finrec_stmt_balances(sid).get(triggered["acct"], 0.0)
        diff = stmt - float(cash_value or 0)
        return html.Span(
            f"₹{diff:,.2f}",
            style={"fontSize": "12px", "fontWeight": "700",
                   "color": "#de5c52" if diff != 0 else "#17976e"}
        )

    @app.callback(
        Output({"type": "finrec-diff-total", "sid": MATCH}, "children"),
        Input({"type": "finrec-cash", "acct": ALL, "sid": MATCH}, "value"),
        prevent_initial_call=True,
    )
    @require_session
    def update_finrec_total(cash_values):
        sid = _finrec_sid(ctx.triggered_id["sid"])
        if sid is None:
            return no_update
        if cash_values is None:
            cash_values = []
        if not isinstance(cash_values, list):
            cash_values = [cash_values]
        total_stmt = sum(_finrec_stmt_balances(sid).values())
        diff_total = total_stmt - sum(float(v or 0) for v in cash_values)
        return html.Span(
            f"₹{diff_total:,.2f}",
            style={"fontSize": "12px", "fontWeight": "800",
                   "color": "#de5c52" if diff_total != 0 else "#17976e"}
        )
