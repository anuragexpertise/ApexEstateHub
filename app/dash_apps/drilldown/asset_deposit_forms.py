"""Dedicated forms for the flows the schema-driven drilldown cannot build: create a deposit, dispose of a deposit, and
reverse a mistaken asset / deposit disposal.

They follow the conventions of ``renderers.render_asset_dispose_card``: every input is a ``form-field`` (or
``form-field-hidden``) keyed by ``entity`` + ``field``, and the submit button is a ``form-submit`` carrying the ``card_id``.
The server (``_save_entity_impl`` → ``app.services.asset_deposit_service``) trusts NONE of it: the society and user come
from the session and a row id is re-checked against the society before it is used.
"""
from __future__ import annotations

from datetime import date

import dash_bootstrap_components as dbc
from dash import dcc, html

_LABEL = {"fontSize": "12px", "fontWeight": "500", "color": "#555"}
_INPUT = {"fontSize": "13px", "borderRadius": "10px"}
_PURCHASE_MODES = [   # a purchase writes an expense row, whose mode check has no neft / rtgs / imp
    {"label": "Bank Transfer / NEFT / RTGS", "value": "bank"}, {"label": "UPI", "value": "upi"},
    {"label": "Cheque", "value": "cheque"}, {"label": "Card", "value": "card"},
]
_BANK_MODES = [       # a disposal writes a receipt row, which accepts these
    {"label": "Bank Transfer", "value": "bank"}, {"label": "NEFT", "value": "neft"}, {"label": "RTGS", "value": "rtgs"},
    {"label": "UPI", "value": "upi"}, {"label": "Cheque", "value": "cheque"}, {"label": "Card", "value": "card"},
]


def _row(label: str, control) -> dbc.Row:
    return dbc.Row([
        dbc.Col(dbc.Label(label, style=_LABEL), width=4, style={"paddingTop": "6px"}),
        dbc.Col(control, width=8),
    ], className="mb-2")


def _field(entity: str, field: str) -> dict:
    return {"type": "form-field", "entity": entity, "field": field}


def _hidden(entity: str, field: str, value) -> dcc.Input:
    return dcc.Input(id={"type": "form-field-hidden", "entity": entity, "field": field}, type="hidden",
                     value="" if value is None else str(value))


def _text(entity, field, value="", **kw):
    return dcc.Input(id=_field(entity, field), type=kw.pop("type", "text"), value=value, style=_INPUT, **kw)


def _dropdown(entity, field, options, value=None, clearable=False):
    return dcc.Dropdown(id=_field(entity, field), options=options, value=value, clearable=clearable,
                        style={"fontSize": "13px"})


def _card(title: str, subtitle: str, icon: str, color: str, body: list, button: str, entity: str, card_id: str,
          button_color: str = "danger") -> dbc.Card:
    header = dbc.CardHeader(
        html.Div([
            html.Div(html.I(className=f"fas {icon}", style={"color": "#fff", "fontSize": "16px"}),
                     style={"width": "38px", "height": "38px", "borderRadius": "10px",
                            "background": f"linear-gradient(135deg,{color},{color}aa)", "display": "flex",
                            "alignItems": "center", "justifyContent": "center", "marginRight": "12px"}),
            html.Div([html.Strong(title, style={"fontSize": "14px"}),
                      html.Div(subtitle, style={"fontSize": "11px", "color": "#999"})]),
        ], style={"display": "flex", "alignItems": "center"}),
        style={"padding": "12px 16px", "background": f"linear-gradient(135deg,{color}18,rgba(255,255,255,0.95))"},
    )
    submit = dbc.Button([html.I(className="fas fa-check me-2"), button],
                        id={"type": "form-submit", "entity": entity, "card_id": card_id}, n_clicks=0,
                        color=button_color, className="mt-3 w-100",
                        style={"borderRadius": "12px", "fontWeight": "700"})
    return dbc.Card([header, dbc.CardBody([*body, submit])],
                    style={"borderRadius": "16px", "border": f"1px solid {color}22", "overflow": "hidden"})


def _money(v) -> str:
    try:
        return f"₹{float(v or 0):,.2f}"
    except (TypeError, ValueError):
        return "—"


def render_deposit_new_card(account_options: list[dict]) -> html.Div:
    """Create a deposit (FD / bond / fund unit). ``account_options``: the society's investment accounts."""
    e = "deposit"
    if not account_options:
        return html.Div("This society has no investment account (Non-Current Investments / Deposits) to post to. "
                        "Add one in Settings → Accounts first.", style={"color": "#de5c52", "padding": "20px"})
    return _card(
        "Record Deposit / Investment", "FD, bond or mutual-fund units — paid through a bank account", "fa-piggy-bank",
        "#1f8f6a",
        [
            _row("Investment Account *", _dropdown(e, "acc_id", account_options, account_options[0]["value"])),
            _row("Name *", _text(e, "deposit_name", placeholder="e.g. SBI FD 40021")),
            _row("FD no. / ISIN", _text(e, "isin")),
            _row("Amount (₹) *", _text(e, "purchase_value", type="number", min=0.01, step=0.01, required=True)),
            _row("Purchase Date *", _text(e, "purchase_date", date.today().isoformat(), placeholder="YYYY-MM-DD")),
            _row("Maturity Date", _text(e, "maturity_date", placeholder="YYYY-MM-DD")),
            _row("Interest Rate (% p.a.)", _text(e, "interest_rate", type="number", min=0, max=100, step=0.001)),
            _row("Institution", _dropdown(e, "institution_type", [
                {"label": "Co-operative bank", "value": "coop_bank"}, {"label": "Approved bank", "value": "approved_bank"},
                {"label": "Trust securities", "value": "trust_securities"}], None, clearable=True)),
            _row("Paid via *", _dropdown(e, "mode", _PURCHASE_MODES, "bank")),
            _row("Particulars", dbc.Textarea(id=_field(e, "particulars"), rows=2, style=_INPUT)),
            _hidden(e, "role", "deposits"),
        ],
        "Record Deposit", e, "form_deposit_new", button_color="success",
    )


def render_deposit_dispose_card(deposit: dict, income_options: list[dict]) -> html.Div:
    """Redeem / mature / sell a deposit. ``deposit`` must already be loaded for the caller's own society."""
    e = "deposit_dispose"
    if not deposit:
        return html.Div("Deposit not found.", style={"color": "#de5c52", "padding": "20px"})
    cost = deposit.get("purchase_value")
    return _card(
        "Redeem / Sell Deposit", f"{deposit.get('deposit_name', '—')} ({deposit.get('isin') or 'no ref'})",
        "fa-sign-out-alt", "#de5c52",
        [
            html.Div([html.Small("Cost ", style={"color": "#7d8ea3", "fontWeight": "600"}),
                      html.Span(_money(cost), style={"fontWeight": "500"})],
                     className="mb-1", style={"fontSize": "12px"}),
            html.Div("The investment is relieved at cost; anything received above cost is booked as interest / gain, "
                     "anything below as a loss.", className="mb-3", style={"fontSize": "11px", "color": "#7d8ea3"}),
            _hidden(e, "deposit_id", deposit.get("id")),
            _hidden(e, "role", "deposits"),
            _row("Total received (₹) *", _text(e, "sale_value", type="number", min=0.01, step=0.01, required=True)),
            _row("TDS deducted (₹)", _text(e, "tds_amount", type="number", min=0, step=0.01)),
            _row("Date *", _text(e, "sale_date", date.today().isoformat(), placeholder="YYYY-MM-DD")),
            _row("Received via *", _dropdown(e, "mode", _BANK_MODES, "bank")),
            _row("Interest / gain account", _dropdown(e, "income_acc_id", income_options, None, clearable=True)),
            _row("Particulars", dbc.Textarea(id=_field(e, "particulars"), rows=2, style=_INPUT)),
        ],
        "Confirm & Generate Receipt", e, "form_deposit_dispose_new",
    )


def render_disposal_reverse_card(kind: str, row: dict) -> html.Div:
    """Reverse a mistaken disposal of an asset or a deposit. A reason is mandatory and is kept on the reversal."""
    e = "disposal_reverse"
    if not row or kind not in ("asset", "deposit"):
        return html.Div("Record not found.", style={"color": "#de5c52", "padding": "20px"})
    name = row.get("asset_name") if kind == "asset" else row.get("deposit_name")
    return _card(
        f"Reverse {kind.title()} Disposal", str(name or "—"), "fa-undo", "#d98e04",
        [
            html.Div("Posts an equal and opposite journal, cancels the disposal receipt and re-opens the "
                     f"{kind}. Nothing is deleted.", className="mb-3", style={"fontSize": "12px", "color": "#7d8ea3"}),
            _hidden(e, "kind", kind),
            _hidden(e, "row_id", row.get("id")),
            _row("Reason *", dbc.Textarea(id=_field(e, "reason"), rows=3, required=True, style=_INPUT)),
        ],
        "Reverse Disposal", e, "form_disposal_reverse_new", button_color="warning",
    )
