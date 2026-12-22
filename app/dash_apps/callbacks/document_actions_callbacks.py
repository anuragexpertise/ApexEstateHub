# app/dash_apps/callbacks/document_actions_callbacks.py
"""
Registers Print / Save as PDF / Email for every document type, plus the one shared "Email this document" dialog.

The per-document modules this replaces (receipt, expense, NOC, agreement, event ticket, vendor pass, 6 Statements, and the print
block of poll) each carried their own copy of the same three callbacks. Now a document type is one row in DOCUMENT_KINDS and the
buttons come from document_actions.document_action_buttons().

Permanent layout (app_shell.py) must hold: dcc.Store "doc-sink" and "doc-stamp-sink", dcc.Download "doc-download", dcc.Store
"doc-email-ctx" and the dbc.Modal "doc-email-modal" with "doc-email-to", "doc-email-status", "doc-email-cancel", "doc-email-send".
"""
from __future__ import annotations

import dash_bootstrap_components as dbc
from dash import Input, Output, State, dcc, no_update
from dash.exceptions import PreventUpdate

# The module (not its names) is imported: the loader calls every top-level register_* in this file with the app.
from app.dash_apps.callbacks import document_actions as da
from app.security.guards import allow_during_setup, require_session
from app.security.stamp_scope import stamp_document
from app.services import document_delivery as dd

# prefix -> options of document_actions.register_document_actions()
DOCUMENT_KINDS: dict[str, dict] = {
    "receipt":      {"stamp": True},
    "invoice":      {},
    "demand":       {},
    "expense":      {"stamp": True},
    "noc":          {"stamp": True, "text_input_id": "noc-textarea"},
    "agreement":    {"stamp": True, "text_input_id": "agreement-textarea", "during_setup": True},
    "event-ticket": {"stamp": True},
    "vendor-pass":  {},
    "poll":         {},
    "fin-stmt":     {},
}


def register_document_actions_callbacks(app):
    for prefix, opts in DOCUMENT_KINDS.items():
        da.register_document_actions(app, prefix, **opts)

    # Cancel: a plain clientside close.
    app.clientside_callback(
        "function(n) { return n ? false : window.dash_clientside.no_update; }",
        Output(da.EMAIL_MODAL, "is_open", allow_duplicate=True),
        Input("doc-email-cancel", "n_clicks"),
        prevent_initial_call=True,
    )

    @app.callback(
        Output("toast-store", "data", allow_duplicate=True),
        Output(da.EMAIL_MODAL, "is_open", allow_duplicate=True),
        Output(da.EMAIL_STATUS, "children", allow_duplicate=True),
        Output(da.DOWNLOAD, "data", allow_duplicate=True),
        Input("doc-email-send", "n_clicks"),
        State(da.EMAIL_CTX, "data"),
        State(da.EMAIL_TO, "value"),
        prevent_initial_call=True,
    )
    @require_session
    @allow_during_setup          # the Agreement is e-mailed right after the Setup Wizard; the signed token is what authorises it
    def send_document_email(n_clicks, ctx, to_addr):
        if not n_clicks or not isinstance(ctx, dict):
            raise PreventUpdate
        try:
            res = dd.email_document(ctx.get("token"), ctx.get("edited"), to_addr)
        except dd.DeliveryError as exc:
            return no_update, no_update, dbc.Alert(str(exc), color="danger", className="py-2 mb-0 mt-2"), no_update
        spec = res["spec"]
        if not res["sent"]:
            # No SMTP host on this server: give the person the PDF instead of a dead end.
            return ({"type": "info", "message": "E-mail is not set up on this server, so the PDF was downloaded instead."},
                    False, "", dcc.send_bytes(res["pdf"], res["name"]))
        st = spec.get("stamp")
        if st:
            try:
                stamp_document(st["table"], st["id"], "last_emailed_at")       # set only after the server accepted the e-mail
            except Exception as e:  # noqa: BLE001
                print(f"{spec.get('kind')} last_emailed_at stamp error: {e}")
        return {"type": "success", "message": f"{spec.get('title') or 'Document'} e-mailed to {res['to']}."}, False, "", no_update

    print("  OK Document actions registered (Print / PDF / Email: " + ", ".join(DOCUMENT_KINDS) + ")")
