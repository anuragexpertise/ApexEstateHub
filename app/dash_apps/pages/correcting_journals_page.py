# app/dash_apps/pages/correcting_journals_page.py
"""
Society governance -> "Managing Committee" tab -> Correcting journals.

The Treasurer prepares a journal (or the one-click advance-credit correction); the President or Secretary approves or
rejects it with their own password. Nothing reaches the ledger until it is approved. Other office-bearers see the queue;
nobody else sees the section. The rules are enforced by the database (fn_cj_*); this page only shows them.
"""
from __future__ import annotations

import dash_bootstrap_components as dbc
from dash import dcc, html

from app.services import correcting_journal_service as cjs
from app.utils import today_ist

P = "cj"
ROWS = 4
_MUTED = {"fontSize": "12px", "color": "#667"}
_CARD = {"padding": "12px 14px", "margin": "8px 0 14px", "background": "#f6f8fb", "border": "1px solid #e1e7ef", "borderRadius": "8px"}


def _money(v) -> str:
    try:
        return f"₹{float(v):,.2f}"
    except (TypeError, ValueError):
        return "₹0.00"


def _fmt(d) -> str:
    return d.strftime("%d %b %Y") if hasattr(d, "strftime") else (str(d) if d else "—")


def _lines_table(lines: list[dict]):
    body = [html.Tr([html.Td(l["entry_side"]), html.Td(l["account_name"] or "—"),
                     html.Td(l["flat_number"] or "—"), html.Td(_money(l["amount"]), style={"textAlign": "right"})]) for l in lines]
    return dbc.Table([html.Thead(html.Tr([html.Th("Dr/Cr"), html.Th("Account"), html.Th("Flat"), html.Th("Amount", style={"textAlign": "right"})])),
                      html.Tbody(body)], size="sm", bordered=True, style={"fontSize": "12px", "background": "white"})


def pending_card(j: dict, can_decide: bool, me: int | None):
    kind = " (advance-credit correction)" if j["kind"] == "advance_credit_drawdown" else ""
    head = html.Div([html.Strong(f"Journal #{j['id']} — {_money(j['total'])}{kind}"),
                     html.Span(f"   dated {_fmt(j['trx_date'])}, prepared by {j['prepared_by_name'] or '—'} on {_fmt(j['prepared_at'])}", style=_MUTED)])
    body = [head, html.Div(j["reason"], style={"fontSize": "12px", "margin": "6px 0"}),
            html.Div(f"Reference: {j['reference']}", style=_MUTED) if j.get("reference") else html.Div(),
            _lines_table(j["lines"])]
    if not can_decide:
        body.append(html.Div("Waiting for the President or Secretary.", style=_MUTED))
    elif j["prepared_by"] == me:
        body.append(html.Div("You prepared this journal; the President or Secretary must decide it.", style=_MUTED))
    else:
        body += [dbc.Input(id={"type": "cj-pw", "id": j["id"]}, type="password", placeholder="Your login password", size="sm",
                           autoComplete="current-password", style={"maxWidth": "260px"}),
                 dbc.Input(id={"type": "cj-note", "id": j["id"]}, type="text", size="sm", className="mt-1",
                           placeholder="Note (required if you reject)", style={"maxWidth": "420px"}),
                 html.Div([dbc.Button("Approve and post", id={"type": "cj-approve", "id": j["id"]}, color="success", size="sm", n_clicks=0),
                           dbc.Button("Reject", id={"type": "cj-reject", "id": j["id"]}, color="outline-danger", size="sm", n_clicks=0, className="ms-2")],
                          className="mt-2")]
    return html.Div(body, style=_CARD)


def body(society_id: int, user_id: int | None):
    """The queue and the recent decisions (also what the callbacks re-render)."""
    can_decide = cjs.may_decide(society_id, user_id)
    items = cjs.pending(society_id)
    out = [html.Div("Waiting for approval", style={"fontWeight": "600", "fontSize": "13px", "margin": "6px 0"})]
    out += [pending_card(j, can_decide, user_id) for j in items] or [html.Div("Nothing is waiting.", style=_MUTED)]
    done = cjs.recent(society_id)
    if done:
        rows = [html.Tr([html.Td(f"#{r['id']}"), html.Td(r["status"].title()), html.Td(_fmt(r["trx_date"])), html.Td(_money(r["total"])),
                         html.Td(r["prepared_by_name"] or "—"), html.Td(r["decided_by_name"] or "—"),
                         html.Td((r["decision_note"] or r["reason"])[:90])]) for r in done]
        out += [html.Div("Recent decisions", style={"fontWeight": "600", "fontSize": "13px", "margin": "14px 0 6px"}),
                dbc.Table([html.Thead(html.Tr([html.Th(h) for h in ("No.", "Status", "Dated", "Amount", "Prepared by", "Decided by", "Note")])),
                           html.Tbody(rows)], size="sm", style={"fontSize": "12px"})]
    return out


def prepare_form(society_id: int):
    accs, flats = cjs.account_options(society_id), cjs.flat_options(society_id)
    rows = []
    for i in range(ROWS):
        rows.append(dbc.Row([
            dbc.Col(dcc.Dropdown(id=f"{P}-side-{i}", options=[{"label": "Dr", "value": "Dr"}, {"label": "Cr", "value": "Cr"}],
                                 value="Dr" if i % 2 == 0 else "Cr", clearable=False, style={"fontSize": "12px"}), width=2),
            dbc.Col(dcc.Dropdown(id=f"{P}-acc-{i}", options=accs, placeholder="Account", style={"fontSize": "12px"}), width=5),
            dbc.Col(dcc.Dropdown(id=f"{P}-flat-{i}", options=flats, placeholder="Flat (needed for debtors)", style={"fontSize": "12px"}), width=3),
            dbc.Col(dbc.Input(id=f"{P}-amt-{i}", type="text", placeholder="Amount", size="sm"), width=2),
        ], className="g-1 mb-1"))
    gap = cjs.advance_gap(society_id)
    advance = html.Div([
        html.Div(f"{len(gap)} flat(s) still carry advance credit used before the fix, {_money(sum(float(g['amount']) for g in gap))} in all. "
                 "One click prepares the correcting journal; the President or Secretary then approves it.", style=_MUTED),
        dbc.Button("Prepare advance-credit correction", id=f"{P}-advance", color="outline-primary", size="sm", n_clicks=0, className="mt-1"),
    ], style={**_CARD, "marginTop": "14px"}) if gap else html.Div()
    return html.Div([
        html.Div("Prepare a correcting journal", style={"fontWeight": "600", "fontSize": "13px", "margin": "14px 0 6px"}),
        html.Div("Bank and Cash accounts are not allowed here (use a receipt, expense or bank transfer). Debits must equal credits. "
                 "The reason is copied into the ledger.", style=_MUTED),
        html.Div([
            dcc.DatePickerSingle(id=f"{P}-date", date=today_ist(), max_date_allowed=today_ist(), display_format="DD MMM YYYY"),
            dbc.Textarea(id=f"{P}-reason", placeholder="Reason: what was wrong and why this fixes it (at least 20 characters)", size="sm", className="mt-2"),
            dbc.Input(id=f"{P}-ref", type="text", placeholder="Reference: original entry, resolution or auditor's note", size="sm", className="mt-1 mb-2"),
            *rows,
            dbc.Button("Send for approval", id=f"{P}-prepare", color="primary", size="sm", n_clicks=0, className="mt-2"),
        ], style=_CARD),
        advance,
    ])


def fy_start(today):
    """1 April of the Indian financial year that contains `today`."""
    return today.replace(month=4, day=1) if today.month >= 4 else today.replace(year=today.year - 1, month=4, day=1)


def register_view(rep: dict):
    """Read-only journal register: totals by type, then one block per journal."""
    from app.services import journal_register as jr
    if not rep["journals"]:
        return html.Div("No journals were posted in this period.", style=_MUTED)
    by = jr.summary(rep)
    chips = html.Div([html.Span(f"{k}: {v['count']} ({_money(v['amount'])})", style={"marginRight": "16px"}) for k, v in sorted(by.items())],
                     style={"fontSize": "12px", "margin": "6px 0"})
    rows = []
    for j in rep["journals"]:
        note = " · ".join(x for x in (f"prepared by {j['prepared_by']}" if j["prepared_by"] else "",
                                      f"approved by {j['approved_by']}" if j["approved_by"] else "") if x)
        rows.append(html.Tr([html.Td(_fmt(j["trx_date"])), html.Td(j["journal_id"] or "—"), html.Td(j["type"]),
                             html.Td([html.Div((j["particulars"] or "")[:140]), html.Div(note, style=_MUTED)]),
                             html.Td(_money(j["dr"]), style={"textAlign": "right"}),
                             html.Td("Balanced" if j["balanced"] else "NOT BALANCED",
                                     style={"color": "#1b7a3d" if j["balanced"] else "#b02a37", "fontWeight": "600"})]))
    total = html.Div(f"{len(rep['journals'])} journals, total debits {_money(rep['dr'])}, total credits {_money(rep['cr'])}"
                     + (f" (first {jr.MAX_JOURNALS} only; narrow the period)" if rep["truncated"] else ""),
                     style={"fontSize": "12px", "fontWeight": "600", "margin": "8px 0"})
    return html.Div([chips, total, dbc.Table([html.Thead(html.Tr([html.Th(h) for h in ("Date", "No.", "Type", "Particulars", "Amount", "")])),
                                              html.Tbody(rows)], size="sm", style={"fontSize": "12px"})])


def register_section(today=None):
    today = today or today_ist()
    return html.Div([
        html.Div("Journal register (for the auditor)", style={"fontWeight": "600", "fontSize": "13px", "margin": "18px 0 4px"}),
        html.Div("Every journal posted in the period: bill accruals, advance credits applied and approved corrections, with who prepared and "
                 "approved each. Read-only; download as Excel for the audit file.", style=_MUTED),
        html.Div([dcc.DatePickerRange(id=f"{P}-reg-range", start_date=fy_start(today), end_date=today, max_date_allowed=today,
                                      display_format="DD MMM YYYY"),
                  dbc.Button("Show", id=f"{P}-reg-show", color="primary", size="sm", n_clicks=0, className="ms-2"),
                  dbc.Button("Download Excel", id=f"{P}-reg-xlsx", color="outline-secondary", size="sm", n_clicks=0, className="ms-2"),
                  dcc.Download(id=f"{P}-reg-dl")], className="my-2"),
        html.Div(id=f"{P}-reg-out"),
    ], style=_CARD)


def section(society_id: int, role: str):
    """None unless this login holds a Core seat."""
    from app.security.audit_context import get_current_user_id
    uid = get_current_user_id()
    if not cjs.may_view(society_id, uid):
        return None
    parts = [html.Div("Correcting journals", style={"fontWeight": "600", "fontSize": "14px", "margin": "22px 0 4px"}),
             html.Div("The ledger is never edited. A mistake is fixed by a new, dated, explained journal that the Treasurer prepares "
                      "and the President or Secretary approves.", style=_MUTED),
             html.Div(id=f"{P}-toast"), html.Div(body(society_id, uid), id=f"{P}-body")]
    if cjs.may_prepare(society_id, uid):
        parts.append(prepare_form(society_id))
    parts.append(register_section())
    return html.Div(parts)
