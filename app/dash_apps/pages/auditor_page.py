# app/dash_apps/pages/auditor_page.py
"""
Auditor portal body: a read-only "Verify it yourself" panel. Each card runs one of the SQL verification
functions through app.services.auditor_checks and shows a pass / finding / info badge with the rows.
Checks that cannot run from a web page (the pytest suite, anchor-signature verification that needs
SIGNING_LEDGER / SECRET_VAULT_KEY, and the tamper statements that must only ever run on a copy) are listed as reference.
"""
from __future__ import annotations

import dash_bootstrap_components as dbc
from dash import dcc, html

from app.utils import today_ist

# (key, title, what it proves, extra-input kind)
CHECKS = (
    ("ledger_chain", "2 · Ledger hash chain",
     "Every posted row still matches its hash and links to the row before it. Empty = intact.", None),
    ("anchors", "2b · Signed anchors",
     "Register of periodic head-hash anchors. Signatures are verified off-line (see reference below).", None),
    ("integrity", "3 · Journal balance",
     "Any journal whose debits and credits differ. Empty = every journal balances.", None),
    ("cash_vouchers", "4 · Cash vouchers not amount-checked",
     "Cash vouchers with no amount check against a source document. Empty = all checked.", None),
    ("cashbook", "4b · Cash book vs counted cash",
     "Books-derived closing cash for the day against the closing cash counted and signed.", "day"),
    ("receipt_chains", "5 · Receipt hash chains (whole society)",
     "Re-computes every account's receipt chain.", None),
    ("receipt_chain_one", "5b · Receipt hash chain (one account)",
     "Re-computes the chain for a single account id.", "acc"),
    ("tamper_guards", "6 · Tamper guards present",
     "The triggers that refuse UPDATE / DELETE / TRUNCATE on the books and audit log exist and are enabled.", None),
    ("resolution", "7 · Resolution tally vs registers",
     "A resolution's recorded percentages against the tally computed from the attendance and vote registers.", "res"),
    ("legal", "8 · Acts, Rules and Bye-laws",
     "Instruments that bind the society and when each was last verified.", None),
    ("msme_creditors", "9 · MSME creditor ageing",
     "Creditors split by MSE registration with 46-90 and 90+ day buckets; MSE vendors past 45 days flagged (s.15 MSMED Act).", None),
    ("tds_completeness", "10 · TDS completeness",
     "Vendor payments with a TDS section but no TDS deducted. Empty = all TDS-applicable payments have TDS.", None),
)

REFERENCE = """-- 1. Automated suite (live-DB tests are skipped unless a Postgres 16 URL is configured)
pip install -r requirements.txt
pytest test/ -q

-- 2b. Anchor the chain now and check every anchor's signature (host holding SECRET_VAULT_KEY)
python scripts/anchor_ledgers.py --verify

-- 6. Tamper statements: each must raise an exception. Run ONLY on a copy of the database.
UPDATE transactions SET amount = amount + 1 WHERE id = 1;
DELETE FROM transactions WHERE id = 1;
TRUNCATE transactions;
UPDATE audit_events SET reason = 'x' WHERE id = 1;

-- Relevant suites
test_accounting_integrity_live, test_scenario_b_receipt_ledger, test_scenario_g_fy_close,
test_scenario_tds_compliance, test_scenario_gst_summary, test_aoa_bye_laws_live,
test_up_aoa_compliance_live, test_rule_layers_live, test_poll_weights_and_regime,
test_rbac_policy, test_authorization_core"""

_BADGE = {
    "pass": ("success", "PASS"), "finding": ("danger", "FINDING"), "info": ("secondary", "INFO"),
    "error": ("warning", "ERROR"), "skipped": ("light", "SKIPPED"),
}


def render_result(res: dict | None):
    """Body of one check card: badge, note, and the first rows as a table."""
    if not res:
        return html.Small("Not run yet.", className="text-muted")
    color, label = _BADGE.get(res.get("status"), ("secondary", "?"))
    parts = [html.Div([dbc.Badge(label, color=color, className="me-2"),
                       html.Small(res.get("note", ""), className="text-muted")], className="mb-2")]
    cols, rows = res.get("columns") or [], res.get("rows") or []
    if rows:
        parts.append(html.Div(dbc.Table(
            [html.Thead(html.Tr([html.Th(c) for c in cols])),
             html.Tbody([html.Tr([html.Td(v) for v in r]) for r in rows])],
            bordered=True, size="sm", striped=True, style={"fontSize": "12px", "marginBottom": "4px"}),
            style={"overflowX": "auto", "maxHeight": "320px", "overflowY": "auto"}))
        total = res.get("total", len(rows))
        if total > len(rows):
            parts.append(html.Small(f"Showing {len(rows)} of {total} rows.", className="text-muted"))
    return html.Div(parts)


def _card(key, title, blurb, extra):
    controls = []
    if extra == "day":
        controls.append(dcc.DatePickerSingle(id="aud-day", date=today_ist(), display_format="DD MMM YYYY",
                                             className="me-2"))
    elif extra == "acc":
        controls.append(dbc.Input(id="aud-acc", type="number", min=1, step=1, placeholder="account id",
                                  size="sm", style={"width": "130px"}, className="me-2"))
    elif extra == "res":
        controls.append(dcc.Dropdown(id="aud-res", options=[], placeholder="Select a resolution",
                                     style={"width": "320px", "fontSize": "12px"}, className="me-2"))
    return dbc.Card(dbc.CardBody([
        html.Div([html.Span(title, style={"fontWeight": "700", "color": "#15304f"}),
                  html.Div(blurb, className="text-muted", style={"fontSize": "12px"})], className="mb-2"),
        html.Div(controls + [dbc.Button("Run", id={"type": "aud-run", "check": key}, size="sm", color="primary")],
                 className="d-flex align-items-center mb-2"),
        dcc.Loading(html.Div(id={"type": "aud-out", "check": key}, children=render_result(None)), type="dot"),
    ]), className="mb-3", style={"borderRadius": "10px"})


def _stored_runs_table(sid):
    """Latest stored, signed results (Plan v3 3.1), each re-verified as it is shown."""
    if not sid:
        return html.Div()
    try:
        from app.services import audit_runs
        rows = audit_runs.latest(sid, 18)
        body = [html.Tr([html.Td(str(r["run_at"])[:16]), html.Td(r["check_key"]), html.Td(r["status"]),
                         html.Td(audit_runs.verify_run(r["id"], sid)["status"])]) for r in rows]
    except Exception as exc:  # noqa: BLE001
        return html.Div(f"Stored results unavailable: {exc}", style={"fontSize": "12px", "color": "#b02a37"})
    if not body:
        return html.Div("No stored results yet.", style={"fontSize": "12px", "color": "#888", "marginTop": "6px"})
    return dbc.Table([html.Thead(html.Tr([html.Th(h) for h in ("Run", "Check", "Result", "Signature")])), html.Tbody(body)],
                     size="sm", style={"fontSize": "12px", "marginTop": "8px"})


def _instrument_verify_card(sid=None):
    """Statute catalogue workflow (Plan v3 2.7): mark an instrument verified with its source, notification number and opinion.
    Only the instruments that bind this society (CENTRAL + its own regime) are offered."""
    try:
        from app.services.auditor_checks import REGIME_SCOPE_SQL
        from database.db_manager import db
        rows = db._execute("SELECT id, title, enactment_year, verification FROM legal_instrument_catalog WHERE " + REGIME_SCOPE_SQL +
                           " ORDER BY (verification='verified'), display_order, title", (sid,), fetch_all=True) or []
    except Exception:  # noqa: BLE001
        rows = []
    opts = [{"label": f"{r['title']} ({r['enactment_year'] or 'n/a'}) - {r['verification']}", "value": r["id"]} for r in rows]
    return dbc.Card(dbc.CardBody([
        html.H6("Verify a legal instrument", style={"fontSize": "14px"}),
        html.P("Only the Treasurer or an Auditor can mark an instrument verified, and only with a link to its text, its notification number, "
               "and the reference of the opinion that supports it. Unverified instruments are labelled and drive nothing.", style={"fontSize": "12px", "color": "#777"}),
        dbc.Select(id="inst-id", options=opts, size="sm", className="mb-1"),
        dbc.Input(id="inst-notif", placeholder="Notification number", size="sm", className="mb-1"),
        dbc.Input(id="inst-url", placeholder="https:// link to the source text", size="sm", className="mb-1"),
        dbc.Input(id="inst-opinion", placeholder="Opinion reference (advocate or CA)", size="sm", className="mb-1"),
        dbc.Button("Mark verified", id="inst-verify", color="primary", size="sm", n_clicks=0),
        html.Div(id="inst-msg", style={"fontSize": "12px", "marginTop": "6px"}),
    ]), className="mb-3", style={"borderRadius": "10px"})


def render_auditor_body(sid, color: str, page_title) -> html.Div:
    """page_title is portal_pages._page_title (passed in to avoid a circular import)."""
    return html.Div([
        page_title("fa-search", color, "Auditor Portal", "Read-only verification of this society's books"),
        dbc.Alert([html.Strong("Verify it yourself. "),
                   ("You do not have to take any of this on trust. Every check below is a read-only query against the "
                   "society's own data. Findings, disagreements with our reading of a provision, and corrections are "
                   "welcome; the rules are data so they can be fixed without a redeploy.")],
                  color="light", style={"fontSize": "13px"}),
        html.Div(dbc.Button([html.I(className="fas fa-play me-2"), "Run all checks"], id="aud-run-all",
                            color="danger", size="sm"), className="mb-3"),
        html.Div([dbc.Button([html.I(className="fas fa-file-signature me-2"), "Run all and store signed results"], id="aud-run-signed",
                             color="primary", size="sm", n_clicks=0),
                  html.Span(" Each result is stored with its date and signed with the society's ledger key.", style={"fontSize": "12px", "color": "#777"}),
                  html.Div(id="aud-signed-msg", style={"fontSize": "12px", "marginTop": "6px"}),
                  html.Div(_stored_runs_table(sid))], className="mb-3"),
        html.Div(id="aud-toast"),
        *[_card(*c) for c in CHECKS],
        _instrument_verify_card(sid),
        dbc.Accordion([dbc.AccordionItem([
            html.P("Start at database/estatehub.sql (the schema is the source of truth), then the "
                   "legal_instrument_catalog, regime_rule_parameters and regime_rule_audit tables.",
                   style={"fontSize": "12px"}),
            html.Pre(REFERENCE, style={"whiteSpace": "pre-wrap", "fontSize": "12px"}),
        ], title="Reference: checks that run outside this page")], start_collapsed=True, className="mb-4"),
    ], className="portal-page")
