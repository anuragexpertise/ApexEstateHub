# app/dash_apps/callbacks/leave_callbacks.py
"""Avatar menu: In office / On leave for every committee bearer (President ... Working Committee member).

The switch sets the person's OWN seats on leave (committee_absences, source 'self'); while a Core principal is on leave the
Vice-President / Joint Secretary stands in for maker-checker purposes (fn_mc_effective_offices). Identity and society come from
the server session, never from auth-store. The menu is shown only to a login that holds an office today."""
from dash import Input, Output, State, no_update
from dash.exceptions import PreventUpdate

from app.security.audit_context import get_current_society_id, get_current_user_id
from app.security.guards import require_session

_HIDDEN = {"display": "none"}
_SHOWN = {"display": "inline-flex", "alignItems": "center"}


def _holds_office(society_id, user_id) -> bool:
    from database.db_manager import db
    return bool(db._execute(
        "SELECT 1 FROM committee_offices WHERE society_id = %s AND user_id = %s AND status = 'active' "
        "AND term_start <= (NOW() AT TIME ZONE 'Asia/Kolkata')::date "
        "AND (term_end IS NULL OR term_end >= (NOW() AT TIME ZONE 'Asia/Kolkata')::date)",
        (society_id, user_id), fetch_one=True))


def register_leave_callbacks(app):
    @app.callback(
        Output("hdr-office-menu", "style"),
        Output("hdr-leave-switch", "value"),
        Output("hdr-leave-switch", "label"),
        Input("url", "pathname"),
        Input("auth-store", "data"),
    )
    @require_session
    def show_leave_menu(_pathname, _auth):
        sid, uid = get_current_society_id(), get_current_user_id()
        if not sid or not uid or not _holds_office(sid, uid):
            return _HIDDEN, True, "In office"
        from app.services import maker_checker_service as mcs
        leave = mcs.on_leave(sid, uid)
        return _SHOWN, (not leave), ("On leave" if leave else "In office")

    @app.callback(
        Output("hdr-leave-msg", "children"),
        Output("hdr-leave-switch", "label", allow_duplicate=True),
        Input("hdr-leave-switch", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def set_leave(in_office):
        sid, uid = get_current_society_id(), get_current_user_id()
        if not sid or not uid:
            raise PreventUpdate
        from app.services import maker_checker_service as mcs
        if bool(in_office) == (not mcs.on_leave(sid, uid)):
            raise PreventUpdate                       # already in that state (the menu just loaded)
        ok, msg, leave = mcs.set_leave(sid, uid, leave=not in_office)
        return msg, ("On leave" if leave else "In office")
