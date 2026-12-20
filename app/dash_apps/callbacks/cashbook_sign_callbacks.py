# app/dash_apps/callbacks/cashbook_sign_callbacks.py
"""
Cash-count UI for daily cash book signing (bye-law 23(f)).

A panel that lets the Secretary/Board member:
  1. Pick a day
  2. Enter the cash physically counted in hand
  3. Sign the cashbook for that day

Calls app.services.up_aoa_actions.sign_cashbook which records the signature
and reconciles against fn_cashbook_reconciliation, raising a
CASH_COUNT_DIFFERS compliance flag when counted cash != books.
"""
import logging

import dash_bootstrap_components as dbc
from dash import Input, Output, State, ctx, dcc, html, no_update
from dash.exceptions import PreventUpdate

from app.security.audit_context import (
    get_current_society_id,
    get_current_user_id,
)
from app.security.audit_context import get_current_user_role
from app.security.authorization import Cap
from app.security.guards import require_session
from app.security import service_guard as _sg
from app.services.up_aoa_actions import sign_cashbook
from app.utils import today_ist

logger = logging.getLogger(__name__)

P = "cbs"


def _may_sign() -> bool:
    """Only the society's finance officers sign the cash book (bye-law 23(f)): the admin, or anyone holding
    finance.post (accountant) or finance.period_close (treasurer). Owners, vendors and guards never may."""
    try:
        if get_current_user_role() in ("admin", "accountant"):
            return True
        return bool(_sg.check(Cap.FINANCE_PERIOD_CLOSE, "fy_lock", audit_denials=False).allowed
                    or _sg.check(Cap.FINANCE_POST, "payment", audit_denials=False).allowed)
    except Exception:  # noqa: BLE001
        return False


def cashbook_sign_panel(sid, day=None, signed_by=None, closing_cash=None):
    """Render the cash-count + sign panel for one day.

    Returns an html.Div that can be dropped into the cashbook page.
    """
    if not sid or not _may_sign():
        return html.Div("" if sid else "No active society.", style={"fontSize": "12px", "color": "#999"})
    day_str = (day or today_ist()).isoformat()
    return html.Div([
        html.Div("Daily Cashbook Sign & Count", style={"fontWeight": "600", "fontSize": "13px", "marginBottom": "8px"}),
        dbc.Row([
            dbc.Col([
                dbc.Label("Day", style={"fontSize": "11px", "fontWeight": "600"}),
                dcc.DatePickerSingle(
                    id=f"{P}-day",
                    date=day_str,
                    display_format="D MMM YYYY",
                    style={"width": "100%", "fontSize": "12px"},
                ),
            ], xs=12, sm=4, className="px-1"),
            dbc.Col([
                dbc.Label("Cash counted (₹)", style={"fontSize": "11px", "fontWeight": "600"}),
                dbc.Input(
                    id=f"{P}-count",
                    type="number",
                    placeholder="0.00",
                    min=0,
                    step=0.01,
                    value=closing_cash if closing_cash is not None else "",
                    style={"width": "100%", "fontSize": "12px"},
                ),
            ], xs=12, sm=4, className="px-1"),
            dbc.Col([
                dbc.Label("Sign as", style={"fontSize": "11px", "fontWeight": "600"}),
                dbc.Input(
                    id=f"{P}-signer",
                    type="text",
                    placeholder="Secretary / Board member",
                    value=signed_by or "",
                    style={"width": "100%", "fontSize": "12px"},
                ),
            ], xs=12, sm=4, className="px-1"),
        ], className="g-2"),
        dbc.Row([
            dbc.Col([
                dbc.Button(
                    "Sign Cashbook",
                    id=f"{P}-sign",
                    color="success",
                    size="sm",
                    className="w-100",
                ),
            ], xs=12, sm=3, className="px-1"),
            dbc.Col([
                html.Div(id=f"{P}-msg", style={"fontSize": "11px", "minHeight": "22px"}),
            ], xs=12, sm=9, className="px-1"),
        ], className="g-2 mt-2"),
    ], style={
        "border": "1px solid rgba(120,148,181,0.2)",
        "borderRadius": "6px",
        "padding": "12px",
        "background": "rgba(255,255,255,0.6)",
    })


def register_cashbook_sign_callbacks(app):
    @app.callback(
        Output(f"{P}-msg", "children"),
        Output(f"{P}-day", "date", allow_duplicate=True),
        Input(f"{P}-sign", "n_clicks"),
        State(f"{P}-day", "date"),
        State(f"{P}-count", "value"),
        State(f"{P}-signer", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def cbs_sign(n_clicks, day, count, signer):
        if not n_clicks:
            raise PreventUpdate
        sid = get_current_society_id()
        uid = get_current_user_id()
        if not sid or not uid:
            return "No active society session.", no_update
        if not _may_sign():
            return "Only the Secretary / Treasurer / Accountant can sign the cashbook.", no_update
        if not day:
            return "Pick a day.", no_update
        if not (signer or "").strip():
            return "Enter who is signing (e.g. Secretary).", no_update
        try:
            ok, msg = sign_cashbook(sid, uid, day, signer.strip(), count)
        except Exception as exc:  # noqa: BLE001
            logger.exception("cashbook sign failed for society %s day %s", sid, day)
            return f"Error: {exc}", no_update
        if not ok:
            return msg, no_update
        return msg, day  # keep the date picker on the same day
