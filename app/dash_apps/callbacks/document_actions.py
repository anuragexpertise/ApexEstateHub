# app/dash_apps/callbacks/document_actions.py
"""
Print / Save as PDF / Email for every printable document, built once.

A card (receipt, expense, NOC, agreement, event ticket, vendor pass, poll, 6 Statements) does two things:

    store, buttons = document_actions("receipt", spec, email_label="Email Receipt")

where `spec` comes from app/services/document_spec.py. That gives it a signed dcc.Store (id "<prefix>-doc") and the three buttons
(ids "<prefix>-btn-print|pdf|email"). callbacks/document_actions_callbacks.py then calls register_document_actions() once per
prefix, which wires:

  Print    clientside: opens the letterhead page and prints it once every picture has loaded (printWhenReady);
  Save PDF server:     verifies the token, draws the PDF with reportlab, downloads it;
  Email    clientside opens the shared "Email this document" modal (app_shell.py); its Send button is handled once, in
           document_actions_callbacks.py, which e-mails the same PDF as an attachment;
  after    server: when Print is used, sets last_printed_at and files the sealed archive copy of an NOC / Agreement.

Everything the server acts on is re-checked against the signed spec and the SERVER session; nothing the browser sends about who
or what society is trusted.
"""
from __future__ import annotations

import dash_bootstrap_components as dbc
from dash import Input, Output, State, dcc, html, no_update
from dash.exceptions import PreventUpdate

from app.dash_apps.callbacks.print_letterhead import LETTERHEAD_JS, clientside_iife
from app.security.audit_context import (
    get_current_society_id,
    get_current_user_id,
    get_current_user_role,
)
from app.security.guards import allow_during_setup, require_session
from app.security.stamp_scope import stamp_document
from app.services import document_delivery as dd
from app.services import document_spec

SINK = "doc-sink"                 # dummy clientside Output anchor (permanent shell layout)
STAMP_SINK = "doc-stamp-sink"     # dummy Output of the server-side stamp callbacks (must differ from SINK: see below)
DOWNLOAD = "doc-download"
EMAIL_MODAL, EMAIL_CTX, EMAIL_TO, EMAIL_STATUS = "doc-email-modal", "doc-email-ctx", "doc-email-to", "doc-email-status"

# ── the three buttons and the signed store ───────────────────────────────────────────────────────────────
_BUTTONS = (("print", "fa-print", "Print", "primary"),
            ("pdf", "fa-file-pdf", "Save as PDF", "danger"),
            ("email", "fa-envelope", None, "info"))


def document_store(prefix: str, spec: dict) -> dcc.Store:
    """The card's data: the spec plus its signature, bound to the signed-in user and the society."""
    return dcc.Store(id=f"{prefix}-doc", data=document_spec.sign_spec(spec, get_current_user_id()), storage_type="memory")


def document_action_buttons(prefix: str, email_label: str = "Email", *, disabled: bool = False, size: str | None = None,
                            bordered: bool = True, margin_top: str = "16px") -> html.Div:
    """Print / Save as PDF / Email buttons: one look for every document. `size` "sm" for the compact cards."""
    btns = []
    for action, icon, label, color in _BUTTONS:
        style = {"borderRadius": "10px", "fontWeight": "600"}
        if disabled:
            style.update({"opacity": "0.5", "cursor": "not-allowed"})
        btns.append(dbc.Button([html.I(className=f"fas {icon} me-2"), label or email_label], id=f"{prefix}-btn-{action}", n_clicks=0,
                               color=color, outline=True, size=size, disabled=disabled, style=style))
    style = {"display": "flex", "gap": "10px", "flexWrap": "wrap"}
    style["marginTop"] = margin_top
    if bordered:
        style.update({"paddingTop": "14px", "borderTop": "1px solid rgba(120,148,181,0.15)"})
    return html.Div(btns, style=style)


def document_actions(prefix: str, spec: dict, email_label: str = "Email", **button_kw):
    """(signed store, buttons) for a card."""
    return document_store(prefix, spec), document_action_buttons(prefix, email_label, **button_kw)


# ── browser side ────────────────────────────────────────────────────────────────────────────────────────────
_PRINT_JS = clientside_iife(LETTERHEAD_JS + r"""
function docPrint(n_clicks, token, edited) {
    var nu = window.dash_clientside.no_update;
    if (!n_clicks || !token || !token.spec) return nu;
    var s = token.spec;
    if (s.blocked) { alert(s.blocked); return nu; }
    var w = window.open('', '_blank');
    if (!w) { alert('Pop-up blocked - please allow pop-ups for this site.'); return nu; }
    w.document.write(buildLetterheadDoc({
        title: s.title,
        societyName: s.society_name, societyAddress: s.society_address,
        logoUrl: s.logo_url, backgroundUrl: s.background_url,
        signatureUrl: s.signature_url, secretaryName: s.secretary_name,
        qrUrl: s.qr_url, qrCaption: s.qr_caption,
        footer: s.footer, landscape: s.orientation === 'landscape',
        printWidth: s.width,
        bodyHtml: renderBlocks(s.blocks, edited),
    }));
    w.document.close();
    printWhenReady(w);
    return nu;
}
""", "docPrint")

_EMAIL_OPEN_JS = clientside_iife(r"""
function docEmailOpen(n_clicks, token, edited) {
    var nu = window.dash_clientside.no_update;
    if (!n_clicks || !token || !token.spec) return [nu, nu, nu, nu];
    var s = token.spec;
    if (s.blocked) { alert(s.blocked); return [nu, nu, nu, nu]; }
    return [true, {token: token, edited: (edited === undefined ? null : edited)}, s.email_to || '', ''];
}
""", "docEmailOpen")


def _setup_mark(flag: bool):
    """@allow_during_setup when the document must work before the Setup Wizard is finished (the Agreement)."""
    return allow_during_setup if flag else (lambda f: f)


def _verified(token):
    """The verified spec for the server session, or None. Never raises."""
    try:
        return document_spec.verify_spec(token, user_id=get_current_user_id(), society_id=get_current_society_id(),
                                         any_society=(get_current_user_role() == "master"))
    except document_spec.SpecError:
        return None


def register_document_actions(app, prefix: str, *, stamp: bool = False, text_input_id: str | None = None, during_setup: bool = False):
    """
    Wire the three buttons of one document type.

    stamp          the document has last_printed_at / last_emailed_at columns (spec["stamp"] names the row) and/or a sealed
                   archive copy (spec["archive"]): the server does that work after a Print click.
    text_input_id  id of the editable text box (NOC, Agreement); its value is sent along so Print shows the edit, and so the
                   server can use it for PDF / Email when the signed-in user is an administrator.
    during_setup   usable before the society has finished the Setup Wizard (the Agreement card is shown right after it).
    """
    states = [State(f"{prefix}-doc", "data")] + ([State(text_input_id, "value")] if text_input_id else [])

    app.clientside_callback(
        _PRINT_JS,
        Output(SINK, "data", allow_duplicate=True),
        Input(f"{prefix}-btn-print", "n_clicks"),
        *states,
        prevent_initial_call=True,
    )

    app.clientside_callback(
        _EMAIL_OPEN_JS,
        Output(EMAIL_MODAL, "is_open", allow_duplicate=True),
        Output(EMAIL_CTX, "data", allow_duplicate=True),
        Output(EMAIL_TO, "value", allow_duplicate=True),
        Output(EMAIL_STATUS, "children", allow_duplicate=True),
        Input(f"{prefix}-btn-email", "n_clicks"),
        *states,
        prevent_initial_call=True,
    )

    @app.callback(
        Output(DOWNLOAD, "data", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Input(f"{prefix}-btn-pdf", "n_clicks"),
        *states,
        prevent_initial_call=True,
    )
    @require_session
    @_setup_mark(during_setup)
    def _save_pdf(n_clicks, token, edited=None):
        if not n_clicks or not token:
            raise PreventUpdate
        try:
            _spec, name, pdf = dd.prepare_pdf(token, edited)
        except dd.DeliveryError as exc:
            return no_update, {"type": "error", "message": str(exc)}
        return dcc.send_bytes(pdf, name), no_update

    if stamp:
        # Server work that follows a Print click: set last_printed_at, and file the sealed copy of an NOC / Agreement.
        # A separate dummy Output from the clientside Print callback above: two callbacks with the same Inputs/States and the
        # same duplicate Output would hash to the same id and Dash would raise DuplicateCallback.
        @app.callback(
            Output(STAMP_SINK, "data", allow_duplicate=True),
            Input(f"{prefix}-btn-print", "n_clicks"),
            *states,
            prevent_initial_call=True,
        )
        @require_session
        @_setup_mark(during_setup)
        def _after_print(n_clicks, token, edited=None):
            if not n_clicks:
                return no_update
            spec = _verified(token) or {}
            st = None if spec.get("blocked") else spec.get("stamp")
            if st:
                try:
                    stamp_document(st["table"], st["id"], "last_printed_at")   # tenant + owner scope come from the server session
                except Exception as e:  # noqa: BLE001
                    print(f"{prefix} last_printed_at stamp error: {e}")
            if spec and not spec.get("blocked"):
                dd.archive_copy(spec, edited, "printed")
            return no_update
