# app/dash_apps/callbacks/visitor_pass_callbacks.py
"""
Visitor Pass — Owner Portal

Owner pre-registers an expected visitor → creates a visitors row with
status='pending' and source='owner' → generates a VST QR code → renders a
printable gate pass. Security scans the QR at the gate and the two-actor
alert flow (trigger_visitor_alert → owner approves/denies) admits or
denies entry.

Frontend layout lives in portal_pages.py ("visitor_pass" tab). This module
owns every callback that touches the visitor-pass container.
"""

from __future__ import annotations

import dash_bootstrap_components as dbc
from dash import ALL, Input, Output, State, ctx, html, no_update
from dash.exceptions import PreventUpdate

from app.security.audit_context import (
    get_current_linked_id,
    get_current_society_id,
    get_current_user_role,
)
from app.security.authorization import Cap
from app.security.guards import require_session
from app.security.service_guard import require_action
from app.services.alert_service import create_walk_in_visitor, get_presumed_visitors
from app.services.qr_service import generate_qr_code
from database.db_manager import db
from app.utils.ux_toasts import success_toast


def _visitor_pass_form(society_id: int, apt_id: int) -> html.Div:
    """The create-visitor-pass form."""
    return dbc.Card([
        dbc.CardHeader([
            html.I(className="fas fa-user-plus me-2", style={"color": "#18794e"}),
            html.Strong("Register a New Visitor", style={"fontSize": "15px"}),
        ]),
        dbc.CardBody([
            dbc.Row([
                dbc.Col([
                    dbc.Label("Visitor Name *", style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-visitor-name", type="text",
                        placeholder="Full name of the visitor",
                        style={"fontSize": "13px"},
                    ),
                ], width=4),
                dbc.Col([
                    dbc.Label("Mobile", style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-visitor-mobile", type="text",
                        placeholder="+91 99999 99999",
                        style={"fontSize": "13px"},
                    ),
                ], width=3),
                dbc.Col([
                    dbc.Label("Purpose", style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-visitor-purpose", type="text",
                        placeholder="e.g. dinner, maintenance, courier",
                        style={"fontSize": "13px"},
                    ),
                ], width=3),
            ], className="g-2 mb-3"),
            dbc.Row([
                dbc.Col([
                    dbc.Label("Vehicle Number", style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-vehicle-number", type="text",
                        placeholder="MH 01 AB 1234 (optional)",
                        style={"fontSize": "13px"},
                    ),
                ], width=3),
                dbc.Col([
                    dbc.Label("Visit Date", style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-visit-date", type="date",
                        style={"fontSize": "13px"},
                    ),
                ], width=3),
                dbc.Col([
                    dbc.Label("Time From", style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-time-from", type="time",
                        style={"fontSize": "13px"},
                    ),
                ], width=3),
                dbc.Col([
                    dbc.Label("Time To", style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-time-to", type="time",
                        style={"fontSize": "13px"},
                    ),
                ], width=3),
            ], className="g-2 mb-3"),
            dbc.Row([
                dbc.Col([
                    dbc.Button(
                        [html.I(className="fas fa-save me-1"), "Create Pass"],
                        id="vp-create-btn", color="success", size="sm",
                        className="w-100", style={"borderRadius": "8px", "fontWeight": "600"},
                    ),
                ], width="auto"),
                dbc.Col([
                    dbc.Button(
                        [html.I(className="fas fa-undo me-1"), "Clear"],
                        id="vp-clear-btn", color="light", size="sm",
                        className="w-100", style={"borderRadius": "8px", "fontWeight": "600"},
                    ),
                ], width="auto"),
            ], className="g-2"),
            html.Div(id="vp-form-status", className="mt-2"),
        ]),
    ], className="mb-4")


def _visitor_pass_list(rows: list[dict]) -> html.Div:
    """Render the table of existing visitor passes."""
    if not rows:
        return dbc.Card([
            dbc.CardHeader([
                html.I(className="fas fa-list me-2", style={"color": "#18794e"}),
                html.Strong("Your Visitor Passes", style={"fontSize": "15px"}),
            ]),
            dbc.CardBody([
                html.P("No visitor passes yet. Create one above.", className="text-muted text-center mb-0",
                       style={"padding": "30px 0"}),
            ]),
        ])

    header = dbc.Thead(html.Tr([
        html.Th("Visitor", style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th("Mobile", style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th("Purpose", style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th("Vehicle", style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th("Date / Time", style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th("Status", style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th("QR Pass", style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th("Action", style={"fontSize": "12px", "fontWeight": "600"}),
    ]))

    status_colors = {
        "pending": "#f59e0b",
        "approved": "#10b981",
        "denied": "#ef4444",
        "entered": "#3b82f6",
        "exited": "#6b7280",
    }

    rows_html = []
    for r in rows:
        vid = r.get("id")
        status = r.get("status", "pending")
        color = status_colors.get(status, "#6b7280")
        vt = r.get("visit_time_from") or ""
        vtt = r.get("visit_time_to") or ""
        vd = r.get("visit_date") or ""
        dt_str = f"{vd} {vt}-{vtt}".strip() or "—"
        qr_payload = r.get("qr_payload") or ""
        qr_btn = dbc.Button(
            [html.I(className="fas fa-qrcode me-1"), "Pass"],
            id={"type": "vp-qr-btn", "visitor_id": vid},
            color="outline-primary", size="sm",
            disabled=not qr_payload,
            style={"borderRadius": "6px", "fontSize": "11px", "fontWeight": "600"},
        )
        rows_html.append(html.Tr([
            html.Td(r.get("name", "—"), style={"fontSize": "12px", "fontWeight": "600"}),
            html.Td(r.get("mobile") or "—", style={"fontSize": "12px"}),
            html.Td(r.get("purpose") or "—", style={"fontSize": "12px"}),
            html.Td(r.get("vehicle_number") or "—", style={"fontSize": "12px"}),
            html.Td(dt_str, style={"fontSize": "12px"}),
            html.Td(dbc.Badge(status.title(), color=color, style={"fontSize": "10px"})),
            html.Td(qr_btn),
            html.Td(
                dbc.Button(
                    [html.I(className="fas fa-trash me-1"), "Cancel"],
                    id={"type": "vp-cancel-btn", "visitor_id": vid},
                    color="danger", size="sm",
                    disabled=status not in ("pending",),
                    style={"borderRadius": "6px", "fontSize": "11px"},
                ) if status == "pending" else None,
            ),
        ]))

    return dbc.Card([
        dbc.CardHeader([
            html.I(className="fas fa-list me-2", style={"color": "#18794e"}),
            html.Strong("Your Visitor Passes", style={"fontSize": "15px"}),
        ]),
        dbc.CardBody([
            dbc.Table([header, html.Tbody(rows_html)], bordered=False, striped=True, hover=True,
                      size="sm", style={"fontSize": "12px"}),
        ]),
    ])


def _render_visitor_pass_page(society_id: int, apt_id: int) -> html.Div:
    """Full visitor-pass page: form + list."""
    rows = get_presumed_visitors(society_id) or []
    rows = [r for r in rows if r.get("apartment_id") == apt_id]
    return html.Div([
        _visitor_pass_form(society_id, apt_id),
        _visitor_pass_list(rows),
    ])


def _own_apartment_id() -> int | None:
    """The signed-in owner's apartment, from the SERVER session (users.linked_id). auth-store is client-editable,
    so it must never decide whose flat a pass is created for, listed for or cancelled for."""
    if get_current_user_role() != "apartment":
        return None
    try:
        return int(get_current_linked_id())
    except (TypeError, ValueError):
        return None


def _resolve_own_unit(*_a, **_k):
    return {"resource_id": None, "target_society_id": get_current_society_id(),
            "attributes": {"unit_id": _own_apartment_id()}}


def _resolve_pass_unit(*_a, **_k):
    """Owner of the pass being cancelled, looked up server-side from the clicked visitor id."""
    trig = ctx.triggered_id
    vid = trig.get("visitor_id") if isinstance(trig, dict) else None
    row = None
    if vid:
        row = db._execute("SELECT apartment_id FROM visitors WHERE id=%s AND society_id=%s",
                          (vid, get_current_society_id()), fetch_one=True)
    return {"resource_id": vid, "target_society_id": get_current_society_id(),
            "attributes": {"unit_id": (row or {}).get("apartment_id")}}


def _denied_create(_d):
    return (dbc.Alert("You can only create passes for your own flat.", color="danger", dismissable=True,
                      style={"fontSize": "12px"}), no_update, no_update)


def _denied_cancel(_d):
    return (no_update, dbc.Alert("You can only cancel passes for your own flat.", color="danger",
                                 dismissable=True, style={"fontSize": "12px"}), no_update)


def register_visitor_pass_callbacks(app):
    """Register all visitor-pass callbacks for the owner portal."""

    # ── 1. Page load: render form + list ────────────────────────────────────
    @app.callback(
        Output("visitor-pass-container", "children"),
        Input("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def render_visitor_pass_page(auth):
        society_id = get_current_society_id()
        apt_id = _own_apartment_id()
        if not society_id or not apt_id:
            return html.P("Owner profile incomplete.", style={"color": "#de5c52"})
        return _render_visitor_pass_page(society_id, int(apt_id))

    # ── 2. Create visitor pass ──────────────────────────────────────────────
    @app.callback(
        Output("vp-form-status", "children"),
        Output("visitor-pass-container", "children", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Input("vp-create-btn", "n_clicks"),
        State("vp-visitor-name", "value"),
        State("vp-visitor-mobile", "value"),
        State("vp-visitor-purpose", "value"),
        State("vp-vehicle-number", "value"),
        State("vp-visit-date", "value"),
        State("vp-time-from", "value"),
        State("vp-time-to", "value"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    @require_action(Cap.VISITOR_REGISTER, "visitor_pass", resolve=_resolve_own_unit, on_deny=_denied_create)
    def create_visitor_pass(n_clicks, name, mobile, purpose, vehicle_number,
                            visit_date, time_from, time_to, auth):
        if not n_clicks:
            raise PreventUpdate

        name = (name or "").strip()
        if not name:
            return dbc.Alert("Visitor name is required.", color="danger", dismissable=True,
                             style={"fontSize": "12px"}), no_update, no_update

        society_id = get_current_society_id()
        apt_id = _own_apartment_id()
        if not society_id or not apt_id:
            return dbc.Alert("Owner profile incomplete.", color="danger", dismissable=True,
                             style={"fontSize": "12px"}), no_update, no_update

        try:
            visitor_id, msg = create_walk_in_visitor(
                society_id=int(society_id),
                name=name,
                mobile=(mobile or "").strip() or None,
                purpose=(purpose or "").strip() or None,
                apartment_id=int(apt_id),
                vehicle_number=(vehicle_number or "").strip() or None,
                security_user_id=None,
            )
            if not visitor_id:
                return dbc.Alert(msg or "Failed to create visitor pass.", color="danger",
                                 dismissable=True, style={"fontSize": "12px"}), no_update, no_update

            # Save visit date/time
            db._execute(
                """UPDATE visitors SET source='owner', visit_date=COALESCE(%s, CURRENT_DATE),
                   visit_time_from=%s, visit_time_to=%s WHERE id=%s""",
                (visit_date, time_from, time_to, visitor_id),
            )

            # Generate QR code for the visitor
            qr_img_b64, qr_payload = generate_qr_code(int(society_id), "VST", int(visitor_id))
            db._execute(
                "UPDATE visitors SET qr_payload=%s WHERE id=%s",
                (qr_payload, visitor_id),
            )

            toast = success_toast(f"Visitor pass created for {name}.")
            return dbc.Alert(f"Pass created for {name}. QR generated.", color="success",
                             dismissable=True, style={"fontSize": "12px"}), \
                _render_visitor_pass_page(int(society_id), int(apt_id)), toast

        except Exception as e:  # noqa: BLE001
            return dbc.Alert(f"Failed: {e}", color="danger", dismissable=True,
                             style={"fontSize": "12px"}), no_update, no_update

    # ── 3. Clear form ──────────────────────────────────────────────────────
    @app.callback(
        Output("vp-visitor-name", "value", allow_duplicate=True),
        Output("vp-visitor-mobile", "value", allow_duplicate=True),
        Output("vp-visitor-purpose", "value", allow_duplicate=True),
        Output("vp-vehicle-number", "value", allow_duplicate=True),
        Output("vp-visit-date", "value", allow_duplicate=True),
        Output("vp-time-from", "value", allow_duplicate=True),
        Output("vp-time-to", "value", allow_duplicate=True),
        Output("vp-form-status", "children", allow_duplicate=True),
        Input("vp-clear-btn", "n_clicks"),
        prevent_initial_call=True,
    )
    @require_session
    def clear_visitor_form(n_clicks):
        if not n_clicks:
            raise PreventUpdate
        return ("", "", "", "", "", "", "", no_update)

    # ── 4. QR pass button → show QR image modal ────────────────────────────
    @app.callback(
        Output("vp-qr-modal", "is_open", allow_duplicate=True),
        Output("vp-qr-image-container", "children"),
        Output("vp-qr-details", "children"),
        Input({"type": "vp-qr-btn", "visitor_id": ALL}, "n_clicks"),
        Input("vp-qr-close", "n_clicks"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def show_qr_pass(n_clicks_list, n_close, auth):
        triggered = ctx.triggered_id
        if not triggered:
            raise PreventUpdate

        # Close button clicked
        if triggered == "vp-qr-close":
            return False, "", no_update

        if not any(n for n in (n_clicks_list or []) if n):
            raise PreventUpdate
        if not isinstance(triggered, dict):
            raise PreventUpdate
        visitor_id = triggered.get("visitor_id")
        if not visitor_id:
            raise PreventUpdate

        society_id = get_current_society_id()
        row = db._execute(
            """SELECT v.*, a.flat_number
               FROM visitors v
               LEFT JOIN apartments a ON a.id = v.apartment_id
               WHERE v.id=%s AND v.society_id=%s""",
            (visitor_id, society_id), fetch_one=True,
        ) or {}
        # A pass QR admits whoever shows it at the gate: only the flat that issued it (or gate/admin staff) may see it.
        if get_current_user_role() not in ("admin", "security") and row.get("apartment_id") != _own_apartment_id():
            return True, "", html.P("This pass belongs to another flat.", className="text-muted")
        qr_payload = row.get("qr_payload") or ""
        if not qr_payload:
            return True, "", html.P("QR code not available for this pass.", className="text-muted")

        img_b64 = _qr_b64(society_id, visitor_id)
        qr_img = html.Img(
            src=f"data:image/png;base64,{img_b64}" if img_b64 else "",
            style={"width": "180px", "height": "180px", "border": "1px solid #dee2e6",
                   "borderRadius": "8px", "marginBottom": "10px"},
        ) if img_b64 else html.P("QR image unavailable.", className="text-muted")

        details = html.Div([
            html.P(f"Visitor: {row.get('name', '—')}", style={"fontSize": "13px", "marginBottom": "4px"}),
            html.P(f"Flat: {row.get('flat_number', '—')}", style={"fontSize": "13px", "marginBottom": "4px"}),
            html.P(f"Purpose: {row.get('purpose', '—')}", style={"fontSize": "13px", "marginBottom": "4px"}),
            html.P(f"Vehicle: {row.get('vehicle_number', '—')}", style={"fontSize": "13px", "marginBottom": "4px"}),
            html.P(f"Date/Time: {row.get('visit_date') or '—'} "
                   f"{(row.get('visit_time_from') or '')}-{(row.get('visit_time_to') or '')}".strip(),
                   style={"fontSize": "13px", "marginBottom": "4px"}),
            html.P(f"Status: {row.get('status', 'pending').title()}",
                   style={"fontSize": "13px", "fontWeight": "600", "marginBottom": "8px"}),
            html.Small("Show this QR at the gate for entry.", className="text-muted"),
        ])

        return True, qr_img, details

    # ── 5. Cancel a pending pass ────────────────────────────────────────────
    @app.callback(
        Output("visitor-pass-container", "children", allow_duplicate=True),
        Output("vp-form-status", "children", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Input({"type": "vp-cancel-btn", "visitor_id": ALL}, "n_clicks"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    @require_action(Cap.VISITOR_REGISTER, "visitor_pass", resolve=_resolve_pass_unit, on_deny=_denied_cancel)
    def cancel_visitor_pass(n_clicks_list, auth):
        if not any(n for n in (n_clicks_list or []) if n):
            raise PreventUpdate
        triggered = ctx.triggered_id
        if not triggered or not isinstance(triggered, dict):
            raise PreventUpdate
        visitor_id = triggered.get("visitor_id")
        if not visitor_id:
            raise PreventUpdate

        society_id = get_current_society_id()
        apt_id = _own_apartment_id()
        if not society_id or not apt_id:
            return no_update, dbc.Alert("Owner profile incomplete.", color="danger",
                                        dismissable=True, style={"fontSize": "12px"}), no_update

        try:
            db._execute(
                "UPDATE visitors SET status='denied' WHERE id=%s AND society_id=%s AND apartment_id=%s AND status='pending'",
                (visitor_id, society_id, int(apt_id)),
            )
            toast = success_toast("Visitor pass cancelled.")
            return (
                _render_visitor_pass_page(int(society_id), int(apt_id)),
                dbc.Alert("Pass cancelled.", color="success", dismissable=True,
                          style={"fontSize": "12px"}),
                toast,
            )
        except Exception as e:  # noqa: BLE001
            return no_update, dbc.Alert(f"Failed: {e}", color="danger", dismissable=True,
                                        style={"fontSize": "12px"}), no_update

    print("  ✓ Visitor-pass callbacks registered")


def _qr_b64(society_id: int, visitor_id: int) -> str | None:
    """Regenerate QR base64 for display (caller already stored qr_payload)."""
    try:
        img_b64, _payload = generate_qr_code(society_id, "VST", visitor_id)
        return img_b64
    except Exception:  # noqa: BLE001
        return None
