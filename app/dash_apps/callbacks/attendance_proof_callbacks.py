# app/dash_apps/callbacks/attendance_proof_callbacks.py
"""Clock in with proof of presence: browser location (geofence) or a patrol QR / NFC tag. Who the employee is comes
from the session; the verification itself is employee_attendance.verify_proof."""
from __future__ import annotations

from dash import Input, Output, State, clientside_callback, no_update
from dash.exceptions import PreventUpdate

from app.security.audit_context import get_current_society_id, get_current_user_id
from app.security.guards import require_session

_GEO_JS = """
function(n) {
    if (!n) { return window.dash_clientside.no_update; }
    return new Promise(function(resolve) {
        if (!navigator.geolocation) { resolve({error: 'Location is not available on this device'}); return; }
        navigator.geolocation.getCurrentPosition(
            function(p) { resolve({lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy, t: Date.now()}); },
            function() { resolve({error: 'Location permission was denied', t: Date.now()}); },
            {enableHighAccuracy: true, timeout: 15000, maximumAge: 0});
    });
}
"""

def _finish(ok, msg):
    from app.dash_apps.pages.attendance_panel import attendance_status_block
    return (attendance_status_block(get_current_society_id(), get_current_user_id()),
            {"type": "success" if ok else "error", "message": msg})


def register_attendance_proof_callbacks(app):
    clientside_callback(_GEO_JS, Output("attendance-geo", "data"), Input("clock-in-geo-btn", "n_clicks"),
                        prevent_initial_call=True)

    @app.callback(
        Output("attendance-status", "children", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Input("attendance-geo", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def clock_in_with_location(geo):
        if not geo:
            raise PreventUpdate
        sid, uid = get_current_society_id(), get_current_user_id()
        if not sid or not uid:
            return no_update, {"type": "error", "message": "Session expired - please log in again"}
        if geo.get("error"):
            return no_update, {"type": "error", "message": geo["error"]}
        from app.services import employee_attendance as ea
        return _finish(*ea.clock_in(sid, uid, uid, method="geofence", lat=geo.get("lat"), lon=geo.get("lon"),
                                    accuracy=geo.get("acc")))

    @app.callback(
        Output("attendance-status", "children", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Input("clock-in-tag-btn", "n_clicks"),
        State("attendance-tag-input", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def clock_in_with_tag(n, payload):
        if not n:
            raise PreventUpdate
        sid, uid = get_current_society_id(), get_current_user_id()
        if not sid or not uid:
            return no_update, {"type": "error", "message": "Session expired - please log in again"}
        from app.services import employee_attendance as ea
        # an NFC-enabled point is recorded as 'nfc', any other patrol point as 'patrol'
        ok, msg = ea.clock_in(sid, uid, uid, method="nfc", patrol_payload=payload)
        if not ok and "not NFC-enabled" in msg:
            ok, msg = ea.clock_in(sid, uid, uid, method="patrol", patrol_payload=payload)
        return _finish(ok, msg)
