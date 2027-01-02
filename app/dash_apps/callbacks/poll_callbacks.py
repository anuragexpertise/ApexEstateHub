import logging

from dash import Input, Output, State, html, no_update

import app.services.push_service as PushService
from app.dash_apps.callbacks.card_catalogue_callbacks import invalidate_kpi_cache
from app.security.audit_context import (
    get_current_society_id,
    get_current_user_id,
    get_current_user_role,
)
from app.security.authorization import Cap
from app.security.guards import require_session
from app.security.service_guard import audit_event, authorize_resource, blocks, check
from app.utils import now_ist
from app.utils.ux_toasts import error_toast
from database.db_manager import db

logger = logging.getLogger(__name__)

"""
Poll callbacks
==============
2026-08: this module used to own the whole Poll UI (list container,
detail view, vote handling, declare/close action buttons, results
view) via bespoke callbacks bound to poll_page.py's hand-built DOM.
Once portal_pages.py's "polls"/"admin_polls" tab moved to the generic
KPI -> List -> Profile drill panel (same as Concerns/Events), all of
that became dead code — the callbacks below (load_polls_list,
load_poll_detail, render_poll_detail, handle_vote, go_to_create_poll,
handle_poll_action, refresh_poll_results) targeted containers
("polls-list-container", "poll-detail-store", "poll-action-store",
"poll-results-container", "create-poll-btn") that were never rendered
again, so they silently stopped firing:
  - Poll auto-expiry (fn_declare_expired_polls) and the "ending soon"
    push reminder stopped running — now restored in loaders.py's
    polls list loader, which fires every time list_polls renders.
  - Voting is now handled inline on the profile card (poll-vote-btn,
    see drilldown_callbacks.py handle_poll_vote).
  - Declare Results / Close Poll are now profile-action buttons
    (see drilldown_callbacks.py's action == "declare_results" /
    "close_poll" branches), tenant-scoped and status-guarded.

Only the Create/Edit Poll form callbacks below are still reachable
(the form itself is rendered by drilldown_callbacks.py intercepting
card_id in ("form_poll_new", "form_poll_edit") — see poll_page.py).
"""



def parse_custom_weights(text, flat_ids):
    """Parse the custom-weights box: one 'FLAT=weight' (or 'FLAT: weight') per line.

    flat_ids maps flat number -> apartment id. Returns ({apartment_id (str): weight}, None) or (None, message).
    Every active flat needs a weight; unknown flats, repeats, and non-numeric or negative weights are refused."""
    out = {}
    for n, raw in enumerate((text or "").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        sep = "=" if "=" in line else ":" if ":" in line else None
        if sep is None:
            return None, f"Line {n}: write it as FLAT=weight, for example A-101=2"
        flat, _, w = line.partition(sep)
        flat = flat.strip()
        if flat not in flat_ids:
            return None, f"Line {n}: '{flat}' is not an active flat of this society"
        try:
            weight = float(w.strip())
        except ValueError:
            return None, f"Line {n}: the weight for {flat} must be a number"
        if weight < 0:
            return None, f"Line {n}: the weight for {flat} cannot be negative"
        if str(flat_ids[flat]) in out:
            return None, f"Line {n}: {flat} appears twice"
        out[str(flat_ids[flat])] = weight
    missing = sorted(f for f, i in flat_ids.items() if str(i) not in out)
    if missing:
        return None, "No weight for: " + ", ".join(missing[:8]) + (" ..." if len(missing) > 8 else "")
    if sum(out.values()) <= 0:
        return None, "The weights add up to zero"
    return out, None


def _require_auth(auth_data=None, required_role=None):
    """Resolve the caller from the SERVER session, never from auth-store.

    `auth_data` (the browser's auth-store) is accepted only so existing call
    sites keep their signature; it is ignored. Before this fix, role and
    society_id were read straight from that client-editable store, so anyone
    who edited it in devtools could create or edit polls in another society.
    """
    user_id = get_current_user_id()
    society_id = get_current_society_id()
    if not user_id or not society_id:
        return None, None, html.Div([
            html.I(className="fas fa-exclamation-triangle me-2", style={"color": "#f39c12"}),
            "Please log in to access this feature.",
        ], className="alert alert-warning mt-2")
    if required_role and get_current_user_role() != required_role:
        return None, None, html.Div([
            html.I(className="fas fa-lock me-2", style={"color": "#e74c3c"}),
            "You do not have permission to perform this action.",
        ], className="alert alert-danger mt-2")
    return user_id, society_id, None


def _denied_alert():
    return html.Div([
        html.I(className="fas fa-lock me-2", style={"color": "#e74c3c"}),
        "You do not have permission to perform this action.",
    ], className="alert alert-danger mt-2")


def normalise_vote_basis(open_to, vote_basis):
    """(vote_basis, error) for a NEW poll. WC (committee) is always one vote per flat; a GBM poll (GBM ALL, GBM No Due)
    is counted by undivided interest (the default) or flat area, and by nothing else from this screen."""
    from app.dash_apps.pages.poll_page import GBM_VOTE_BASES
    if (open_to or "no_dues") == "committee":
        return "apartment", None
    if not vote_basis or vote_basis == "apartment":
        return "undivided_interest", None            # the screen's default; the old one-vote default is not offered for GBM
    if vote_basis not in GBM_VOTE_BASES:
        return None, "A GBM poll is counted by undivided interest or by flat area."
    return vote_basis, None


def register_poll_callbacks(app):

    @app.callback(
        Output("poll-vote-basis", "options"),
        Output("poll-vote-basis", "value"),
        Input("poll-open-to", "value"),
        State("poll-vote-basis", "value"),
        State("poll-edit-id", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def vote_basis_follows_kind(open_to, current, poll_id):
        """GBM ALL / GBM No Due offer the undivided-interest / area toggle; WC is locked to one vote per flat."""
        from app.dash_apps.pages.poll_page import vote_basis_choices
        if poll_id:                                    # an existing poll's basis never changes
            return no_update, no_update
        options, value, _locked = vote_basis_choices(open_to, current)
        return options, value

    @app.callback(
        Output("poll-extra-choices", "style"),
        Input("poll-choice-count", "value"),
        prevent_initial_call=False,
    )
    @require_session
    def toggle_extra_choices(choice_count):
        choice_count = choice_count or 2
        if choice_count >= 3:
            return {"display": "flex"}
        return {"display": "none"}

    @app.callback(
        Output("poll-create-result", "children"),
        Input("poll-create-btn", "n_clicks"),
        State("poll-edit-id", "value"),
        State("poll-title-input", "value"),
        State("poll-desc-input", "value"),
        State("poll-choice-count", "value"),
        State("poll-choice-1", "value"),
        State("poll-choice-2", "value"),
        State("poll-choice-3", "value"),
        State("poll-choice-4", "value"),
        State("poll-choice-5", "value"),
        State("poll-ends-at", "value"),
        State("poll-open-to", "value"),
        State("poll-vote-basis", "value"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def save_poll(n_clicks, poll_id, title, description, choice_count,
                  c1, c2, c3, c4, c5, ends_at, open_to, vote_basis, auth_data):
        """Handles both Create Poll (poll_id empty) and Edit Poll
        (poll_id set — the hidden field from poll_page.poll_form)."""
        _user_id, society_id, auth_error = _require_auth(auth_data, required_role="admin")
        if auth_error:
            return auth_error
        if not n_clicks:
            return no_update
        if not title:
            return html.Div("Enter a poll title.", className="alert alert-warning")
        choice_count = choice_count or 2
        choices = [c1 or '', c2 or '', c3 or '', c4 or '', c5 or '']
        is_edit = bool(poll_id)

        # Action-level authorization (RWA3 WP4). `_require_auth` above is the
        # legacy portal gate; this is the capability check, and for an edit the
        # poll is first resolved INSIDE the caller's own society so a forged
        # poll-edit-id can never address another tenant's poll.
        if is_edit:
            try:
                _pid = int(poll_id)
            except (TypeError, ValueError):
                return _denied_alert()
            _decision, _row = authorize_resource(Cap.POLL_MANAGE, "poll", "polls", _pid)
        else:
            _decision = check(Cap.POLL_MANAGE, "poll", target_society_id=society_id)
        if blocks(_decision):
            return _denied_alert()

        import datetime as _dt
        if ends_at:
            try:
                _naive = _dt.datetime.strptime(ends_at, "%Y-%m-%dT%H:%M")  # noqa: DTZ007
                # The picker gives IST wall-clock time and polls.ends_at stores exactly that.
                if _naive <= now_ist().replace(tzinfo=None):
                    return html.Div([
                        html.I(className="fas fa-exclamation-triangle me-2", style={"color": "#e59620"}),
                        "Poll end time must be in the future.",
                    ], className="alert alert-warning mt-2")
                ends_at = _naive.strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                return html.Div([
                    html.I(className="fas fa-exclamation-triangle me-2", style={"color": "#e59620"}),
                    "Enter a valid poll end date and time.",
                ], className="alert alert-warning mt-2")

        def _publish_schedule_update():
            try:
                from app.services.redis_broker import _REDIS_URL, redis_sync
                if redis_sync and _REDIS_URL:
                    r = redis_sync.Redis.from_url(_REDIS_URL, socket_timeout=2)
                    r.publish("poll_schedule_update", '{"type":"message"}')
                    r.close()
            except Exception as e:  # noqa: BLE001
                logger.error(f"Failed to publish schedule update: {e}")

        try:
            if is_edit:
                result = db._execute(
                    "SELECT fn_edit_poll(%s::INT, %s::INT, %s::VARCHAR(200), %s::TEXT, "
                    "%s::SMALLINT, %s::VARCHAR(100), %s::VARCHAR(100), %s::VARCHAR(100), "
                    "%s::VARCHAR(100), %s::VARCHAR(100), %s::TIMESTAMP) AS ok",
                    (int(poll_id), society_id, title, description, choice_count,
                     choices[0], choices[1], choices[2], choices[3], choices[4],
                     ends_at or None),
                    fetch_one=True
                )
                ok = bool((result or {}).get("ok"))
                if not ok:
                    return html.Div([
                        html.I(className="fas fa-exclamation-triangle me-2", style={"color": "#e59620"}),
                        "Poll couldn't be updated — it may already have votes, or be closed.",
                    ], className="alert alert-warning mt-2")
                audit_event("poll.edit", "poll", poll_id,
                            after={"title": title, "choice_count": choice_count, "ends_at": ends_at},
                            permission_used=Cap.POLL_MANAGE)
                _publish_schedule_update()
                invalidate_kpi_cache()
                return html.Div([
                    html.I(className="fas fa-check-circle me-2", style={"color": "#2ecc71"}),
                    f"Poll '{title}' updated successfully.",
                ], className="alert alert-success mt-2")

            vote_basis, basis_err = normalise_vote_basis(open_to, vote_basis)
            if basis_err:
                return html.Div(basis_err, className="alert alert-warning mt-2")

            result = db._execute(
                "SELECT fn_create_poll(%s::INT, %s::VARCHAR(200), %s::TEXT, "
                "%s::SMALLINT, %s::VARCHAR(100), %s::VARCHAR(100), %s::VARCHAR(100), "
                "%s::VARCHAR(100), %s::VARCHAR(100), %s::TIMESTAMP, %s::VARCHAR(20), %s::VARCHAR(20)) AS poll_id",
                (society_id, title, description, choice_count,
                 choices[0], choices[1], choices[2], choices[3], choices[4],
                 ends_at or None, open_to or 'no_dues', vote_basis or 'apartment'),
                fetch_one=True
            )
            new_poll_id = result["poll_id"] if result else None
            audit_event("poll.create", "poll", new_poll_id,
                        after={"title": title, "choice_count": choice_count,
                               "open_to": open_to or "no_dues", "ends_at": ends_at},
                        permission_used=Cap.POLL_MANAGE)
            try:
                PushService.notify_poll_created(society_id, title)
            except Exception as e:  # noqa: BLE001
                logger.error(f"Poll creation push notify failed: {e}")
            _publish_schedule_update()
            invalidate_kpi_cache()
            return html.Div([
                html.I(className="fas fa-check-circle me-2", style={"color": "#2ecc71"}),
                f"Poll '{title}' created successfully! (ID: {new_poll_id})",
            ], className="alert alert-success mt-2")
        except Exception as e:  # noqa: BLE001
            logger.error(f"Error saving poll (edit={is_edit}): {e}")
            return html.Div(error_toast(e, "Unable to save this poll. Please try again.")["message"], className="alert alert-danger mt-2")

    app.clientside_callback(
        """
        function(n) {
            if (!n) return window.dash_clientside.no_update;
            var fields = ['poll-edit-id','poll-title-input','poll-desc-input',
                          'poll-choice-1','poll-choice-2','poll-choice-3',
                          'poll-choice-4','poll-choice-5','poll-ends-at'];
            var dd_fields = ['poll-open-to'];
            fields.forEach(function(id) {
                var el = document.getElementById(id);
                if (el) { el.value = ''; el.dispatchEvent(new Event('input',{bubbles:true})); }
            });
            dd_fields.forEach(function(id) {
                var el = document.getElementById(id);
                if (el) { el.value = 'no_dues'; el.dispatchEvent(new Event('input',{bubbles:true})); }
            });
            var cnt = document.getElementById('poll-choice-count');
            if (cnt) { cnt.value = '2'; cnt.dispatchEvent(new Event('input',{bubbles:true})); }
            return '';
        }
        """,
        Output("poll-title-input", "value", allow_duplicate=True),
        Input("poll-clear-btn", "n_clicks"),
        prevent_initial_call=True,
    )

    # Poll Print / Save as PDF / Email: document_actions_callbacks.py (shared with every other printable document).
