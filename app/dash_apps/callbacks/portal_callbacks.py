# app/dash_apps/callbacks/portal_callbacks.py
"""
Owner / Admin portal choice for an owner who holds a seat on the Managing Committee.

  * After sign-in the person is asked which portal to open (modal `portal-choice-modal`, kept open by the
    `portal_prompt` flag in auth-store until they answer).
  * Afterwards they click the portal name in the header to switch ("Admin Portal" <-> "Owner Portal").

Who may open which portal is decided on the SERVER (app/security/portals.py): the browser only says which one it
wants, the committee table says whether the Admin portal is allowed today, and Owner is always allowed. The session
role follows the choice, so the Owner portal gets the flat (apartment_id, APT gate pass, votes) and the Admin portal
gets committee work.
"""
import dash
from dash import Input, Output, State, no_update
from dash.exceptions import PreventUpdate

from app.security import portals as portal_choice
from app.security.audit_context import get_current_user_id, get_current_user_role
from app.security.guards import require_session


def _current_portals() -> list[str]:
    """The portals the signed-in login may open (empty for everybody who has just one)."""
    try:
        from flask_login import current_user
        if current_user and current_user.is_authenticated:
            return list(getattr(current_user, "portals", None) or [])
    except Exception:  # noqa: BLE001
        pass
    return []


def apply_choice(wanted: str, auth: dict | None):
    """Switch the signed-in login to `wanted`. Returns (auth-store, pathname, toast)."""
    uid = get_current_user_id()
    user, err = portal_choice.switch_portal(uid, wanted)
    if err:
        # Nothing changed on the server. Drop the prompt so a stale flag cannot trap the person in the modal.
        stale = dict(auth or {})
        stale["portal_prompt"] = False
        return stale, no_update, {"type": "error", "message": err}

    from app.auth.jwt_handler import generate_tokens_for
    from app.dash_apps.callbacks.login_callbacks import _redirect

    access_token, refresh_token, _ajti, _rjti = generate_tokens_for(
        user.id, user.email, user.role, user.society_id, portal=user.portal)
    new_auth = dict(auth or {})
    new_auth.update({
        "role": user.role,
        "portal": user.portal,
        "portals": user.portals,
        "portal_prompt": False,
        "apartment_id": user.linked_id if user.role == "apartment" else None,
        "access_token": access_token,
        "refresh_token": refresh_token,
    })
    toast = {"type": "success", "message": f"Opened the {portal_choice.label_for_portal(user.portal)}."}
    return new_auth, _redirect(user.role, user.society_id), toast


def register_portal_callbacks(app):
    print("  → Registering portal callbacks…")

    # ── 1. SHOW THE "WHICH PORTAL?" QUESTION ───────────────────────────────────────────────────
    @app.callback(
        Output("portal-choice-modal", "is_open"),
        Input("auth-store", "data"),
        prevent_initial_call=False,
    )
    @require_session
    def show_portal_choice(auth):
        return bool(auth and auth.get("authenticated") and auth.get("portal_prompt"))

    # ── 2. ANSWER IT ───────────────────────────────────────────────────────────────────────────
    @app.callback(
        Output("auth-store", "data", allow_duplicate=True),
        Output("url", "pathname", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Input("portal-choice-owner-btn", "n_clicks"),
        Input("portal-choice-admin-btn", "n_clicks"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def choose_portal(n_owner, n_admin, auth):
        trigger = (dash.callback_context.triggered or [{}])[0].get("prop_id", "").split(".")[0]
        if trigger == "portal-choice-owner-btn" and n_owner:
            wanted = portal_choice.PORTAL_OWNER
        elif trigger == "portal-choice-admin-btn" and n_admin:
            wanted = portal_choice.PORTAL_ADMIN
        else:
            raise PreventUpdate
        return apply_choice(wanted, auth)

    # ── 3. CLICK THE PORTAL NAME IN THE HEADER ─────────────────────────────────────────────────
    @app.callback(
        Output("auth-store", "data", allow_duplicate=True),
        Output("url", "pathname", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Input("hdr-portal-label", "n_clicks"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def toggle_portal(n, auth):
        if not n or not _current_portals():
            raise PreventUpdate                      # a click on the label means nothing to a login with one portal
        wanted = (portal_choice.PORTAL_OWNER if get_current_user_role() == "admin"
                  else portal_choice.PORTAL_ADMIN)
        return apply_choice(wanted, auth)

    # ── 4. SHOW THAT THE HEADER LABEL IS CLICKABLE (only for logins with two portals) ──────────
    @app.callback(
        Output("hdr-portal-label", "className"),
        Output("hdr-portal-label", "title"),
        Input("portal-content-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def mark_switchable(_content):
        if not _current_portals():
            return "", ""
        other = ("Owner Portal" if get_current_user_role() == "admin" else "Admin Portal")
        return "hdr-portal-switchable", f"Click to switch to the {other}"

    print("  ✓ Portal callbacks registered")
