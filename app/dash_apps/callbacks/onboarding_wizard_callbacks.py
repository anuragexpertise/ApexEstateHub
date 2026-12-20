# app/dash_apps/callbacks/onboarding_wizard_callbacks.py
"""
Restored Setup Wizard callbacks for the Onboarding Hub (onboarding review, PR-1).

Nav / per-step save / finalize. Every callback is wrapped in @require_session and the
module is listed in _SETUP_EXEMPT_MODULES so it works while the society is not yet active.

Step containers and rail items use key-based ids {"type": "onb-step", "key": <step_key>} and
{"type": "onb-rail", "key": <step_key>} so skipped steps never shift ids (§4.2). The current
step lives in the onb-setup-step store (mirrored to the session onb-wizard-step store).
"""
from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation

import dash_bootstrap_components as dbc
from dash import ALL, MATCH, Input, Output, State, ctx, dcc, html, no_update

from app.dash_apps.pages import onboarding_page as op
from app.dash_apps.pages.setup_wizard import (
    bf_ledger_kind,
    CATEGORIES,
    legal_hierarchy_rows,
    legal_regime_live,
    render_review,
    step_label,
    _bf_controls_panel,
)
from app.dash_apps.pages.wizard_registry import draft_key as _draft_key
from app.dash_apps.pages.wizard_registry import status_of as _status_of
from app.security.audit_context import (
    get_current_society_id,
    get_current_user_id,
    get_current_user_role,
)
from app.security.guards import require_session
from app.services import onboarding_service as ob
from app.services import paired_intake as pi
from app.services import regime_rules_admin as rra
from app.services.xlsx_templates import (
    build_bf_statement_template,
    build_tds_template,
    parse_upload,
)
from app.utils.fiscal import fy_start_date as _fy_start_date
from app.utils.fiscal import fy_start_year

P = op.P
NCAT = len(CATEGORIES)
LAST = NCAT - 1

_STATUS_DOT = {"todo": "○", "current": "●", "done": "✔", "error": "✖",
               "needs_review": "◐", "skipped": "—"}
_STATUS_DOT_COLOR = {"todo": "#b8c2cf", "current": "#1d74d8", "done": "#17976e",
                     "error": "#c0392b", "needs_review": "#e59620", "skipped": "#9aa3ad"}


def _session():
    sid, uid, role = get_current_society_id(), get_current_user_id(), get_current_user_role()
    if not uid:
        return None
    return (int(sid) if sid else None), int(uid), role


log = logging.getLogger(__name__)


def _draft_edit_block(s) -> str | None:
    """Why this session may not change the Setup Wizard draft, or None when it may.

    The Brought Forward callbacks write the declaration directly (ob._save_declaration), which does not apply the
    rules ob.save_step does, so the same two are applied here: only the society's administrator edits the draft,
    and nothing changes once the annexes are sealed or the society is past the wizard."""
    if not s or not s[0]:
        return "Your session has expired. Please sign in again."
    if s[2] != "admin":
        return "Only the administrator can edit the Setup Wizard."
    if ob.annexes_sealed(s[0]) or ob.state_of(s[0]) not in ("committee seated", "setup draft"):
        return "The Setup Wizard is locked once the annexes are sealed."
    return None


def _alert(msg, ok=True):
    return dbc.Alert(msg, color="success" if ok else "danger", className="py-2 mt-2",
                     style={"fontSize": "12.5px"}, dismissable=True)


def _decode(contents):
    if not contents or "," not in contents:
        return None
    try:
        import base64
        return base64.b64decode(contents.split(",", 1)[1])
    except Exception:                                                      # noqa: BLE001
        return None


def _states_pattern_list():
    """The matched components of the callback's single ALL-pattern State (a list), whatever its position.
    ctx.states_list holds one entry per State: a dict for a plain State, a list for a pattern State. Indexing it by a
    fixed position broke whenever a plain State (filename, pending data) sat before the pattern."""
    return next((item for item in ctx.states_list if isinstance(item, list)), [])


def _gather(states_list):
    """ctx.states_list entries -> {component id: value} and, for pattern-ALL states, {type: {index: value}}."""
    out = {}
    for item in (states_list or []):
        if isinstance(item, list):
            for sub in item:
                iid = sub.get("id") or {}
                idx = iid.get("index") if "index" in iid else (iid.get("acc_id") if "acc_id" in iid else iid.get("field"))
                out.setdefault(iid.get("type"), {})[idx] = sub.get("value")
            continue
        iid = item.get("id")
        if iid is not None and not isinstance(iid, dict):
            out[iid] = item.get("value")
    return out


def _group_nodes(nodes):
    """Every group node (top-level and nested) under ``nodes``, depth-first; plain int leaves skipped."""
    out = []
    for node in nodes:
        if isinstance(node, int):
            continue
        out.append(node)
        out.extend(_group_nodes(node.get("children") or []))
    return out


def _num(v):
    return None if v in (None, "") else v


def _iso(v):
    """Convert a date/datetime from a picker to an ISO string, or None."""
    if v is None or v == "":
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return str(v)


def _row_date(v):
    """A per-row effective date from an xlsx cell / stored value -> 'YYYY-MM-DD', None when blank. ValueError if invalid."""
    if v is None or str(v).strip() == "":
        return None
    if hasattr(v, "date") and callable(v.date):
        return v.date().isoformat()
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10]
    t = str(v).strip()[:10]
    if not _re.match(r"^\d{4}-\d{2}-\d{2}$", t):
        raise ValueError("must be a date as YYYY-MM-DD")
    from datetime import date as _d
    _d.fromisoformat(t)
    return t


def _tds_rows(form):
    secs, discs = form.get("tds-section") or {}, form.get("tds-discriminator") or {}
    row_eff = form.get("sw-tds-row-eff") or {}
    rows = []
    for i in sorted(secs):
        row = {"section": secs[i], "discriminator": discs.get(i) or "",
               "nature": (form.get("tds-nature") or {}).get(i),
               "rate": _num((form.get("tds-rate") or {}).get(i)),
               "rate_no_pan": _num((form.get("tds-rate-no-pan") or {}).get(i)),
               "single_bill": _num((form.get("tds-single-bill") or {}).get(i)),
               "annual_aggregate": _num((form.get("tds-agg-bill") or {}).get(i)),
               "effective_start_date": row_eff.get(str(i))}
        if any(row[k] is not None for k in ("rate", "rate_no_pan", "single_bill", "annual_aggregate")):
            rows.append(row)          # blank means "not entered": never a silent default (non-negotiable 4)
    return rows


def _bf_rows(form):
    from app.services import onboarding_service as _ob
    from database.seed import ACCOUNTS
    meta = {a[0]: a for a in ACCOUNTS}
    amts, rems = form.get("sw-bf-amt") or {}, form.get("sw-bf-remarks") or {}
    # Preserve previously stored evidence + ledger rows per account so a re-save never wipes them.
    saved = {}
    try:
        s = _session()
        if s and s[0]:
            bf = (_ob.load_draft(s[0]).get("brought_forward")) or {}
            saved = {int(r["acc_id"]): r for r in (bf.get("rows") or []) if r.get("acc_id") is not None}
    except Exception:                                                      # noqa: BLE001
        saved = {}
    rows = []
    seen = set()
    for aid, amt in amts.items():
        a = meta.get(aid)
        if not a:
            continue
        seen.add(int(aid))
        prev = saved.get(int(aid)) or {}
        has_saved = bool(prev.get("evidence_id") or prev.get("ledger_rows") or prev.get("bf_amount") or prev.get("remarks"))
        if amt in (None, "", 0, 0.0) and not rems.get(aid) and not has_saved:
            continue
        rows.append({
            "acc_id": aid, "tab": a[2], "side": a[5],
            "bf_amount": str(amt or prev.get("bf_amount") or 0),
            "remarks": rems.get(aid) or prev.get("remarks") or "",
            "evidence_id": prev.get("evidence_id"),
            "sha256": prev.get("sha256"),
            "filename": prev.get("filename"),
            "ledger_rows": prev.get("ledger_rows"),
        })
    # Preserve saved rows for accounts that have no input in this render (e.g. hidden
    # accounts) so a re-save never wipes previously entered BF data.
    for acc_id, prev in saved.items():
        if acc_id in seen:
            continue
        a = meta.get(acc_id)
        if not a:
            continue
        rows.append({
            "acc_id": acc_id, "tab": a[2], "side": a[5],
            "bf_amount": str(prev.get("bf_amount") or 0),
            "remarks": prev.get("remarks") or "",
            "evidence_id": prev.get("evidence_id"),
            "sha256": prev.get("sha256"),
            "filename": prev.get("filename"),
            "ledger_rows": prev.get("ledger_rows"),
        })
    return rows


def _uploaded(form, field):
    """Saved filename of a wizard image upload/camera capture (the hidden form-field-hidden value), else None.
    A raw 'data:image' value is a capture still being converted to a file, so it is not stored."""
    val = (form.get("form-field-hidden") or {}).get(field)
    return val if isinstance(val, str) and val.strip() and not val.startswith("data:") else None


# Scalar fields that always render with a non-None default (see setup_wizard.render_category_content). For these,
# a value of None can only mean the admin cleared the box, so it must clear the saved value instead of being
# ignored. Fields that render empty (value=None) are deliberately not listed: for them None is ambiguous.
_CLEARABLE = {
    "society_details": ("constitution_confirmed",),     # unticking the box must remove the saved confirmation
    "apartment": ("apt_cost", "apt_budget", "apt_rate", "apt_amt", "apt_due_day"),
    "vendor": ("vendor_1day", "vendor_7day", "vendor_1mth"),
    "brought_forward": ("fy",),
}


def _cleared_step_keys(step_key, form):
    """Draft keys of `step_key` the admin has emptied (number input cleared -> None)."""
    raw = _raw_step_values(step_key, form)
    return [k for k in _CLEARABLE.get(step_key, ()) if k in raw and raw[k] is None]


def _to_step_values(step_key, form):
    """Map live form values -> draft fields for one step, keyed by DRAFT key (wizard_registry.STEP_KEYS)."""
    return {k: val for k, val in _raw_step_values(step_key, form).items() if val is not None}


def _raw_step_values(step_key, form):
    """Like _to_step_values but keeping None, so a cleared field can be told apart from a missing step.

    This is the ONE mapping from wizard input ids (sw-...) to draft fields. Add a new wizard input here and
    nowhere else (wizard_registry no longer keeps a copy)."""
    v = {}
    if step_key == "society_details":
        v = {"address": form.get("sw-society-address"), "email": form.get("sw-society-email"),
             "phone": form.get("sw-society-phone"), "state": form.get("sw-society-state"),
             "constitution": form.get("sw-society-constitution"),
             # The checkbox stores WHICH constitution was confirmed (None when unticked), so a later change of the
             # dropdown leaves a stale confirmation that validate_step rejects.
             "constitution_confirmed": (form.get("sw-society-constitution")
                                        if form.get("sw-society-constitution-confirm") else None),
             "gate_logic": form.get("sw-gate-logic"), "duty_hrs": form.get("sw-duty-hrs"),
             "logo": _uploaded(form, "logo"), "bg": _uploaded(form, "bg")}
    elif step_key == "administrator":
        v = {"stepup_secret": form.get("sw-qr-secret"), "stepup_confirm": form.get("sw-qr-secret-confirm")}
    elif step_key == "legal_regime":
        v = {"central_it_tan": form.get("sw-central-it-tan"), "central_tds": form.get("sw-central-tds"),
             "central_gst": form.get("sw-central-gst"), "central_rera": form.get("sw-central-rera"),
             "has_employees": form.get("sw-central-employees"),
             "has_security_agency": form.get("sw-central-security-agency")}
    elif step_key == "funds":
        v = {"apt_sinking": form.get("sw-apt-sinking"), "apt_repair": form.get("sw-apt-repair")}
    elif step_key == "tds":
        v = {"tan": form.get("sw-society-tan"), "effective_date": _iso(form.get("sw-tds-effective-date")),
             "rows": _tds_rows(form)}
    elif step_key == "gst":
        v = {"gstin": form.get("sw-society-gstin"), "cgst": form.get("sw-cgst"), "sgst": form.get("sw-sgst")}
    elif step_key == "apartment":
        v = {"apt_cost": form.get("sw-apt-cost"), "apt_budget": form.get("sw-apt-budget"),
             "apt_rate": form.get("sw-apt-rate"), "apt_amt": form.get("sw-apt-amt"),
             "apt_billing_basis": form.get("sw-apt-billing-basis"), "apt_due_day": form.get("sw-apt-due"),
             "apt_interest": form.get("sw-apt-interest")}
    elif step_key == "vendor":
        v = {"vendor_1day": form.get("sw-ven-1day"), "vendor_7day": form.get("sw-ven-7day"),
             "vendor_1mth": form.get("sw-ven-1mth")}
    elif step_key == "accounts":
        v = {"calc_start": _iso(form.get("sw-calc-start-date")) or str(_fy_start_date()),
             "pay_qr": _uploaded(form, "pay_qr"),
             "upi_vpa": (form.get("sw-upi-vpa") or "").strip(), "upi_payee": (form.get("sw-upi-payee") or "").strip()}
    elif step_key == "brought_forward":
        grid = form.get("sw-bf-arrears-grid") or []
        receivables = [r for r in grid if str(r.get("flat_number") or "").strip()]
        v = {"fy": form.get("sw-bf-fy"), "as_on_date": _iso(form.get("sw-bf-as-on")),
             "history_to_date": _iso(form.get("sw-hist-to-date")),
             "confirm_move_calc_start": bool(form.get("sw-hist-confirm")),
             "rows": _bf_rows(form), "receivables": receivables}
    return v


def _rail_item_classes(statuses, current):
    classes = []
    for i, cat in enumerate(CATEGORIES):
        st = _status_of(statuses, cat)
        cls = ["onb-rail-item", st]
        if i == current:
            cls.append("current")
        classes.append(" ".join(cls))
    return classes


def _rail_item_styles(statuses, current):
    """Inline style per rail box. Layout and colour come from onboarding.css (chevron strip); only the cursor varies."""
    return [{"cursor": "default" if _status_of(statuses, cat) == "skipped" else "pointer"} for cat in CATEGORIES]


def _step_styles(current):
    return [{"display": "block" if i == current else "none"} for i in range(NCAT)]

def _finalize_style(n):
    return {"fontSize": "12px", "display": "inline-block" if n == LAST else "none"}


def _nav_outputs(n, statuses, error=""):
    """One tuple per wizard_nav output, in declaration order (9 values)."""
    return (n, n, _step_styles(n), _rail_item_classes(statuses, n),
            _rail_item_styles(statuses, n), (n == 0), (n == LAST), _finalize_style(n), error)


def _frontier(statuses):
    """First step that is not done/skipped; None if all done/skipped."""
    for i, cat in enumerate(CATEGORIES):
        st = _status_of(statuses, cat)
        if st not in ("done", "skipped"):
            return i
    return None


def register_onboarding_wizard_callbacks(app):
    _register_xlsx_callbacks(app)
    # ── Intake 4: statement template download + file statements (Brought Forward) ─────
    @app.callback(
        Output("sw-bf-tpl-dl", "data"),
        Input("sw-bf-tpl", "n_clicks"),
        State("onb-setup-step", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def sw_bf_template(n, step):
        s = _session()
        if not n or not s or not s[0]:
            return no_update
        try:
            idx = int(step or 0)
        except (TypeError, ValueError):
            return no_update
        if CATEGORIES[idx] != "Brought Forward":
            return no_update
        draft = ob.load_draft(s[0])
        bf = draft.get("brought_forward") or {}
        fy = bf.get("fy") or fy_start_year()
        as_on = bf.get("as_on_date")
        return dcc.send_bytes(build_bf_statement_template(pi.eligible_accounts(), fy, as_on),
                              f"Statement {fy}.xlsx")

    @app.callback(
        Output("sw-bf-status", "children"),
        Output("sw-bf-files", "children"),
        Output(f"{P}-body", "children", allow_duplicate=True),
        Output(f"{P}-marker", "data", allow_duplicate=True),
        Input("sw-bf-file", "n_clicks"),
        State("sw-bf-xlsx", "contents"), State("sw-bf-xlsx", "filename"),
        State("sw-bf-pdf", "contents"), State("sw-bf-pdf", "filename"),
        prevent_initial_call=True,
    )
    @require_session
    def sw_bf_file(n, xlsx_c, xlsx_n, pdf_c, pdf_n):
        s = _session()
        if not n or not s or not s[0]:
            return no_update, no_update, no_update, no_update
        sid, uid, role = s
        if role != "admin":
            return _alert("Only the administrator can file brought-forward statements.", False), no_update, no_update, no_update
        xlsx, pdf = _decode(xlsx_c), _decode(pdf_c)
        if not xlsx or not pdf:
            return _alert("Choose both the filled statement template (.xlsx) and the signed statement (.pdf).", False), no_update, no_update, no_update
        try:
            msg = pi.apply_balances(sid, uid, xlsx_n or "", xlsx, pdf_n or "", pdf)
        except ob.OnboardingError as exc:
            return _alert(str(exc), False), no_update, no_update, no_update
        body, mk = op.hub_body(role, sid, uid), op.marker(sid)
        return _alert(msg, True), f"Template: {xlsx_n or 'not chosen'}    Statement: {pdf_n or 'not chosen'}", body, mk

    # ── Brought Forward rollup: group totals + three controls (read-only, no DB write) ─────
    @app.callback(
        Output({"type": "sw-bf-total", "node": ALL}, "children"),
        Output("sw-bf-side-total-cr", "children"),
        Output("sw-bf-side-total-dr", "children"),
        Output("sw-bf-controls", "children"),
        Input({"type": "sw-bf-amt", "acc_id": ALL}, "value"),
        Input("sw-bf-arrears-grid", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def sw_bf_rollup(amt_values, arrears_data):
        s = _session()
        if not s or not s[0]:
            return no_update, no_update, no_update, no_update
        sid, uid, role = s
        amounts = {}
        # ctx.inputs_list[0] is a list of {"id": {...}, "property": "value", "value": ...} dicts, one per
        # pattern-matched input (not (id, value) pairs). Guard against an empty list (defensive;
        # Dash normally populates it when the callback fires).
        inputs0 = ctx.inputs_list[0] if ctx.inputs_list else []
        for item in (inputs0 or []):
            iid, val = item.get("id"), item.get("value")
            if iid is None or val in (None, ""):
                continue
            aid = iid.get("acc_id") if isinstance(iid, dict) else None
            if aid is None:
                continue
            try:
                amounts[int(aid)] = Decimal(str(val))
            except (ValueError, ArithmeticError, InvalidOperation, TypeError):
                continue
        from app.services import bf_layout as bl
        cr_nodes = bl.side_nodes("Cr", lambda acc_id: False)
        dr_nodes = bl.side_nodes("Dr", lambda acc_id: False)
        cr = bl.roll_up(cr_nodes, amounts, "Cr")
        dr = bl.roll_up(dr_nodes, amounts, "Dr")

        # Group totals keyed by node key (never by position). Match them to the rendered
        # ``sw-bf-total`` outputs through ctx.outputs_list so a total always lands on the
        # heading that owns it, whatever the render order.
        by_key = {}
        for totals, side_nodes_list in ((cr, cr_nodes), (dr, dr_nodes)):
            for node in _group_nodes(side_nodes_list):
                by_key[node["key"]] = totals.get(node["key"], Decimal(0))
        outputs = ctx.outputs_list[0] if ctx.outputs_list else []
        node_totals = [f"₹{by_key.get((o.get('id') or {}).get('node'), Decimal(0)):,.2f}" for o in outputs]

        # Same function used at first render, so the initial panel and every later update agree.
        controls = _bf_controls_panel(amounts, arrears_data, sid)
        return node_totals, f"₹{cr['_total']:,.2f}", f"₹{dr['_total']:,.2f}", controls

    # ── Arrears grid: "+ Add row" appends a blank row ──────────────────────────────────────
    @app.callback(
        Output("sw-bf-arrears-grid", "data"),
        Input("sw-bf-arrears-add", "n_clicks"),
        State("sw-bf-arrears-grid", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def sw_bf_arrears_add(n, data):
        s = _session()
        if not s or not s[0]:
            return no_update
        rows = list(data or [])
        rows.append({"flat_number": "", "amount": "", "overdue_days": "", "remarks": ""})
        return rows

    # ── Arrears grid: recompute the total on every edit / add / delete ─────────────────────
    @app.callback(
        Output("sw-bf-arrears-total", "children"),
        Input("sw-bf-arrears-grid", "data"),
    )
    @require_session
    def sw_bf_arrears_total(data):
        from app.services import pending_receivables as pr
        return f"₹{pr.total(list(data or [])):,.2f}"

    # ── Intake 5: pending receivables template download ────────────────────────────────────
    @app.callback(
        Output("sw-bf-pr-tpl-dl", "data"),
        Input("sw-bf-pr-tpl", "n_clicks"),
        prevent_initial_call=True,
    )
    @require_session
    def sw_bf_pr_tpl(n):
        s = _session()
        if not n or not s or not s[0]:
            return no_update
        sid, uid, role = s
        known = ob.known_flat_numbers(sid)
        draft = ob.load_draft(sid)
        bf = draft.get("brought_forward") or {}
        fy = bf.get("fy") or fy_start_year()
        as_on = bf.get("as_on_date")
        return dcc.send_bytes(pi.pr.build_template(known_flats=known, fy=fy, as_on=as_on),
                              f"Apt-Arrears {fy}.xlsx")

    # ── Intake 5: pending receivables file upload ──────────────────────────────────────────
    @app.callback(
        Output("sw-bf-pr-status", "children"),
        Output("sw-bf-pr-files", "children"),
        Output(f"{P}-body", "children", allow_duplicate=True),
        Output(f"{P}-marker", "data", allow_duplicate=True),
        Input("sw-bf-pr-file", "n_clicks"),
        State("sw-bf-pr-xlsx", "contents"), State("sw-bf-pr-xlsx", "filename"),
        State("sw-bf-pr-pdf", "contents"), State("sw-bf-pr-pdf", "filename"),
        prevent_initial_call=True,
    )
    @require_session
    def sw_bf_pr_file(n, xlsx_c, xlsx_n, pdf_c, pdf_n):
        s = _session()
        if not n or not s or not s[0]:
            return no_update, no_update, no_update, no_update
        sid, uid, role = s
        if role != "admin":
            return _alert("Only the administrator can file pending receivables.", False), no_update, no_update, no_update
        xlsx, pdf = _decode(xlsx_c), _decode(pdf_c)
        if not xlsx or not pdf:
            return _alert("Choose both the filled Pending Receivables.xlsx and the signed arrears statement (.pdf).", False), no_update, no_update, no_update
        try:
            msg = pi.apply_pending_receivables(sid, uid, xlsx_n or "", xlsx, pdf_n or "", pdf)
        except ob.OnboardingError as exc:
            return _alert(str(exc), False), no_update, no_update, no_update
        body, mk = op.hub_body(role, sid, uid), op.marker(sid)
        return _alert(msg, True), f"Workbook: {xlsx_n or 'not chosen'}    Statement: {pdf_n or 'not chosen'}", body, mk

    # ── Historical Import (Historical Upload.md): template, staging, review grid ──────────
    def _hist_grid_rows(sid):
        from app.services import history_import_service as hist
        rows = []
        for r in hist.list_lines(sid):
            if r.get("batch_status") in ("superseded", "rejected"):
                continue
            rows.append({
                "id": r["id"],
                "txn_date": str(r["txn_date"])[:10],
                "description": r.get("description") or "",
                "debit": float(r["debit"]) if r.get("debit") is not None else None,
                "credit": float(r["credit"]) if r.get("credit") is not None else None,
                "counter_acc_id": r.get("counter_acc_id"),
                "review_status": r.get("review_status"),
                "entry_type": r.get("entry_type"),
                "entity_ref": r.get("entity_ref") or "",
                "source": r.get("source"),
            })
        return rows

    def _hist_summary_html(sid):
        """Per-account coverage bar and tie-out figures (same numbers the Annex C controls use)."""
        from app.services import history_import_service as hist
        calc, bf_on, draft_ctl = hist.gap_dates(sid)
        control = draft_ctl or bf_on
        try:
            from app.services import onboarding_service as _ob
            bf_rows = ((_ob.load_draft(sid).get("brought_forward") or {}).get("rows")) or []
            summary = hist.panel_summary(sid, calc, control, bf_rows)
        except Exception:  # noqa: BLE001 - the panel must still render if the summary cannot be computed
            return None
        if not summary:
            return None

        def _amt(v):
            return "-" if v is None else f"{v:,.2f}"
        rows = []
        for a in summary["accounts"]:
            ok = a["passed"] and a["coverage_pct"] >= 100
            rows.append(html.Tr([
                html.Td(f"#{a['acc_id']}"),
                html.Td(dbc.Progress(value=a["coverage_pct"], label=f"{a['coverage_pct']}%", style={"minWidth": "110px"},
                                     color="success" if a["coverage_pct"] >= 100 else "warning")),
                html.Td(_amt(a["opening"]), className="text-end"),
                html.Td(_amt(a["movements"]), className="text-end"),
                html.Td(_amt(a["closing"]), className="text-end"),
                html.Td(_amt(a["difference"]), className="text-end " + ("text-success" if ok else "text-danger")),
            ]))
        table = dbc.Table([html.Thead(html.Tr([html.Th(h) for h in
                          ("Account", "Coverage", "Opening", "Movements", "Statement closing", "Difference")])),
                           html.Tbody(rows)], size="sm", bordered=True, className="mb-1")
        notes = []
        if summary["gaps"]:
            notes.append(html.Div([html.Div(g) for g in summary["gaps"][:4]], className="text-danger"))
        if summary["unreviewed"]:
            notes.append(html.Div(f"{summary['unreviewed']} line(s) still need review or a counter account.",
                                  className="text-danger"))
        if summary["ok"]:
            notes.append(html.Div("Coverage, review and tie-out all pass; this step will not block sealing.",
                                  className="text-success"))
        return html.Div([html.Strong("Tie-out summary"), table, *notes], className="mt-2")

    def _hist_batches_html(sid):
        from app.services import history_import_service as hist
        batches = hist.list_batches(sid)
        if not batches:
            return html.Small("No historical batches staged yet.", className="text-muted")
        lines = []
        for b in batches:
            lines.append(html.Div(
                f"Account #{b['bank_acc_id']} ({b['source']}) {str(b['period_from'])[:10]}.."
                f"{str(b['period_to'])[:10]} — {b['row_count']} line(s), {b['status']}",
                className="text-danger" if b["status"] in ("superseded", "rejected") else ""))
        summary = _hist_summary_html(sid)
        if summary is not None:
            lines.append(summary)
        return html.Div(lines)

    def _hist_rule_html(sid, bf_as_on_val, control_val):
        from app.services import history_import_service as hist
        calc, bf_on, draft_ctl = hist.gap_dates(sid)
        control = hist._iso_day(control_val) or draft_ctl or hist._iso_day(bf_as_on_val) or bf_on
        rule = hist.date_rule(calc, hist._iso_day(bf_as_on_val) or bf_on, control)
        if not rule["required"]:
            return _alert("No historical gap: with these dates no Historical Import is needed; "
                          "opening balances alone are carried forward.", True)
        return _alert(
            f"Historical period required: transactions from {rule['calc_start_date']} to "
            f"{rule['control_date']} (exclusive) must be staged and tied out before the annexes "
            "can be sealed. Opening balances are taken as at the calculation start date.", False)

    @app.callback(
        Output("sw-hist-tpl-dl", "data"),
        Input("sw-hist-tpl", "n_clicks"),
        State("sw-hist-bank-acc", "value"),
        State("sw-hist-to-date", "date"),
        State("sw-bf-as-on", "date"),
        prevent_initial_call=True,
    )
    @require_session
    def sw_hist_template(n, bank_acc_val, hist_to, bf_as_on):
        from app.services import history_import_service as hist
        from app.services.xlsx_templates import build_history_statement_template
        from database.db_manager import db as _db
        s = _session()
        if not n or not s or not s[0]:
            return no_update
        sid = s[0]
        try:
            bank_acc_id = int(bank_acc_val) if bank_acc_val else None
        except (TypeError, ValueError):
            return no_update
        accounts = _db._execute(
            "SELECT id, name, drcr_account, tab_name, is_active FROM accounts WHERE society_id=%s ORDER BY id",
            (sid,), fetch_all=True) or []
        cash_acc = next((a for a in accounts if a.get("tab_name") == "CiH"), None)
        calc, _bf_on, draft_ctl = hist.gap_dates(sid)
        control = hist._iso_day(hist_to) or draft_ctl or hist._iso_day(bf_as_on)
        from datetime import timedelta as _td
        period_to = (control - _td(days=1)).isoformat() if control else None
        opening = None
        draft = ob.load_draft(sid)
        for r in (draft.get("brought_forward") or {}).get("rows") or []:
            if r.get("acc_id") == bank_acc_id:
                opening = float(Decimal(str(r.get("bf_amount") or 0)))
                break
        return dcc.send_bytes(
            build_history_statement_template(
                accounts, bank_acc_id=bank_acc_id,
                period_from=calc.isoformat() if calc else None, period_to=period_to,
                opening_balance=opening, cash_acc_id=cash_acc["id"] if cash_acc else None),
            "Historical Statement.xlsx")

    @app.callback(
        Output("sw-hist-status", "children"),
        Output("sw-hist-files", "children"),
        Output("sw-hist-batches", "children"),
        Output("sw-hist-grid", "data"),
        Output("sw-hist-errors", "data"),
        Output(f"{P}-body", "children", allow_duplicate=True),
        Output(f"{P}-marker", "data", allow_duplicate=True),
        Input("sw-hist-file", "n_clicks"),
        State("sw-hist-xlsx", "contents"), State("sw-hist-xlsx", "filename"),
        State("sw-hist-pdf", "contents"), State("sw-hist-pdf", "filename"),
        State("sw-hist-to-date", "date"),
        prevent_initial_call=True,
    )
    @require_session
    def sw_hist_file(n, xlsx_c, xlsx_n, pdf_c, pdf_n, hist_to):
        from app.services import history_import_service as hist
        s = _session()
        if not n or not s or not s[0]:
            return (no_update,) * 7
        sid, uid, role = s
        if role != "admin":
            return _alert("Only the administrator can stage historical statements.", False), no_update, no_update, no_update, no_update, no_update, no_update
        xlsx, pdf = _decode(xlsx_c), _decode(pdf_c)
        if not xlsx or not pdf:
            return _alert("Choose both the filled Historical Statement (.xlsx) and the signed bank statement (.pdf).", False), no_update, no_update, no_update, [], no_update, no_update
        try:
            msg = hist.stage_upload(sid, uid, xlsx_n or "", xlsx, pdf_n or "", pdf,
                                    control_date=hist._iso_day(hist_to))
        except ob.OnboardingError as exc:
            text = str(exc)
            errs = [ln.lstrip("- ").strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("The workbook was rejected")]
            body, mk = op.hub_body(role, sid, uid), op.marker(sid)
            return _alert(text, False), f"Workbook: {xlsx_n or 'not chosen'}", _hist_batches_html(sid), _hist_grid_rows(sid), errs or [text], body, mk
        body, mk = op.hub_body(role, sid, uid), op.marker(sid)
        return (_alert(msg, True), f"Workbook: {xlsx_n or 'not chosen'}    Statement: {pdf_n or 'not chosen'}",
                _hist_batches_html(sid), _hist_grid_rows(sid), [], body, mk)

    @app.callback(
        Output("sw-hist-rule", "children"),
        Output("sw-hist-batches", "children", allow_duplicate=True),
        Output("sw-hist-grid", "data", allow_duplicate=True),
        Input("sw-bf-as-on", "date"),
        Input("sw-hist-to-date", "date"),
        # runs once on load (the rule text must appear); the two allow_duplicate outputs share their targets with other callbacks
        prevent_initial_call="initial_duplicate",
    )
    @require_session
    def sw_hist_refresh(bf_as_on, hist_to):
        s = _session()
        if not s or not s[0]:
            return no_update, no_update, no_update
        sid = s[0]
        try:
            return _hist_rule_html(sid, bf_as_on, hist_to), _hist_batches_html(sid), _hist_grid_rows(sid)
        except Exception:  # noqa: BLE001 - staging tables may not exist on an unmigrated database
            return no_update, no_update, no_update

    @app.callback(
        Output("sw-hist-status", "children", allow_duplicate=True),
        Output("sw-hist-grid", "data", allow_duplicate=True),
        Output("sw-hist-batches", "children", allow_duplicate=True),
        Input("sw-hist-assign", "n_clicks"),
        Input("sw-hist-accept", "n_clicks"),
        Input("sw-hist-reject", "n_clicks"),
        State("sw-hist-grid", "data"),
        State("sw-hist-grid", "selected_rows"),
        prevent_initial_call=True,
    )
    @require_session
    def sw_hist_review(n_assign, n_accept, n_reject, grid_data, selected):
        from app.services import history_import_service as hist
        s = _session()
        if not s or not s[0]:
            return no_update, no_update, no_update
        sid, uid, role = s
        if role != "admin":
            return _alert("Only the administrator can review historical lines.", False), no_update, no_update
        trig = ctx.triggered_id
        selected = set(selected or [])
        rows = list(grid_data or [])
        try:
            if trig == "sw-hist-assign":
                updates = [{"id": r["id"], "action": "assign", "counter_acc_id": r.get("counter_acc_id")}
                           for r in rows if r.get("counter_acc_id") not in (None, "")
                           and r.get("review_status") not in ("rejected", "assigned", "accepted", "auto_matched")]
                done = hist.review_lines(sid, uid, updates)
                msg = f"Saved counter accounts for {done} line(s)."
            elif trig == "sw-hist-accept":
                updates = [{"id": rows[i]["id"], "action": "accept",
                            "counter_acc_id": rows[i].get("counter_acc_id")}
                           for i in sorted(selected) if 0 <= i < len(rows)]
                done = hist.review_lines(sid, uid, updates)
                msg = f"Accepted {done} line(s) after review."
            elif trig == "sw-hist-reject":
                updates = [{"id": rows[i]["id"], "action": "reject"}
                           for i in sorted(selected) if 0 <= i < len(rows)]
                done = hist.review_lines(sid, uid, updates)
                msg = f"Rejected {done} line(s); they will not post."
            else:
                return no_update, no_update, no_update
        except ob.OnboardingError as exc:
            return _alert(str(exc), False), _hist_grid_rows(sid), _hist_batches_html(sid)
        return _alert(msg, True), _hist_grid_rows(sid), _hist_batches_html(sid)

    @app.callback(
        Output("sw-hist-err-dl", "data"),
        Input("sw-hist-err", "n_clicks"),
        State("sw-hist-errors", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def sw_hist_err_dl(n, errors):
        from app.services import history_import_service as hist
        if not n:
            return no_update
        return dcc.send_bytes(hist.error_report_bytes(list(errors or [])), "Historical Errors.xlsx")

    # ── nav + per-step save ──────────────────────────────────────────────────────
    _rail_inputs = [Input({"type": "onb-rail", "key": cat}, "n_clicks") for cat in CATEGORIES]

    @app.callback(
        Output("onb-setup-step", "data", allow_duplicate=True),
        Output("onb-wizard-step", "data", allow_duplicate=True),
        Output({"type": "onb-step", "key": ALL}, "style", allow_duplicate=True),
        Output({"type": "onb-rail", "key": ALL}, "className", allow_duplicate=True),
        Output({"type": "onb-rail", "key": ALL}, "style", allow_duplicate=True),
        Output("onb-btn-prev", "disabled", allow_duplicate=True),
        Output("onb-btn-next", "disabled", allow_duplicate=True),
        Output("onb-btn-finalize", "style", allow_duplicate=True),
        Output("onb-setup-error", "children", allow_duplicate=True),
        *_rail_inputs,
        Input("onb-btn-prev", "n_clicks"),
        Input("onb-btn-next", "n_clicks"),
        State("onb-setup-step", "data"),
        State("onb-wizard-step", "data"),
        # every wizard field, so the step being left can be saved (fixes F2 data-key mismatch)
        State("sw-society-address", "value"), State("sw-society-email", "value"), State("sw-society-phone", "value"),
        State("sw-society-state", "value"), State("sw-society-constitution", "value"),
        State("sw-society-constitution-confirm", "value"),
        State("sw-gate-logic", "value"), State("sw-duty-hrs", "value"),
        State("sw-qr-secret", "value"),
        State("sw-central-it-tan", "value"), State("sw-central-tds", "value"),
        State("sw-central-gst", "value"), State("sw-central-rera", "value"),
        State("sw-apt-cost", "value"), State("sw-apt-budget", "value"), State("sw-apt-rate", "value"),
        State("sw-apt-amt", "value"), State("sw-apt-billing-basis", "value"), State("sw-apt-due", "value"),
        State("sw-apt-interest", "value"), State("sw-apt-sinking", "value"), State("sw-apt-repair", "value"),
        State("sw-society-tan", "value"), State("sw-tds-effective-date", "date"),   # DatePickerSingle holds `date`, not `value`
        State("sw-society-gstin", "value"), State("sw-cgst", "value"), State("sw-sgst", "value"),
        State("sw-ven-1day", "value"), State("sw-ven-7day", "value"), State("sw-ven-1mth", "value"),
        State("sw-calc-start-date", "date"), State("sw-bf-fy", "value"), State("sw-bf-as-on", "date"),
        State("sw-upi-vpa", "value"), State("sw-upi-payee", "value"),
        State("sw-hist-to-date", "date"), State("sw-hist-confirm", "value"),
        State("sw-qr-secret-confirm", "value"),
        State("sw-central-employees", "value"), State("sw-central-security-agency", "value"),
        State({"type": "tds-section", "index": ALL}, "value"), State({"type": "tds-discriminator", "index": ALL}, "value"),
        State({"type": "tds-nature", "index": ALL}, "value"), State({"type": "tds-rate", "index": ALL}, "value"),
        State({"type": "tds-rate-no-pan", "index": ALL}, "value"), State({"type": "tds-single-bill", "index": ALL}, "value"),
        State({"type": "tds-agg-bill", "index": ALL}, "value"),
        State("sw-tds-row-eff", "data"),
        State({"type": "sw-bf-amt", "acc_id": ALL}, "value"), State({"type": "sw-bf-remarks", "acc_id": ALL}, "value"),
        State("sw-bf-arrears-grid", "data"),
        # saved filenames of the logo / login background / payment QR uploads (hidden inputs, keyed by field)
        State({"type": "form-field-hidden", "entity": "society", "field": ALL}, "value"),
        prevent_initial_call=True,
    )
    @require_session
    def wizard_nav(*args):
        s = _session()
        if not ctx.triggered_id or not s:
            return (no_update,) * 9
        sid, uid, role = s
        if role != "admin" or not sid:
            statuses = ob.step_statuses(sid) if sid else {}
            return _nav_outputs(0, statuses, "Only the administrator can navigate setup.")
        trig = ctx.triggered_id
        # Dash invokes dependencies positionally: [rail clicks..., prev, next], then the two
        # States, then every field State.
        try:
            n = int(args[NCAT + 2] or 0)          # onb-setup-step State
        except (TypeError, ValueError):
            n = 0
        old_n = n
        form = _gather(ctx.states_list[2:])    # every wizard field State (skips the two step stores)

        leaving = old_n
        if trig == "onb-btn-prev":
            n = max(0, n - 1); leaving = old_n
        elif trig == "onb-btn-next":
            n = min(LAST, n + 1); leaving = old_n
        elif isinstance(trig, dict) and trig.get("type") == "onb-rail":
            key = trig.get("key")
            n = CATEGORIES.index(key) if key in CATEGORIES else old_n
            leaving = old_n
        else:
            statuses = ob.step_statuses(sid)
            return _nav_outputs(n, statuses)

        # Navigating to the same step: nothing to do.
        if n == old_n:
            statuses = ob.step_statuses(sid)
            return _nav_outputs(n, statuses)

        # Forward-jump guard: only up to the frontier (first not-done/skipped step).
        # Moving from the frontier step to the next step is allowed (the step is saved after).
        statuses = ob.step_statuses(sid)
        fr = _frontier(statuses)
        max_allowed = fr + 1 if old_n == fr else fr
        if n > old_n and fr is not None and n > max_allowed:
            return _nav_outputs(old_n, statuses,
                                f'Complete “{step_label(CATEGORIES[fr])}” first.')

        # Save the step being left (§4.2.1: Next saves; only fields of the step being left).
        step_key = _draft_key(CATEGORIES[leaving]) if 0 <= leaving < NCAT else None
        if step_key in (None, "review"):
            return _nav_outputs(n, ob.step_statuses(sid))
        res = ob.save_step(sid, uid, step_key, _to_step_values(step_key, form),
                           cleared=_cleared_step_keys(step_key, form))
        if not res["ok"] and n > leaving:
            # Next / forward jump: stay on the failing step and show the errors.
            # Previous / backward jump saves silently; the status simply stays "todo" (§4.2.2).
            return _nav_outputs(leaving, ob.step_statuses(sid), "; ".join(res["errors"]))

        # Re-read statuses after save (done + dependents marked needs_review).
        statuses = ob.step_statuses(sid)
        return _nav_outputs(n, statuses)

    # ── clear step-up passwords when the Administrator step is (re)opened ─────
    @app.callback(
        Output("sw-qr-secret", "value", allow_duplicate=True),
        Output("sw-qr-secret-confirm", "value", allow_duplicate=True),
        Input("onb-setup-step", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def clear_admin_passwords(step):
        s = _session()
        if not s or not s[0]:
            return no_update, no_update
        try:
            idx = int(step or 0)
        except (TypeError, ValueError):
            return no_update, no_update
        if 0 <= idx < NCAT and CATEGORIES[idx] == "Administrator":
            return None, None
        return no_update, no_update

    # ── finalize (Review → "Save & continue to Agreement", item 3) ──────────────
    @app.callback(
        Output("onb-finalize-modal", "is_open", allow_duplicate=True),
        Output("onb-finalize-error", "children", allow_duplicate=True),
        Input("onb-btn-finalize", "n_clicks"),
        Input("onb-finalize-cancel", "n_clicks"),
        State("onb-finalize-modal", "is_open"),
        prevent_initial_call=True,
    )
    @require_session
    def wizard_finalize_toggle(n_open, n_cancel, is_open):
        if not ctx.triggered_id:
            return no_update, no_update
        if ctx.triggered_id == "onb-finalize-cancel":
            return False, ""
        return True, ""

    @app.callback(
        Output(f"{P}-toast", "children", allow_duplicate=True),
        Output(f"{P}-body", "children", allow_duplicate=True),
        Output(f"{P}-marker", "data", allow_duplicate=True),
        Output("onb-finalize-modal", "is_open", allow_duplicate=True),
        Output("onb-finalize-error", "children", allow_duplicate=True),
        Output("onb-view", "data", allow_duplicate=True),
        Input("onb-finalize-confirm", "n_clicks"),
        State("onb-finalize-password", "value"),
        State("op-token-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def wizard_finalize(n_clicks, password, op_token=None):
        s = _session()
        if not n_clicks or not s or s[2] != "admin" or not s[0]:
            return no_update, no_update, no_update, no_update, no_update, no_update
        sid, uid, role = s
        if not (password or "").strip():
            return (no_update, no_update, no_update, no_update,
                    _alert("Enter your admin password to finalize.", False), no_update)
        from app.services import op_progress
        with op_progress.begin(op_token, "setup_finalize", "Saving the Setup Wizard", steps_total=4, society_id=sid) as trk:
            try:
                trk.step(1, "Checking your password and saving every step")
                msg = ob.finalize_draft(sid, uid, password or "")
            except ob.OnboardingError as exc:
                # Keep the modal open and say why inline, so a mistyped password is a retry, not a restart.
                trk.fail("Not saved")
                return _alert(str(exc), False), no_update, no_update, no_update, str(exc), no_update
            trk.step(2, "Preparing Annexes A to E from what you entered")
            try:                                   # regenerate Annexes A-D from the draft just saved, so Annex C is never a stale snapshot
                ob.build_annexes(sid, uid)
            except ob.OnboardingError:
                pass
            trk.step(3, "Opening the onboarding hub")
            body, mk = op.hub_body(role, sid, uid), op.marker(sid)
            return _alert(msg), body, mk, False, "", "current"

    # ── item 10/11 removed: receivables & reconciliation merged into per-account ledger rows in §4 ────

    # ── Legal Regime Selection: "Your Legal Regime" card + Legal Hierarchy table (item 7) ──────────────────

    # ── Legal Regime Selection: "Your Legal Regime" card + Legal Hierarchy table (item 7) ──────────────────
    # Re-rendered when a Yes/No answer changes AND when State / Constitution change on Society Details (they are only
    # saved on Next, so without these inputs the card and the table stayed on the society's previously saved regime).
    # The initial render is done by render_category_content, hence prevent_initial_call.
    @app.callback(
        Output("sw-legal-regime-live", "children"),
        Output("sw-legal-hierarchy-body", "children"),
        Output("toast-store", "data", allow_duplicate=True),
        Input("sw-central-it-tan", "value"),
        Input("sw-central-tds", "value"),
        Input("sw-central-gst", "value"),
        Input("sw-central-rera", "value"),
        Input("sw-central-employees", "value"),
        Input("sw-central-security-agency", "value"),
        Input("sw-society-state", "value"),
        Input("sw-society-constitution", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def legal_regime_refresh(it_tan, tds, gst, rera, employees, security, state, constitution):
        s = _session()
        if not s or not s[0]:
            return no_update, no_update, no_update
        sid, _uid, _role = s
        answers = {"central_it_tan": bool(it_tan), "central_tds": bool(tds),
                   "central_gst": bool(gst), "central_rera": bool(rera),
                   "has_employees": bool(employees), "has_security_agency": bool(security)}
        rows, info = legal_hierarchy_rows(sid, state, answers, constitution)
        # Catalogue missing: the table body already shows the error; also raise a toast (there is no default list).
        toast = {"type": "error", "message": info["error"]} if info.get("error") else no_update
        return legal_regime_live(sid, state, constitution), rows, toast

    # Changing the Constitution dropdown drops the tick: the admin must confirm the NEW value, never one they only
    # ticked for the previous value.
    @app.callback(
        Output("sw-society-constitution-confirm", "value"),
        Input("sw-society-constitution", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def reset_constitution_confirm(_constitution):
        return False

    # ── bye-law choice live-save (item 8) ──────────────────────────────────────
    @app.callback(
        Output({"type": "sw-bl-msg", "clause": ALL}, "children"),
        Input({"type": "sw-bl-choice", "clause": ALL}, "value"),
        Input({"type": "sw-bl-var", "clause": ALL}, "value"),
        State({"type": "sw-bl-choice", "clause": ALL}, "value"),
        State({"type": "sw-bl-var", "clause": ALL}, "value"),
        prevent_initial_call=True,
    )
    @require_session
    def wizard_save_bye_law(choices, variations, _c, _v):
        s = _session()
        if not s or not s[0]:
            return no_update
        sid, uid, role = s
        trig = ctx.triggered_id
        if not isinstance(trig, dict):
            return no_update
        clause_id = trig.get("clause")
        idx = None
        # These callbacks declare only Inputs, so the matched components are in ctx.inputs_list (states_list is empty).
        _matched = (ctx.inputs_list[0] or []) if len(ctx.inputs_list) > 0 else []
        for i, item in enumerate(_matched):
            iid = item.get("id")
            if isinstance(iid, dict) and iid.get("clause") == clause_id:
                idx = i
                break
        choice = choices[idx] if idx is not None and idx < len(choices) else None
        variation = variations[idx] if idx is not None and idx < len(variations) else None
        try:
            ok, msg = rra.record_wizard_adoption(uid, role, sid, sid, clause_id, choice, variation)
        except Exception as exc:                                      # noqa: BLE001
            ok, msg = False, str(exc)
        msgs = [no_update] * len(_matched)
        if idx is not None and idx < len(msgs):
            msgs[idx] = html.Small(msg, className="text-" + ("success" if ok else "danger"))
        return msgs

    # ── policy choice live-save (item 8) ───────────────────────────────────────
    @app.callback(
        Output({"type": "sw-pol-msg", "key": ALL}, "children"),
        Input({"type": "sw-pol-choice", "key": ALL}, "value"),
        State({"type": "sw-pol-choice", "key": ALL}, "value"),
        prevent_initial_call=True,
    )
    @require_session
    def wizard_save_policy(values, _vals):
        s = _session()
        if not s or not s[0]:
            return no_update
        sid, uid, role = s
        trig = ctx.triggered_id
        if not isinstance(trig, dict):
            return no_update
        key = trig.get("key")
        idx = None
        # Input-only callback: the matched components are in ctx.inputs_list (states_list is empty).
        _matched = (ctx.inputs_list[0] or []) if len(ctx.inputs_list) > 0 else []
        for i, item in enumerate(_matched):
            iid = item.get("id")
            if isinstance(iid, dict) and iid.get("key") == key:
                idx = i
                break
        value = values[idx] if idx is not None and idx < len(values) else None
        try:
            ok, msg = rra.record_wizard_policy(uid, role, sid, sid, key, value or "")
        except Exception as exc:                                      # noqa: BLE001
            ok, msg = False, str(exc)
        msgs = [no_update] * len(_matched)
        if idx is not None and idx < len(msgs):
            msgs[idx] = html.Small(msg, className="text-" + ("success" if ok else "danger"))
        return msgs

    # ── review from draft (item 12) ─────────────────────────────────────────────
    @app.callback(
        Output("onb-review-container", "children"),
        Output("onb-btn-finalize", "disabled"),
        Input("onb-wizard-step", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def wizard_render_review(step):
        s = _session()
        if not s or not s[0]:
            return no_update, no_update
        sid, _uid, _role = s
        # step is the index into CATEGORIES; Review is the last one.
        try:
            step_idx = int(step) if step is not None else None
        except (TypeError, ValueError):
            step_idx = None
        if step_idx is None or step_idx != NCAT - 1:
            return no_update, no_update
        draft = ob.load_draft(sid)
        try:
            blocked = any(v for v in (ob.validate_all(draft, sid) or {}).values())
        except Exception:                                                  # noqa: BLE001
            blocked = True
        return render_review(draft, sid), blocked

    # ── Acts & Rules side panel (item 1.4) ──────────────────────────────────────
    @app.callback(
        Output("onb-rules-canvas", "is_open"),
        Output("onb-rules-canvas", "title"),
        Output("onb-rules-body", "children"),
        Input("onb-btn-rules", "n_clicks"),
        Input("onb-wizard-step", "data"),
        State("onb-rules-canvas", "is_open"),
        State("sw-society-state", "value"),
        State("sw-society-constitution", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def wizard_rules_panel(n_rules, step, is_open, picked_state, picked_constitution):
        """The button opens the panel for the current step; moving between steps refreshes it only while it is open."""
        from app.dash_apps.pages.setup_wizard import build_rules_panel, rules_subtitle
        s = _session()
        if not s or not s[0]:
            return no_update, no_update, no_update
        sid = s[0]
        opened_now = ctx.triggered_id == "onb-btn-rules"
        if not opened_now and not is_open:
            return no_update, no_update, no_update
        try:
            idx = max(0, min(int(step or 0), NCAT - 1))
        except (TypeError, ValueError):
            idx = 0
        cat = CATEGORIES[idx]
        state = (picked_state or "").strip() or None      # a State picked on Society Details but not yet saved
        const = (picked_constitution or "").strip() or None
        title = rules_subtitle(step_label(cat), sid, state, const)
        return (True if opened_now else no_update), title, build_rules_panel(cat, sid, state, const)



# ── items 6 and 9: TDS-rate and Brought-Forward xlsx template / upload ─────────────────
import re as _re
from decimal import Decimal as _D
from decimal import InvalidOperation as _IO

_TAN_RE = _re.compile(r"^[A-Z]{4}[0-9]{5}[A-Z]$")


def _dec(v, lo=None, hi=None):
    """Parse an xlsx cell to a 2-dp Decimal, or None when blank. Raises ValueError when invalid."""
    if v is None or str(v).strip() == "":
        return None
    try:
        d = _D(str(v).strip()).quantize(_D("0.01"))
    except (_IO, ValueError):
        raise ValueError("not a number")
    if lo is not None and d < lo:
        raise ValueError(f"must be >= {lo}")
    if hi is not None and d > hi:
        raise ValueError(f"must be <= {hi}")
    return d


def _msg(text, color):
    return dbc.Alert(text, color=color, className="py-2 mb-2", style={"fontSize": "12.5px"})


def _register_xlsx_callbacks(app):
    # TDS template download ---------------------------------------------------------
    @app.callback(
        Output("onb-tds-download", "data"),
        Input("onb-tds-template", "n_clicks"),
        State({"type": "tds-section", "index": ALL}, "value"),
        State({"type": "tds-discriminator", "index": ALL}, "value"),
        State({"type": "tds-nature", "index": ALL}, "value"),
        prevent_initial_call=True,
    )
    @require_session
    def tds_template(n, sections, discs, natures):
        if not n:
            return no_update
        from database.seed import tds_wizard_rows
        seed = {(r[0], r[1] or ""): r for r in tds_wizard_rows()}
        rows = []
        for i, sec in enumerate(sections or []):
            disc = (discs[i] if i < len(discs or []) else "") or ""
            r = seed.get((sec, disc))
            rows.append({
                "section": sec, "discriminator": disc,
                "section_2025": (r[9] if r and len(r) > 9 else "") or "",
                "reference_rate": (r[3] if r else "") if r else "",      # hint only, never copied into rate
                "nature_of_income": (natures[i] if i < len(natures or []) else None) or (r[2] if r else ""),
            })
        return dcc.send_bytes(build_tds_template(rows), "tds_rates_template.xlsx")

    # TDS upload -> preview (nothing is applied yet) ---------------------------------
    @app.callback(
        Output("onb-tds-preview", "children"),
        Output("onb-tds-pending", "data"),
        Output("onb-tds-apply", "disabled"),
        Input("onb-tds-upload", "contents"),
        State("onb-tds-upload", "filename"),
        State({"type": "tds-section", "index": ALL}, "value"),
        State({"type": "tds-discriminator", "index": ALL}, "value"),
        prevent_initial_call=True,
    )
    @require_session
    def tds_upload(contents, filename, sections, discs):
        if not contents:
            return no_update, no_update, no_update
        res = parse_upload(contents, filename, "TDS Rates", ["section", "discriminator"], max_rows=200)
        errors = list(res.errors)
        if errors and not res.rows:
            return _msg("; ".join(errors), "danger"), None, True
        onscreen = {(sections[i], (discs[i] or "")): i for i in range(len(sections or []))}
        seen, matched, blank = set(), {}, 0
        for n, rec in enumerate(res.rows, start=2):
            key = (str(rec.get("section") or "").strip(), str(rec.get("discriminator") or "").strip())
            if key in seen:
                errors.append(f"Row {n}: duplicate {key[0]} / {key[1] or '-'}.")
                continue
            seen.add(key)
            if key not in onscreen:
                errors.append(f"Row {n}: unknown section/discriminator {key[0]} / {key[1] or '-'}.")
                continue
            item = {"nature": rec.get("nature_of_income")}
            try:
                item["effective_start_date"] = _row_date(rec.get("effective_start_date"))
            except ValueError as exc:
                errors.append(f"Row {n}: effective_start_date {exc}.")
                continue
            try:
                for col, name, hi in (("rate", "rate", _D(100)), ("rate_no_pan", "rate_no_pan", _D(100)),
                                      ("single_bill_threshold", "single", None),
                                      ("annual_aggregate_threshold", "agg", None)):
                    item[name] = _dec(rec.get(col), _D(0), hi)
            except ValueError as exc:
                errors.append(f"Row {n}: {col} {exc}.")
                continue
            if all(item[k] is None for k in ("rate", "rate_no_pan", "single", "agg")):
                blank += 1
            matched[onscreen[key]] = {k: (str(v) if isinstance(v, _D) else v) for k, v in item.items()}
        head = parse_upload(contents, filename, "Header", [])
        tan, eff = None, None
        if head.rows:
            tan = str(head.rows[0].get("tan") or "").strip().upper() or None
            eff = head.rows[0].get("effective_date")
            eff = eff.date().isoformat() if hasattr(eff, "date") else (str(eff).strip()[:10] if eff else None)
            if eff and not _re.match(r"^\d{4}-\d{2}-\d{2}$", eff):
                eff = None
        if tan and not _TAN_RE.match(tan):
            errors.append("Header: TAN must look like ABCD12345E.")
        if errors:
            shown = errors[:25]
            more = f" (+{len(errors) - 25} more)" if len(errors) > 25 else ""
            return (_msg("Nothing was applied. " + " ".join(shown) + more, "danger"), None, True)
        pending = {"rows": {str(k): v for k, v in matched.items()}, "tan": tan, "effective_date": eff}
        own = sum(1 for v in matched.values() if v.get("effective_start_date"))
        return (_msg(f"{len(matched)} row(s) matched ({blank} with no rate entered; {own} with their own effective date, "
                     f"the rest use the header date). Press Apply to form, then Next to save.",
                     "success"), pending, False)

    # TDS apply -> write the grid inputs (does not save; Next saves) -----------------
    @app.callback(
        Output({"type": "tds-nature", "index": ALL}, "value"),
        Output({"type": "tds-rate", "index": ALL}, "value"),
        Output({"type": "tds-rate-no-pan", "index": ALL}, "value"),
        Output({"type": "tds-single-bill", "index": ALL}, "value"),
        Output({"type": "tds-agg-bill", "index": ALL}, "value"),
        Output("sw-society-tan", "value", allow_duplicate=True),
        Output("sw-tds-effective-date", "date", allow_duplicate=True),
        Output("onb-tds-apply", "disabled", allow_duplicate=True),
        Output("sw-tds-row-eff", "data", allow_duplicate=True),
        Input("onb-tds-apply", "n_clicks"),
        State("onb-tds-pending", "data"),
        State({"type": "tds-section", "index": ALL}, "value"),
        prevent_initial_call=True,
    )
    @require_session
    def tds_apply(n, pending, sections):
        if not n or not pending:
            return [no_update] * 9
        cnt = len(sections or [])
        outs = {k: [no_update] * cnt for k in ("nature", "rate", "rate_no_pan", "single", "agg")}
        for idx, item in (pending.get("rows") or {}).items():
            i = int(idx)
            if not 0 <= i < cnt:
                continue
            if item.get("nature"):
                outs["nature"][i] = item["nature"]
            for k in ("rate", "rate_no_pan", "single", "agg"):
                if item.get(k) is not None:
                    outs[k][i] = float(item[k])
        row_eff = {idx: it["effective_start_date"] for idx, it in (pending.get("rows") or {}).items()
                   if it.get("effective_start_date")}
        return (outs["nature"], outs["rate"], outs["rate_no_pan"], outs["single"], outs["agg"],
                pending.get("tan"), pending.get("effective_date"), False, row_eff)
    # BF ledger rows modal per account -----------------------------------------
    @app.callback(
        Output({"type": "sw-bf-ledger-modal", "acc_id": MATCH}, "is_open"),
        Input({"type": "sw-bf-ledger", "acc_id": MATCH}, "n_clicks"),
        Input({"type": "sw-bf-ledger-close", "acc_id": MATCH}, "n_clicks"),
        State({"type": "sw-bf-ledger-modal", "acc_id": MATCH}, "is_open"),
        prevent_initial_call=True,
    )
    @require_session
    def bf_ledger_toggle(open_n, close_n, is_open):
        trig = ctx.triggered_id
        if not trig:
            return no_update
        if trig["type"] == "sw-bf-ledger-close":
            return False
        return not is_open if is_open is not None else True

    @app.callback(
        Output({"type": "sw-bf-ledger-grid", "acc_id": MATCH}, "data"),
        Output({"type": "sw-bf-ledger-feedback", "acc_id": MATCH}, "children"),
        Input({"type": "sw-bf-ledger-add", "acc_id": MATCH}, "n_clicks"),
        Input({"type": "sw-bf-ledger-upload", "acc_id": MATCH}, "contents"),
        Input({"type": "sw-bf-ledger-clear", "acc_id": MATCH}, "submit_n_clicks"),
        State({"type": "sw-bf-ledger-upload", "acc_id": MATCH}, "filename"),
        State({"type": "sw-bf-ledger-mode", "acc_id": MATCH}, "value"),
        State({"type": "sw-bf-ledger-grid", "acc_id": MATCH}, "data"),
        prevent_initial_call=True,
    )
    @require_session
    def bf_ledger_grid(add_n, contents, clear_n, filename, mode, rows):
        from app.services import pending_receivables as pr
        s = _session()
        trig = ctx.triggered_id
        rows = rows or [{"flat_number": "", "amount": None, "overdue_days": None, "remarks": ""}]
        acc_id = None
        if isinstance(trig, dict):
            try:
                acc_id = int(trig["acc_id"])
            except (TypeError, ValueError):
                acc_id = None
        if acc_id is not None and bf_ledger_kind(acc_id) is None:
            # The page draws no ledger grid for this account; a forged request must not create ledger rows either.
            return no_update, _alert("Ledger rows are kept only for Sundry Debtors (Cash), Sundry Debtors (Digital) "
                                     "and Sundry Creditors.", ok=False)

        blocked = _draft_edit_block(s) if isinstance(trig, dict) else None
        if blocked:
            return no_update, _alert(blocked, ok=False)
        save_failed = []

        def _persist(merged):
            if s and s[0] and acc_id is not None:
                try:
                    d = ob.declaration(s[0]) or {}
                    draft = d.setdefault("draft", {})
                    bf = draft.setdefault("brought_forward", {})
                    br = next((r for r in (bf.get("rows") or []) if int(r.get("acc_id") or -1) == acc_id), None)
                    if br is None:
                        br = {"acc_id": acc_id}
                        bf.setdefault("rows", []).append(br)
                    br["ledger_rows"] = merged
                    ob._save_declaration(s[0], d, s[1])
                except Exception:
                    log.exception("could not save ledger rows for society %s account %s", s[0], acc_id)
                    save_failed.append(True)
            return merged

        def _note(ok_msg):
            """Success text, or a warning when the rows are on screen but did not reach the draft."""
            if save_failed:
                return _alert("The rows are shown but could not be saved. Try again before moving on.", ok=False)
            return _alert(ok_msg, ok=True) if ok_msg else no_update

        if trig and trig["type"] == "sw-bf-ledger-add":
            merged = rows + [{"flat_number": "", "amount": None, "overdue_days": None, "remarks": ""}]
            return _persist(merged), _note(None)
        if trig and trig["type"] == "sw-bf-ledger-clear":
            merged = [{"flat_number": "", "amount": None, "overdue_days": None, "remarks": ""}]
            return _persist(merged), _note("All ledger rows cleared.")
        if trig and trig["type"] == "sw-bf-ledger-upload" and contents:
            data = _decode(contents)
            if data is None:
                return no_update, _alert("Could not read the uploaded file.", ok=False)
            try:
                head = parse_upload(contents, filename or "", "Header", [])
                incoming = []
                for r in head.rows or []:
                    incoming.append({
                        "flat_number": (r.get("flat_number") or r.get("flat no.") or r.get("vendor")
                                        or r.get("party") or r.get("account") or ""),
                        "amount": (r.get("amount") or r.get("value") or r.get("value receivable")
                                   or r.get("amount payable") or None),
                        "overdue_days": r.get("overdue_days") or r.get("days overdue") or None,
                        "remarks": r.get("remarks") or r.get("remark") or "",
                    })
            except Exception as exc:                                          # noqa: BLE001
                return no_update, _alert(str(exc), ok=False)
            if not any(i.get("flat_number") or i.get("amount") for i in incoming):
                return no_update, _alert("The file has no ledger rows.", ok=False)
            merged, _added, _updated = pr.merge(rows, incoming, "replace" if mode == "replace" else "add")
            total = sum((Decimal(str(i.get("amount") or 0)) for i in merged), Decimal(0))
            msg = f"Imported {len(incoming)} row(s) from {filename}. Total ₹{total:,.2f}."
            return _persist(merged), _note(msg)
        return no_update, no_update

    @app.callback(
        Output({"type": "sw-bf-ledger-tieout", "acc_id": MATCH}, "children"),
        Input({"type": "sw-bf-ledger-grid", "acc_id": MATCH}, "data"),
        State({"type": "sw-bf-amt", "acc_id": MATCH}, "value"),
    )
    @require_session
    def bf_ledger_tieout(rows, amt):
        rows = rows or []
        total = sum((Decimal(str(r.get("amount") or 0)) for r in rows if r.get("amount") not in (None, "")), Decimal(0))
        if amt in (None, ""):
            return html.Div(f"Ledger total ₹{total:,.2f} — enter the account value to tie out.", className="text-warning")
        try:
            entered = Decimal(str(amt))
        except Exception:                                                     # noqa: BLE001
            return html.Div("Ledger total — enter a valid account value.", className="text-danger")
        diff = total - entered
        if diff == 0:
            return html.Div(f"✓ Ledger total ₹{total:,.2f} ties to account value ₹{entered:,.2f}.",
                            className="text-success")
        return html.Div(f"✗ Difference ₹{abs(diff):,.2f} — ledger total ₹{total:,.2f} vs account value ₹{entered:,.2f}.",
                        className="text-danger")

    @app.callback(
        Output({"type": "sw-bf-ledger-download", "acc_id": MATCH}, "data"),
        Input({"type": "sw-bf-ledger-template", "acc_id": MATCH}, "n_clicks"),
        State({"type": "sw-bf-ledger-grid", "acc_id": MATCH}, "data"),
        prevent_initial_call=True,
    )
    @require_session
    def bf_ledger_download(n, rows):
        if not n:
            return no_update
        from app.services import pending_receivables as pr
        clean, _ = pr.clean_rows(rows or [], [])
        s = _session()
        fy = fy_start_year()
        if s and s[0]:
            try:
                fy = (ob.load_draft(s[0]).get("brought_forward") or {}).get("fy") or fy
            except Exception:
                log.exception("could not read brought-forward FY for society %s", s[0])
        return dcc.send_bytes(pr.build_template(fy, clean, []), "ledger_template.xlsx")

    # BF per-account attachment upload -> evidence register (server SHA-256) -----------------
    @app.callback(
        Output({"type": "sw-bf-attach-feedback", "acc_id": MATCH}, "children"),
        Input({"type": "sw-bf-attach", "acc_id": MATCH}, "contents"),
        State({"type": "sw-bf-attach", "acc_id": MATCH}, "filename"),
        prevent_initial_call=True,
    )
    @require_session
    def bf_attach_upload(contents, filename):
        s = _session()
        if not s or not s[0]:
            return no_update
        sid, uid, _role = s
        trig = ctx.triggered_id
        if not isinstance(trig, dict):
            return no_update
        blocked = _draft_edit_block(s)
        if blocked:
            return html.Div(blocked, className="text-danger")
        try:
            acc_id = int(trig["acc_id"])
        except (TypeError, ValueError):
            return no_update
        raw = None
        try:
            import base64
            c = contents
            raw = base64.b64decode(c.split(",", 1)[1]) if c and "," in c else None
            if not raw:
                raise ob.OnboardingError("Attach the scan as a PDF, PNG or JPG.")
            ev = ob.store_evidence_file(sid, "brought_forward", acc_id, filename or "", raw, uid,
                                        {"kind": "brought_forward", "acc_id": acc_id})
            # Record the evidence against this account's BF row so it persists in the draft.
            try:
                d = ob.declaration(sid) or {}
                draft = d.setdefault("draft", {})
                bf = draft.setdefault("brought_forward", {})
                br = next((r for r in (bf.get("rows") or []) if int(r.get("acc_id") or -1) == acc_id), None)
                if br is None:
                    br = {"acc_id": acc_id}
                    bf.setdefault("rows", []).append(br)
                br.update({"evidence_id": ev["id"], "sha256": ev["sha256"],
                           "filename": ev["filename"], "purpose": "brought_forward"})
                ob._save_declaration(sid, d, uid)
            except Exception:
                log.exception("evidence %s stored but not linked to the draft (society %s, account %s)", ev["id"], sid, acc_id)
                return html.Div(f"{ev['filename']} was stored but could not be linked to this account. Attach it again.",
                                className="text-danger")
            return html.Div(f"✓ Attached {ev['filename']} (SHA-256 {str(ev['sha256'])[:16]}…)",
                            className="text-success")
        except ob.OnboardingError as exc:
            return html.Div(str(exc), className="text-danger")
        except Exception:                                                  # noqa: BLE001
            return html.Div("That file could not be read; attach a PDF, PNG or JPG.", className="text-danger")
