# app/dash_apps/callbacks/account_callbacks.py
"""
Account Settings — self-service "Change Password" (new 2026-08).

Previously there was no way for a logged-in user of any role (master,
admin, apartment owner, vendor, security) to change their own password —
the "Settings" tab in every portal is chart-of-accounts / charge-rate
configuration, unrelated to the user's own login. The only password-
change path was the pre-login "Forgot Password" flow.

This adds an "Account Settings" entry to the sidebar (next to Logout,
visible for every role) that opens a small modal: current password in the
header, then Password / PIN / Pattern tabs. The submit callback identifies the user being changed
via app.security.audit_context.get_current_user_id() — the server-side
Flask-Login session — never from auth-store, so a client can't edit
auth-store.user_id to change someone else's password.

Requires in app_shell.py:
  - a "Account Settings" html.Button with id="account-settings-btn" in
    the sidebar (next to sb-logout-btn)
  - _account_settings_modal() included once in shell_layout()
"""
from __future__ import annotations

import time

from dash import Input, Output, State, no_update
from dash.exceptions import PreventUpdate

from app.security.audit_context import (
    get_current_user_id,
)
from app.security.guards import require_session
from app.utils.i18n import tr


def register_account_callbacks(app):
    print("  → Registering account callbacks…")

    # ── 1. Open / close the modal ───────────────────────────────────
    @app.callback(
        Output("account-settings-modal", "is_open"),
        Output("current-password-input", "value"),
        Output("new-password-input-acct", "value"),
        Output("confirm-password-input-acct", "value"),
        Output("account-settings-modal", "backdrop"),
        Output("account-settings-modal", "keyboard"),
        Output("close-account-settings-modal", "style"),
        Output("account-settings-tabs", "active_tab"),
        Output("qs-pin-input", "value", allow_duplicate=True),
        Output("qs-pin-confirm", "value", allow_duplicate=True),
        Output("qs-pattern-input", "value", allow_duplicate=True),
        Output("qs-pattern-confirm", "value", allow_duplicate=True),
        Output("qs-pattern-preview", "children", allow_duplicate=True),
        Output("account-settings-modal", "className", allow_duplicate=True),
        Output("account-settings-title", "children", allow_duplicate=True),
        Output("current-password-label", "children", allow_duplicate=True),
        Input("account-settings-btn", "n_clicks"),
        Input("close-account-settings-modal", "n_clicks"),
        State("account-settings-modal", "is_open"),
        prevent_initial_call=True,
    )
    @require_session
    def toggle_account_settings_modal(open_n, close_n, is_open):
        if not open_n and not close_n:
            raise PreventUpdate
        # Always clear the fields on open or close — never leave a
        # previously-typed password sitting in the DOM.
        # Normal (voluntary) open/close: always dismissible. The forced
        # first-login mode is set only by prompt_first_login_password_change.
        return ((not is_open), "", "", "", True, True, {},
                "acct-tab-password", "", "", "", "", "Draw a pattern",
                "", tr("Account Settings"), tr("Current password"))

    # ── 2. Submit the change ────────────────────────────────────────
    @app.callback(
        Output("account-settings-modal", "is_open", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Output("pwd-gate-store", "data", allow_duplicate=True),
        Input("change-password-btn", "n_clicks"),
        State("current-password-input", "value"),
        State("new-password-input-acct", "value"),
        State("confirm-password-input-acct", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def handle_change_password(n, current_pw, new_pw, confirm_pw):
        if not n:
            raise PreventUpdate

        # SECURITY: user_id comes from the server-side Flask-Login
        # session, not from auth-store — auth-store is client-editable
        # and must never decide *whose* password gets changed.
        user_id = get_current_user_id()
        if not user_id:
            return no_update, {"type": "error", "message": "Your session has expired — please log in again."}, no_update

        if not new_pw or new_pw != confirm_pw:
            return no_update, {"type": "error", "message": "New password and confirmation don't match."}, no_update

        from app.services.auth_service import change_password, must_change_password
        was_forced = must_change_password(user_id)
        ok, msg = change_password(user_id, current_pw or "", new_pw)
        if ok:
            # change_password untrusted every device of this account; drop this browser's now-dead cookie too.
            from app.services import device_service
            device_service.clear_cookie()

        # Releases the Setup Wizard gate — only when this change was the
        # compulsory one, so a voluntary change mid-wizard never rebuilds it.
        gate = time.time() if (ok and was_forced) else no_update
        if ok and was_forced:
            msg += " You can add a PIN or pattern later from Account Settings."
        return (not ok), {"type": "success" if ok else "error", "message": msg}, gate

    # ── 3. First-login prompt (A4) — compulsory ─────────────────────
    # Opens the Change Password modal right after login while the account
    # still has a password chosen by someone else, and makes it a hard
    # block: static backdrop, Esc disabled, Cancel hidden. The only way out
    # is a successful change (or logging out / refreshing, which re-prompts).
    # The Setup Wizard waits for this (trigger_setup_wizard listens on
    # pwd-gate-store). Identity comes from the server session.
    @app.callback(
        Output("account-settings-modal", "is_open", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Output("account-settings-modal", "backdrop", allow_duplicate=True),
        Output("account-settings-modal", "keyboard", allow_duplicate=True),
        Output("close-account-settings-modal", "style", allow_duplicate=True),
        Output("account-settings-tabs", "active_tab", allow_duplicate=True),
        Output("account-settings-modal", "className", allow_duplicate=True),
        Output("account-settings-title", "children", allow_duplicate=True),
        Output("current-password-label", "children", allow_duplicate=True),
        Input("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def prompt_first_login_password_change(auth):
        user_id = get_current_user_id()
        if not user_id:
            raise PreventUpdate
        from app.services.auth_service import must_change_password
        if not must_change_password(user_id):
            raise PreventUpdate
        return (
            True,
            {"type": "info", "message": "Please change the temporary password you were given before continuing."},
            "static", False, {"display": "none"},
            "acct-tab-password",
            "first-login", tr("Set your new password"), tr("Temporary password you were given"),
        )

    # ── 4. Quick sign-in: set a PIN / set a pattern / remove both ───
    # All three re-authenticate with the CURRENT PASSWORD typed in the modal header (same lockout as login), and take the user
    # from the server session, never from auth-store. Setting one also trusts THIS browser (device_service) so the
    # quick method works here straight away; other devices become trusted by a password sign-in with "Remember this device".
    def _toast(ok: bool, msg: str) -> dict:
        return {"type": "success" if ok else "error", "message": msg}

    @app.callback(
        Output("toast-store", "data", allow_duplicate=True),
        Output("qs-pin-input", "value"),
        Output("qs-pin-confirm", "value"),
        Input("qs-save-pin-btn", "n_clicks"),
        State("current-password-input", "value"),
        State("qs-pin-input", "value"),
        State("qs-pin-confirm", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def handle_set_pin(n, current_pw, pin, confirm):
        if not n:
            raise PreventUpdate
        user_id = get_current_user_id()
        if not user_id:
            return _toast(False, "Your session has expired — please log in again."), no_update, no_update
        if not pin or pin != confirm:
            return _toast(False, "PIN and confirmation don't match."), no_update, no_update
        from app.services import device_service
        from app.services.auth_service import set_pin
        ok, msg = set_pin(user_id, current_pw or "", pin)
        if ok:
            device_service.after_password_login(user_id, remember=True)
            msg += " This device can now sign in with it."
        return _toast(ok, msg), ("" if ok else no_update), ("" if ok else no_update)

    @app.callback(
        Output("toast-store", "data", allow_duplicate=True),
        Output("qs-pattern-input", "value"),
        Output("qs-pattern-confirm", "value"),
        Output("qs-pattern-preview", "children"),
        Input("qs-save-pattern-btn", "n_clicks"),
        State("current-password-input", "value"),
        State("qs-pattern-input", "value"),
        State("qs-pattern-confirm", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def handle_set_pattern(n, current_pw, pattern, confirm):
        if not n:
            raise PreventUpdate
        user_id = get_current_user_id()
        if not user_id:
            return _toast(False, "Your session has expired — please log in again."), no_update, no_update, no_update
        if not pattern or not confirm:
            return _toast(False, "Draw the pattern, then draw it again to confirm."), no_update, no_update, no_update
        if pattern != confirm:
            return _toast(False, "The two patterns don't match — clear and try again."), no_update, no_update, no_update
        from app.services import device_service
        from app.services.auth_service import set_pattern
        ok, msg = set_pattern(user_id, current_pw or "", pattern)
        if ok:
            device_service.after_password_login(user_id, remember=True)
            msg += " This device can now sign in with it."
        return _toast(ok, msg), ("" if ok else no_update), ("" if ok else no_update), ("Pattern saved" if ok else no_update)

    @app.callback(
        Output("toast-store", "data", allow_duplicate=True),
        Input("qs-disable-btn", "n_clicks"),
        State("current-password-input", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def handle_disable_quick_signin(n, current_pw):
        if not n:
            raise PreventUpdate
        user_id = get_current_user_id()
        if not user_id:
            return _toast(False, "Your session has expired — please log in again.")
        from app.services import device_service
        from app.services.auth_service import disable_quick_signin
        ok, msg = disable_quick_signin(user_id, current_pw or "")
        if ok:
            device_service.clear_cookie()
        return _toast(ok, msg)

    # ── 6. Logout from Account Settings → login stage 2 ───────────
    @app.callback(
        Output("auth-store",   "data",    allow_duplicate=True),
        Output("url",          "pathname",allow_duplicate=True),
        Output("toast-store",  "data",    allow_duplicate=True),
        Output("login-modal",  "is_open", allow_duplicate=True),
        Output("login-stage-1", "style", allow_duplicate=True),
        Output("login-stage-2", "style", allow_duplicate=True),
        Input("account-settings-logout-btn", "n_clicks"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def handle_account_settings_logout(n, auth):
        if not n:
            raise PreventUpdate
        print("\n🚪 Logout from Account Settings")
        sid = (auth or {}).get("society_id")
        from app.services.session_end import end_credentials
        end_credentials(auth)
        try:
            from app.services import device_service
            device_service.sign_out_this_device()
        except Exception:  # noqa: BLE001, S110
            pass
        try:
            from flask_login import logout_user
            logout_user()
        except Exception:  # noqa: BLE001, S110
            pass
        new_auth = {"society_id": sid, "authenticated": False} if sid else None
        return (
            new_auth, "/dashboard/",
            {"type": "success", "message": "Signed out"},
            True,
            {"display": "none"}, {"display": "block"},
        )

    print("  ✓ Account callbacks registered")
