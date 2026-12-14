# app/dash_apps/callbacks/concern_resolve_callbacks.py
"""
Resolve-with-evidence modal on the concern profile.

  mode "own"    Staff / Supervisor resolving their OWN assigned row.
  mode "behalf" Supervisor / Admin resolving for everyone still 'assigned'.

Role, user and society come from the Flask-Login session, never from the browser stores; the mode is only a
hint and is re-checked against the session role in app.services.concern_resolution.
"""
from __future__ import annotations

import base64
import logging

from dash import Input, Output, State, no_update
from dash.exceptions import PreventUpdate

from app.security.audit_context import (
    get_current_society_id,
    get_current_user_id,
    get_current_user_role,
)
from app.security.guards import require_session
from app.services import concern_resolution as cr
from database.db_manager import db

log = logging.getLogger(__name__)
SELF_ROLE_CODE = {"staff": "STF", "supervisor": "SPV"}


def decode_upload(contents) -> bytes | None:
    """dcc.Upload 'data:<mime>;base64,<data>' -> bytes (None when empty/garbled)."""
    if not contents or "," not in contents:
        return None
    try:
        return base64.b64decode(contents.split(",", 1)[1], validate=False)
    except Exception:  # noqa: BLE001
        return None


def register_concern_resolve_callbacks(app):
    @app.callback(
        Output("concern-resolve-modal", "is_open", allow_duplicate=True),
        Output("concern-resolve-store", "data", allow_duplicate=True),
        Output("concern-resolve-remark", "value"),
        Output("concern-resolve-error", "children"),
        Input("profile-action-trigger", "data"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def open_resolve_modal(trigger_data, auth):
        if not isinstance(trigger_data, dict) or trigger_data.get("action") != "open_resolve_modal":
            raise PreventUpdate
        params = trigger_data.get("params") or {}
        if not params.get("concern_id"):
            raise PreventUpdate
        mode = "behalf" if params.get("mode") == "behalf" else "own"
        return True, {"concern_id": int(params["concern_id"]), "mode": mode}, "", ""

    @app.callback(
        Output("concern-resolve-modal", "is_open", allow_duplicate=True),
        Input("close-concern-resolve-modal", "n_clicks"),
        prevent_initial_call=True,
    )
    @require_session
    def close_resolve_modal(n):
        if not n:
            raise PreventUpdate
        return False

    @app.callback(
        Output("concern-resolve-photo-name", "children"),
        Input("concern-resolve-photo", "filename"),
        prevent_initial_call=True,
    )
    @require_session
    def show_photo_name(name):
        return f"Selected: {name}" if name else ""

    @app.callback(
        Output("concern-resolve-modal", "is_open", allow_duplicate=True),
        Output("concern-resolve-error", "children", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Output("drill-content", "children", allow_duplicate=True),
        Output("drill-breadcrumb", "children", allow_duplicate=True),
        Input("concern-resolve-submit-btn", "n_clicks"),
        State("concern-resolve-store", "data"),
        State("concern-resolve-remark", "value"),
        State("concern-resolve-photo", "contents"),
        State("auth-store", "data"),
        State("drilldown-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def submit_resolve(n, store, remark, contents, auth, drill_store):
        if not n:
            raise PreventUpdate
        store = store or {}
        concern_id = store.get("concern_id")
        sid = get_current_society_id()
        uid = get_current_user_id()
        role = get_current_user_role()
        if not concern_id or not sid or not uid:
            return False, "", {"type": "warning", "message": "No concern selected."}, no_update, no_update
        photo = decode_upload(contents)
        if store.get("mode") == "behalf":
            ok, msg = cr.resolve_on_behalf(int(concern_id), sid, uid, role, remark, photo)
        else:
            ok, msg = cr.resolve_own(int(concern_id), sid, SELF_ROLE_CODE.get(role), uid, remark, photo)
        if not ok:
            return True, msg, no_update, no_update, no_update
        _notify(int(concern_id), sid, role, store.get("mode"))
        from app.dash_apps.callbacks.drilldown_callbacks import _render_current
        content, breadcrumb, _err = _render_current(dict(drill_store or {}, refresh=True), auth or {})
        return False, "", {"type": "success", "message": msg}, content, breadcrumb


def _notify(concern_id, sid, role, mode):
    try:
        from app.services import push_service as PushService
        row = db._execute("SELECT apartment_id, concern_type FROM concerns WHERE id=%s AND society_id=%s",
                          (concern_id, sid), fetch_one=True)
        if row:
            label = "Supervisor" if role == "supervisor" else ("Admin" if role == "admin" else "Staff")
            PushService.notify_concern_resolved_by_team(sid, row.get("apartment_id"), row.get("concern_type"), label)
    except Exception:  # noqa: BLE001
        log.exception("notify_concern_resolved failed (concern_id=%s)", concern_id)
