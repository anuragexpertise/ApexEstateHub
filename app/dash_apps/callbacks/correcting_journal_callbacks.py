# app/dash_apps/callbacks/correcting_journal_callbacks.py
"""Correcting journals (Managing Committee tab). Society and user come from the server session only; the database
(fn_cj_*) decides who may prepare, approve or reject, and the service re-asks for the approver's own password."""
import dash_bootstrap_components as dbc
from datetime import date as _date

from dash import ALL, Input, Output, State, ctx, dcc, no_update

from app.dash_apps.pages import correcting_journals_page as pg
from app.security.audit_context import get_current_society_id, get_current_user_id, get_current_user_role
from app.security.guards import require_session
from app.services import correcting_journal_service as cjs
from app.services import journal_register as jr

P = pg.P


def _alert(msg, color):
    return dbc.Alert(msg, color=color, dismissable=True, style={"borderRadius": "8px", "fontSize": "13px"})


def _who():
    """((society_id, user_id), None) for an admin-portal session, else (None, alert)."""
    sid, uid = get_current_society_id(), get_current_user_id()
    if get_current_user_role() != "admin" or not sid or not uid:
        return None, _alert("Admin portal login required.", "danger")
    return (int(sid), int(uid)), None


def register_correcting_journal_callbacks(app):
    fields = [State(f"{P}-{k}-{i}", "value") for i in range(pg.ROWS) for k in ("side", "acc", "flat", "amt")]

    @app.callback(Output(f"{P}-toast", "children", allow_duplicate=True), Output(f"{P}-body", "children", allow_duplicate=True),
                  Input(f"{P}-prepare", "n_clicks"), State(f"{P}-date", "date"), State(f"{P}-reason", "value"),
                  State(f"{P}-ref", "value"), *fields, prevent_initial_call=True)
    @require_session
    def cj_prepare(n, date, reason, ref, *vals):
        if not n:
            return no_update, no_update
        who, err = _who()
        if err:
            return err, no_update
        sid, uid = who
        raw = [{"side": vals[i * 4], "acc_id": vals[i * 4 + 1], "entity_id": vals[i * 4 + 2], "amount": vals[i * 4 + 3]} for i in range(pg.ROWS)]
        try:
            cid = cjs.prepare(sid, uid, date, reason, ref, raw)
        except cjs.CorrectionRefused as exc:
            return _alert(str(exc), "danger"), no_update
        return _alert(f"Journal #{cid} is waiting for the President or Secretary to approve it.", "success"), pg.body(sid, uid)

    @app.callback(Output(f"{P}-toast", "children", allow_duplicate=True), Output(f"{P}-body", "children", allow_duplicate=True),
                  Input(f"{P}-advance", "n_clicks"), prevent_initial_call=True)
    @require_session
    def cj_advance(n):
        if not n:
            return no_update, no_update
        who, err = _who()
        if err:
            return err, no_update
        sid, uid = who
        try:
            cid = cjs.prepare_advance_credit_fix(sid, uid)
        except cjs.CorrectionRefused as exc:
            return _alert(str(exc), "danger"), no_update
        return _alert(f"Advance-credit correction #{cid} is waiting for approval.", "success"), pg.body(sid, uid)

    @app.callback(Output(f"{P}-toast", "children", allow_duplicate=True), Output(f"{P}-body", "children", allow_duplicate=True),
                  Input({"type": "cj-approve", "id": ALL}, "n_clicks"), Input({"type": "cj-reject", "id": ALL}, "n_clicks"),
                  State({"type": "cj-pw", "id": ALL}, "value"), State({"type": "cj-note", "id": ALL}, "value"),
                  State({"type": "cj-pw", "id": ALL}, "id"), prevent_initial_call=True)
    @require_session
    def cj_decide(_a, _r, pws, notes, ids):
        trig = ctx.triggered_id
        if not trig or not ctx.triggered[0].get("value"):
            return no_update, no_update
        who, err = _who()
        if err:
            return err, no_update
        sid, uid = who
        idx = next((i for i, x in enumerate(ids) if x["id"] == trig["id"]), None)
        if idx is None:
            return no_update, no_update
        approve = trig["type"] == "cj-approve"
        try:
            j = cjs.decide(sid, int(trig["id"]), uid, approve, pws[idx], notes[idx])
        except cjs.CorrectionRefused as exc:
            return _alert(str(exc), "danger"), no_update
        msg = f"Journal #{trig['id']} approved and posted to the ledger." if approve else f"Journal #{trig['id']} rejected."
        return _alert(msg, "success"), pg.body(sid, uid)


    def _period(start, end):
        try:
            a, b = _date.fromisoformat(str(start)[:10]), _date.fromisoformat(str(end)[:10])
        except (TypeError, ValueError):
            return None
        return (a, b) if a <= b else None

    def _viewer():
        """((society_id, user_id), None) for an admin-portal login that holds a Core seat, else (None, alert)."""
        who, err = _who()
        if err:
            return None, err
        if not cjs.may_view(*who):
            return None, _alert("Only the President, Secretary or Treasurer can open the journal register.", "danger")
        return who, None

    @app.callback(Output(f"{P}-reg-out", "children"), Input(f"{P}-reg-show", "n_clicks"),
                  State(f"{P}-reg-range", "start_date"), State(f"{P}-reg-range", "end_date"), prevent_initial_call=True)
    @require_session
    def cj_register_show(n, start, end):
        if not n:
            return no_update
        who, err = _viewer()
        if err:
            return err
        per = _period(start, end)
        if not per:
            return _alert("Pick a start date that is not after the end date.", "warning")
        return pg.register_view(jr.fetch(who[0], *per))

    @app.callback(Output(f"{P}-reg-dl", "data"), Output(f"{P}-reg-out", "children", allow_duplicate=True),
                  Input(f"{P}-reg-xlsx", "n_clicks"), State(f"{P}-reg-range", "start_date"), State(f"{P}-reg-range", "end_date"),
                  prevent_initial_call=True, running=[(Output(f"{P}-reg-xlsx", "disabled"), True, False)])
    @require_session
    def cj_register_xlsx(n, start, end):
        if not n:
            return no_update, no_update
        who, err = _viewer()
        if err:
            return no_update, err
        per = _period(start, end)
        if not per:
            return no_update, _alert("Pick a start date that is not after the end date.", "warning")
        from app.services.bill_documents import _society
        from database.db_manager import db
        name = (_society(db, who[0]).get("name") or "Society")
        data = jr.to_xlsx(jr.fetch(who[0], *per), name, *per)
        return dcc.send_bytes(data, f"Journal_register_{per[0]}_{per[1]}.xlsx"), no_update
