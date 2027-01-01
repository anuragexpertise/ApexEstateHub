# app/dash_apps/callbacks/visitor_pass_callbacks.py
"""
Visitor Pass — Owner Portal

Owner pre-registers an expected visitor → creates a visitors row with
status='approved', approved_by=<owner> and source='owner' → generates a VST QR
code. Security scans it at the gate and the visitor is admitted directly, only
inside the visit date/time window.

Frontend layout lives in portal_pages.py ("visitor_pass" tab). This module
owns every callback that touches the visitor-pass container.
"""

from __future__ import annotations

import dash_bootstrap_components as dbc
from dash import ALL, Input, Output, State, ctx, dcc, html, no_update
from dash.exceptions import PreventUpdate

from app.utils.i18n import tr
from app.security.audit_context import (
    get_current_linked_id,
    get_current_society_id,
    get_current_user_id,
    get_current_user_role,
)
from app.security.authorization import Cap
from app.security.guards import require_session
from app.security.service_guard import require_action
from app.services import visitor_flow as vf
from app.services.qr_service import generate_qr_code
from app.services.visitor_pass_service import create_visitor_pass as issue_pass
from app.services.visitor_ticket import render_ticket
from database.db_manager import db
from app.utils import today_ist
from app.utils.ux_toasts import success_toast


def _visitor_pass_form(society_id: int, apt_id: int) -> html.Div:
    """The create-visitor-pass form."""
    return dbc.Card([
        dbc.CardHeader([
            html.I(className="fas fa-user-plus me-2", style={"color": "#18794e"}),
            html.Strong(tr("Register a New Visitor"), style={"fontSize": "15px"}),
        ]),
        dbc.CardBody([
            dbc.Row([
                dbc.Col([
                    dbc.Label(tr("Visitor Name *"), style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-visitor-name", type="text",
                        placeholder=tr("Full name of the visitor"),
                        style={"fontSize": "13px"},
                    ),
                ], md=4, xs=12),
                dbc.Col([
                    dbc.Label(tr("Mobile"), style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-visitor-mobile", type="text",
                        placeholder="+91 99999 99999",
                        style={"fontSize": "13px"},
                    ),
                ], md=3, xs=12),
                dbc.Col([
                    dbc.Label(tr("Purpose"), style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-visitor-purpose", type="text",
                        placeholder=tr("e.g. dinner, maintenance, courier"),
                        style={"fontSize": "13px"},
                    ),
                ], md=3, xs=12),
            ], className="g-2 mb-3"),
            dbc.Row([
                dbc.Col([
                    dbc.Label(tr("Pass validity"), style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Select(id="vp-pass-type", value=vf.PASS_ONE_TIME,
                               options=[{"label": v, "value": k} for k, v in vf.PASS_TYPES.items()],
                               style={"fontSize": "13px"}),
                ], md=8, xs=12),
                dbc.Col([
                    dbc.Label(tr("Valid until (period only)"), style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(id="vp-valid-until", type="date", style={"fontSize": "13px"}),
                ], md=4, xs=12),
            ], className="mb-2"),
            dbc.Row([
                dbc.Col([
                    dbc.Label(tr("Vehicle Number"), style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-vehicle-number", type="text",
                        placeholder=tr("MH 01 AB 1234 (optional)"),
                        style={"fontSize": "13px"},
                    ),
                ], md=3, xs=12),
                dbc.Col([
                    dbc.Label(tr("Visit Date"), style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-visit-date", type="date",
                        style={"fontSize": "13px"},
                    ),
                ], md=3, xs=12),
                dbc.Col([
                    dbc.Label(tr("Time From"), style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-time-from", type="time",
                        style={"fontSize": "13px"},
                    ),
                ], md=3, xs=12),
                dbc.Col([
                    dbc.Label(tr("Time To"), style={"fontSize": "12px", "fontWeight": "600"}),
                    dbc.Input(
                        id="vp-time-to", type="time",
                        style={"fontSize": "13px"},
                    ),
                ], md=3, xs=12),
            ], className="g-2 mb-3"),
            dbc.Row([
                dbc.Col([
                    dbc.Button(
                        [html.I(className="fas fa-save me-1"), tr("Create Pass")],
                        id="vp-create-btn", color="success", size="sm",
                        className="w-100", style={"borderRadius": "8px", "fontWeight": "600"},
                    ),
                ], width="auto"),
                dbc.Col([
                    dbc.Button(
                        [html.I(className="fas fa-undo me-1"), tr("Clear")],
                        id="vp-clear-btn", color="light", size="sm",
                        className="w-100", style={"borderRadius": "8px", "fontWeight": "600"},
                    ),
                ], width="auto"),
            ], className="g-2"),
            html.Div(id="vp-form-status", className="mt-2"),
        ]),
    ], className="mb-4")


def _visitor_pass_list(rows: list[dict], title: str = "Your Visitor Passes") -> html.Div:
    """Render the table of existing visitor passes."""
    if not rows:
        return dbc.Card([
            dbc.CardHeader([
                html.I(className="fas fa-list me-2", style={"color": "#18794e"}),
                html.Strong(tr(title), style={"fontSize": "15px"}),
            ]),
            dbc.CardBody([
                html.P("No passes here. Use the form above to create one.", className="text-muted text-center mb-0",
                       style={"padding": "30px 0"}),
            ]),
        ])

    header = html.Thead(html.Tr([
        html.Th(tr("Visitor"), style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th(tr("Mobile"), style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th(tr("Purpose"), style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th(tr("Vehicle"), style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th(tr("Date / Time"), style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th(tr("Status"), style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th(tr("Gate pass"), style={"fontSize": "12px", "fontWeight": "600"}),
        html.Th(tr("Action"), style={"fontSize": "12px", "fontWeight": "600"}),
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
        hours = f"{str(vt)[:5] or '00:00'}–{str(vtt)[:5] or '23:59'}" if vt or vtt else ""
        dt_str = f"{vd} {hours}".strip() or "—"
        if vd and vf.is_reusable(r):
            dt_str = f"{dt_str} · {vf.describe(r)}"
        qr_payload = r.get("qr_payload") or ""
        qr_btn = dbc.Button(
            [html.I(className="fas fa-qrcode me-1"), tr("Gate pass")],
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
            html.Td(dbc.Badge(tr(status.title()), color=color, style={"fontSize": "10px"})),
            html.Td(qr_btn if status in ("pending", "approved", "entered") else "—"),
            html.Td(
                dbc.Button(
                    [html.I(className="fas fa-trash me-1"), tr("Stop") if status == "entered" else tr("Cancel")],
                    id={"type": "vp-cancel-btn", "visitor_id": vid},
                    color="danger", size="sm",
                    style={"borderRadius": "6px", "fontSize": "11px"},
                ) if status in ("pending", "approved") or (status == "entered" and vf.is_reusable(r)) else None,
            ),
        ]))

    return dbc.Card([
        dbc.CardHeader([
            html.I(className="fas fa-list me-2", style={"color": "#18794e"}),
            html.Strong(title, style={"fontSize": "15px"}),
        ]),
        dbc.CardBody([
            dbc.Table([header, html.Tbody(rows_html)], bordered=False, striped=True, hover=True,
                      size="sm", responsive=True, style={"fontSize": "12px"}),
        ]),
    ])


# key: (label, icon, colour, filter(row, today))
_TILES = {
    "today": ("Today’s visitors", "fa-calendar-day", "#18794e",
              lambda r, t: str(r.get("visit_date")) <= t <= str(r.get("valid_until") or r.get("visit_date"))
              and r.get("status") != "denied"),
    "upcoming": ("Upcoming", "fa-calendar-plus", "#1d74d8",
                 lambda r, t: str(r.get("visit_date")) > t and r.get("status") in ("pending", "approved")),
    "inside": ("Inside now", "fa-door-open", "#b45309",
               lambda r, t: r.get("status") == "entered"),
    "all": ("All passes", "fa-list", "#6b7280", lambda r, t: True),
}


def _pass_rows(society_id: int, apt_id: int) -> list[dict]:
    return db._execute(
        """SELECT id, name, mobile, purpose, vehicle_number, visit_date,
                  visit_time_from, visit_time_to, pass_type, valid_until, status, qr_payload
             FROM visitors
            WHERE society_id=%s AND apartment_id=%s AND source='owner'
            ORDER BY visit_date DESC, id DESC""",
        (society_id, apt_id), fetch_all=True,
    ) or []


def _filtered(rows: list[dict], key: str) -> list[dict]:
    today = today_ist().isoformat()
    return [r for r in rows if _TILES[key][3](r, today)]


def _tiles(rows: list[dict], active: str | None) -> html.Div:
    # Own ids (not kpi-card-div): these must not reach the shared drill-down router.
    cards = []
    for key, (label, icon, color, _f) in _TILES.items():
        cards.append(html.Div(
            html.Button([
                html.Div([
                    html.I(className=f"fas {icon}", style={"color": color, "marginRight": "8px"}),
                    html.Span(str(len(_filtered(rows, key))), className="kpi-num",
                              style={"fontWeight": "800", "color": "#15304f"}),
                ]),
                html.Div(tr(label), className="kpi-title", style={"fontWeight": "600", "marginTop": "4px"}),
            ], id={"type": "vp-kpi", "key": key}, n_clicks=0, type="button",
                **{"aria-pressed": "true" if key == active else "false"},
                style={"width": "100%", "textAlign": "left", "background": "#fff", "borderRadius": "12px",
                       "padding": "14px", "border": f"{2 if key == active else 1}px solid "
                                                     f"{color if key == active else '#e2e8f0'}",
                       "borderLeft": f"5px solid {color}"}),
            className="kpi-card",
        ))
    return html.Div(cards, className="kpi-row",
                    style={"gridTemplateColumns": "repeat(auto-fit, minmax(143px, 161px))",
                           "marginBottom": "20px"})


def _list_area(rows: list[dict], active: str | None):
    if not active:
        return html.P(tr("Select a card to see its passes."), className="text-muted", style={"fontSize": "13px"})
    return _visitor_pass_list(_filtered(rows, active)[:50], _TILES[active][0])


def _render_visitor_pass_page(society_id: int, apt_id: int, active: str | None = None) -> html.Div:
    """Full visitor-pass page: KPI tiles, form, and the list of the selected tile."""
    rows = _pass_rows(society_id, apt_id)
    active = active if active in _TILES else None
    return html.Div([
        dcc.Store(id="vp-filter", data=active),
        html.Div(_tiles(rows, active), id="vp-tiles"),
        _visitor_pass_form(society_id, apt_id),
        html.Div(_list_area(rows, active), id="vp-list"),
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
        # Must run when the tab inserts the container: auth-store does not change on a tab switch,
        # so preventing the initial call left the tab empty.
        prevent_initial_call=False,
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
        State("vp-pass-type", "value"),
        State("vp-valid-until", "value"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    @require_action(Cap.VISITOR_REGISTER, "visitor_pass", resolve=_resolve_own_unit, on_deny=_denied_create)
    def create_visitor_pass(n_clicks, name, mobile, purpose, vehicle_number,
                            visit_date, time_from, time_to, pass_type, valid_until, auth):
        if not n_clicks:
            raise PreventUpdate

        society_id = get_current_society_id()
        apt_id = _own_apartment_id()
        if not society_id or not apt_id:
            return dbc.Alert("Owner profile incomplete.", color="danger", dismissable=True,
                             style={"fontSize": "12px"}), no_update, no_update

        try:
            visitor_id, terms, msg = issue_pass(
                int(society_id), int(apt_id), get_current_user_id(), name,
                mobile=mobile, purpose=purpose, vehicle_number=vehicle_number,
                pass_type=pass_type, visit_date=visit_date, valid_until=valid_until,
                time_from=time_from, time_to=time_to,
            )
            if not visitor_id:
                return dbc.Alert(msg, color="danger", dismissable=True,
                                 style={"fontSize": "12px"}), no_update, no_update

            tile = "today" if terms["visit_date"] == today_ist() else "upcoming"
            return dbc.Alert(msg, color="success", dismissable=True, style={"fontSize": "12px"}), \
                _render_visitor_pass_page(int(society_id), int(apt_id), tile), success_toast(msg)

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
        Output("vp-pass-type", "value", allow_duplicate=True),
        Output("vp-valid-until", "value", allow_duplicate=True),
        Output("vp-form-status", "children", allow_duplicate=True),
        Input("vp-clear-btn", "n_clicks"),
        prevent_initial_call=True,
    )
    @require_session
    def clear_visitor_form(n_clicks):
        if not n_clicks:
            raise PreventUpdate
        return ("", "", "", "", "", "", "", vf.PASS_ONE_TIME, "", no_update)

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
            """SELECT v.id, v.apartment_id, v.name, v.status, v.qr_payload, v.vehicle_number,
                      v.visit_date, v.visit_time_from, v.visit_time_to, v.pass_type, v.valid_until,
                      a.flat_number, s.name AS society_name
                 FROM visitors v
                 JOIN societies s ON s.id = v.society_id
                 LEFT JOIN apartments a ON a.id = v.apartment_id
                WHERE v.id=%s AND v.society_id=%s""",
            (visitor_id, society_id), fetch_one=True,
        ) or {}
        # A pass QR admits whoever shows it at the gate: only the flat that issued it (or gate/admin staff) may see it.
        if get_current_user_role() not in ("admin", "security") and row.get("apartment_id") != _own_apartment_id():
            return True, "", html.P("This pass belongs to another flat.", className="text-muted")
        if row.get("status") not in ("pending", "approved", "entered") or not row.get("qr_payload"):
            return True, "", html.P("No ticket for this pass. It was cancelled, used or has no QR code.",
                                    className="text-muted")
        try:
            qr_img, _payload = generate_qr_code(int(society_id), "VST", int(visitor_id))
            ticket = render_ticket(row, qr_img)
        except Exception as e:  # noqa: BLE001
            print(f"visitor ticket error: {e}")
            return True, "", html.P("Could not create the ticket. Try again.", className="text-danger")

        image = html.Img(src=ticket, alt=f"Gate pass for {row.get('name')}",
                         style={"width": "100%", "maxWidth": "340px", "border": "1px solid #e2e8f0",
                                "borderRadius": "12px"})
        actions = html.Div([
            html.A([html.I(className="fas fa-download me-2"), "Download ticket"],
                   href=ticket, download=f"gate-pass-{row['id']}.png", className="btn btn-success"),
            html.P("Send the image to your guest on WhatsApp or any app. They don’t need an account.",
                   className="text-muted mt-2", style={"fontSize": "12px"}),
        ], style={"textAlign": "center"})
        return True, image, actions

    # ── 5. Cancel a pending pass ────────────────────────────────────────────
    @app.callback(
        Output("visitor-pass-container", "children", allow_duplicate=True),
        Output("vp-form-status", "children", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Input({"type": "vp-cancel-btn", "visitor_id": ALL}, "n_clicks"),
        State("vp-filter", "data"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    @require_action(Cap.VISITOR_REGISTER, "visitor_pass", resolve=_resolve_pass_unit, on_deny=_denied_cancel)
    def cancel_visitor_pass(n_clicks_list, active, auth):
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
            # Stopping a day/period pass while the guest is inside: no more re-entry, the exit scan closes it.
            db._execute(
                "UPDATE visitors SET pass_type='one_time', valid_until=NULL "
                "WHERE id=%s AND society_id=%s AND apartment_id=%s AND status='entered'",
                (visitor_id, society_id, int(apt_id)),
            )
            db._execute(
                "UPDATE visitors SET status='denied' WHERE id=%s AND society_id=%s AND apartment_id=%s AND status IN ('pending','approved')",
                (visitor_id, society_id, int(apt_id)),
            )
            toast = success_toast("Visitor pass cancelled.")
            return (
                _render_visitor_pass_page(int(society_id), int(apt_id), active),
                dbc.Alert("Pass cancelled.", color="success", dismissable=True,
                          style={"fontSize": "12px"}),
                toast,
            )
        except Exception as e:  # noqa: BLE001
            return no_update, dbc.Alert(f"Failed: {e}", color="danger", dismissable=True,
                                        style={"fontSize": "12px"}), no_update

    # ── 6. KPI tile → open its list (the form keeps what was typed) ────────
    @app.callback(
        Output("vp-tiles", "children"),
        Output("vp-list", "children"),
        Output("vp-filter", "data"),
        Input({"type": "vp-kpi", "key": ALL}, "n_clicks"),
        prevent_initial_call=True,
    )
    @require_session
    def open_pass_list(n_clicks_list):
        society_id, apt_id = get_current_society_id(), _own_apartment_id()
        trig = ctx.triggered_id
        if not any(n_clicks_list or []) or not isinstance(trig, dict) or not society_id or not apt_id:
            raise PreventUpdate
        key = trig.get("key")
        if key not in _TILES:
            raise PreventUpdate
        rows = _pass_rows(society_id, apt_id)
        return _tiles(rows, key), _list_area(rows, key), key

    print("  ✓ Visitor-pass callbacks registered")
