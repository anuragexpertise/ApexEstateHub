# app/dash_apps/callbacks/login_callbacks.py
"""
Login Callbacks — EstateHub.

Password / PIN / pattern authentication.
"""

import dash
from dash import Input, Output, State, no_update
from dash.exceptions import PreventUpdate
from flask import request

from app.security.roles import portal_home
from app.services import device_service
from app.services.auth_service import authenticate_user
from app.utils.rate_limit import rate_ok


def _login_response(user: dict, remember_device: bool = False, via_device: bool = False):
    """Finish a successful sign-in. ``via_device`` = PIN/pattern (the browser's device token was already proven);
    otherwise it was a password, which is where the device rules apply (see device_service.after_password_login)."""
    role       = user.get("role", "admin")
    society_id = user.get("society_id")

    # A13: refuse the login of an expired society BEFORE any session is created.
    if role != "master":
        from app.security.plan_guard import PLAN_EXPIRED_MESSAGE, society_plan_expired
        if society_plan_expired(society_id):
            return _login_error(PLAN_EXPIRED_MESSAGE)

    _establish_server_session(user)
    if via_device:
        device_service.after_quick_login()
    else:
        device_service.after_password_login(user.get("user_id") or user.get("id"), bool(remember_device))
    name       = user.get("email", "").split("@")[0]

    try:
        from app.auth.jwt_handler import generate_tokens_for
        access_token, refresh_token, _ajti, _rjti = generate_tokens_for(
            user.get("user_id") or user.get("id"),
            user.get("email", ""),
            role,
            society_id,
            portal=user.get("portal"),
        )
        user["access_token"] = access_token
        user["refresh_token"] = refresh_token
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️  JWT generation failed: {exc}")

    return (
        _build_auth_store(user),
        _redirect(role, society_id),
        {"type": "success", "message": f"Welcome, {name}!"},
        False,
    )


def _login_error(message: str):
    return no_update, no_update, {"type": "error", "message": message}, no_update


def _establish_server_session(user: dict) -> None:
    try:
        from flask_login import login_user

        from app.models.user import User

        from app.security import portals as portal_choice

        uid = user.get("user_id") or user.get("id")
        if not uid:
            return
        # An office-bearer owner signs in to the Owner portal and is then asked which portal to open
        # (portal_callbacks.choose_portal). The session remembers the portal; anyone else has none.
        portal_choice.remember_portal(user.get("portal"))
        login_user(User(
            user_id=uid,
            email=user.get("email", ""),
            role=user.get("role", "admin"),
            society_id=user.get("society_id"),
            linked_id=user.get("linked_id"),
            portal=user.get("portal"),
            portals=user.get("portals"),
        ), remember=True)
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️  Could not establish server-side session for user_id={user.get('user_id')}: {exc}")


def _build_auth_store(user: dict) -> dict:
    return {
        "user_id":       user.get("user_id") or user.get("id"),
        "email":         user.get("email", ""),
        "role":          user.get("role", "admin"),
        "society_id":    user.get("society_id"),
        "linked_id":     user.get("linked_id"),
        # Owner / Admin portal of an office-bearer. portal_prompt keeps the "which portal?" question open until answered.
        "portals":       user.get("portals") or [],
        "portal":        user.get("portal"),
        "portal_prompt": bool(user.get("portals")),
        "security_id":   user.get("security_id") or (
                              user.get("linked_id") if user.get("role") == "security" else None),
        "apartment_id":  user.get("apartment_id") or (
                              user.get("linked_id") if user.get("role") == "apartment" else None),
        "vendor_id":     user.get("vendor_id") or (
                              user.get("linked_id") if user.get("role") == "vendor" else None),
        "authenticated": True,
        "token":         user.get("token", ""),
        "access_token":  user.get("access_token", ""),
        "refresh_token": user.get("refresh_token", ""),
    }


def _redirect(role: str, society_id) -> str:
    if role == "master":
        return "/dashboard/master-societies"

    # Only admin gets sent to the wizard pathname — admin is the only role
    # that can complete it (see trigger_setup_wizard). Other roles just get
    # their normal portal path below; route_page's setup gate (shell_
    # callbacks.py) is what actually blocks them from seeing real content
    # there if the society's setup isn't done, regardless of which pathname
    # they land on. Previously this check applied to every role and sent
    # apartment/vendor/security users to "/setup-wizard" too, a pathname
    # nothing ever rendered content for on their behalf — they'd silently
    # fall through to their normal dashboard with zero gate. See
    # app/security/setup_guard.py for the one shared "is setup done?" check.
    if role == "admin":
        from app.security.setup_guard import society_setup_incomplete
        # "Incomplete" means onboarding_state is anything but 'active' - including 'suspended'. The pathname is only
        # a landing spot: route_page renders the Onboarding Hub (stages 1-4, or the suspended notice) for it.
        if society_setup_incomplete(society_id):
            return "/setup-wizard"

    # Single role->portal map (app/security/roles.py). Unknown roles get the
    # neutral /dashboard/ instead of silently landing in the admin portal.
    return portal_home(role)


def register_login_callbacks(app):
    print("  → Registering login callbacks…")

    # ── 1. PASSWORD LOGIN ──────────────────────────────────────────
    @app.callback(
        Output("auth-store",   "data",    allow_duplicate=True),
        Output("url",          "pathname",allow_duplicate=True),
        Output("toast-store",  "data",    allow_duplicate=True),
        Output("login-modal",  "is_open", allow_duplicate=True),
        Input("login-btn",     "n_clicks"),
        Input("login-email",   "n_submit"),
        Input("login-password", "n_submit"),
        State("login-email",    "value"),
        State("login-password", "value"),
        State("remember-device-checkbox", "value"),
        State("auth-store",     "data"),
        prevent_initial_call=True,
    )
    def handle_password_login(login_clicks, email_submit, password_submit, email, password, remember_device, auth):
        # Check which input triggered the callback
        ctx_local = dash.callback_context
        if not ctx_local.triggered:
            raise PreventUpdate
        trigger = ctx_local.triggered[0]["prop_id"].split(".")[0]

        # Only proceed if triggered by button click or form submit with both fields filled
        if trigger == "login-btn":
            if not login_clicks or not email or not password:
                raise PreventUpdate
        elif trigger in ("login-email", "login-password"):
            if not email or not password:
                raise PreventUpdate
        else:
            raise PreventUpdate

        print("\n🔐 Password login: [REDACTED]")
        society_id = (auth or {}).get("society_id")
        try:
            user = authenticate_user(email.strip(), password, society_id)
        except Exception:  # noqa: BLE001
            print("❌ Database connection error during password login")
            return _login_error("No Database connection")
        if not user:
            print("❌ Password login failed: [REDACTED]")
            return _login_error("Invalid email or password")
        print("✅ Password login success: [REDACTED]")
        return _login_response(user, remember_device=bool(remember_device))

    # ── 2. PIN LOGIN ───────────────────────────────────────────────
    @app.callback(
        Output("auth-store",   "data",    allow_duplicate=True),
        Output("url",          "pathname",allow_duplicate=True),
        Output("toast-store",  "data",    allow_duplicate=True),
        Output("login-modal",  "is_open", allow_duplicate=True),
        Input("login-pin-btn", "n_clicks"),
        Input("login-email-pin", "n_submit"),
        Input("login-pin",       "n_submit"),
        State("login-email-pin", "value"),
        State("login-pin",       "value"),
        State("auth-store",      "data"),
        prevent_initial_call=True,
    )
    def handle_pin_login(pin_clicks, email_submit, pin_submit, email, pin, auth):
        # Check which input triggered the callback
        ctx_local = dash.callback_context
        if not ctx_local.triggered:
            raise PreventUpdate
        trigger = ctx_local.triggered[0]["prop_id"].split(".")[0]

        # Only proceed if triggered by button click or form submit with both fields filled
        if trigger == "login-pin-btn":
            if not pin_clicks or not email or not pin:
                raise PreventUpdate
        elif trigger in ("login-email-pin", "login-pin"):
            if not email or not pin:
                raise PreventUpdate
        else:
            raise PreventUpdate

        print("\n🔢 PIN login: [REDACTED]")
        society_id = (auth or {}).get("society_id")
        from app.services.auth_service import authenticate_pin
        try:
            user = authenticate_pin(email.strip(), pin, society_id)
        except Exception:  # noqa: BLE001
            print("❌ Database connection error during PIN login")
            return _login_error("No Database connection")
        if not user:
            print("❌ PIN login failed: [REDACTED]")
            return _login_error("Wrong PIN, or this device isn't set up for PIN sign-in — use your password")
        print("✅ PIN login success: [REDACTED]")
        return _login_response(user, via_device=True)

    # ── 3. PATTERN LOGIN ──────────────────────────────────────────
    @app.callback(
        Output("auth-store",       "data",    allow_duplicate=True),
        Output("url",              "pathname",allow_duplicate=True),
        Output("toast-store",      "data",    allow_duplicate=True),
        Output("login-modal",      "is_open", allow_duplicate=True),
        Input("login-pattern-btn", "n_clicks"),
        State("login-email-pattern","value"),
        State("login-pattern",      "value"),
        State("auth-store",         "data"),
        prevent_initial_call=True,
    )
    def handle_pattern_login(n, email, pattern, auth):
        if not n or not email or not pattern:
            raise PreventUpdate

        print("\n🔵 Pattern login: [REDACTED]")
        society_id = (auth or {}).get("society_id")
        from app.services.auth_service import authenticate_pattern
        try:
            user = authenticate_pattern(email.strip(), pattern, society_id)
        except Exception:  # noqa: BLE001
            print("❌ Database connection error during pattern login")
            return _login_error("No Database connection")
        if not user:
            print("❌ Pattern login failed: [REDACTED]")
            return _login_error("Wrong pattern, or this device isn't set up for pattern sign-in — use your password")
        print("✅ Pattern login success: [REDACTED]")
        return _login_response(user, via_device=True)

    # ── 4. MASTER ADMIN LOGIN ──────────────────────────────────────
    @app.callback(
        Output("auth-store",    "data",    allow_duplicate=True),
        Output("url",           "pathname",allow_duplicate=True),
        Output("toast-store",   "data",    allow_duplicate=True),
        Output("login-modal",   "is_open", allow_duplicate=True),
        Input("master-admin-login-btn", "n_clicks"),
        State("master-admin-email",    "value"),
        State("master-admin-password", "value"),
        prevent_initial_call=True,
    )
    def handle_master_login(n, email, password):
        if not n or not email or not password:
            raise PreventUpdate

        print("\n👑 Master admin login: [REDACTED]")
        try:
            user = authenticate_user(email.strip(), password, society_id=None)
        except Exception:  # noqa: BLE001
            print("❌ Database connection error during master admin login")
            return _login_error("No Database connection")
        if not user or user.get("role") != "master":
            return _login_error("Invalid master admin credentials")

        print("✅ Master admin login success: [REDACTED]")
        return _login_response(user)

    # ── 5. FORGOT PASSWORD — OPEN MODAL ──────────────────────────
    @app.callback(
        Output("forgot-password-modal", "is_open"),
        Output("reset-email-input",     "value"),
        Input("forgot-password-link",   "n_clicks"),
        State("login-email",            "value"),
        State("forgot-password-modal",  "is_open"),
        prevent_initial_call=True,
    )
    def toggle_forgot_modal(n, email, is_open):
        if not n:
            raise PreventUpdate
        return not is_open, email or ""

    # ── 6. FORGOT PASSWORD — SEND RESET / CONFIRM NEW PASSWORD ──
    @app.callback(
        Output("forgot-password-modal", "is_open",  allow_duplicate=True),
        Output("reset-password-modal",  "is_open"),
        Output("toast-store",           "data",     allow_duplicate=True),
        Input("send-reset-btn",    "n_clicks"),
        Input("confirm-reset-btn", "n_clicks"),
        State("reset-email-input",    "value"),
        State("reset-token-input",    "value"),
        State("new-password-input",   "value"),
        State("confirm-password-input","value"),
        State("auth-store",            "data"),
        prevent_initial_call=True,
    )
    def handle_reset_flow(send_n, confirm_n, email, token, new_pass, confirm_pass, auth):
        ctx_local = dash.callback_context
        if not ctx_local.triggered:
            raise PreventUpdate
        trigger = ctx_local.triggered[0]["prop_id"].split(".")[0]

        if trigger == "send-reset-btn":
            if not email:
                return no_update, no_update, \
                       {"type": "error", "message": "Please enter your email address"}

            # IP-based rate limit on password-reset requests: 3 per hour per client IP.
            _ip = request.remote_addr or "unknown"
            if not rate_ok(f"reset:{_ip}", 3, 3600.0):
                return no_update, no_update, \
                       {"type": "error", "message": "Too many reset requests. Try again later."}

            society_id = (auth or {}).get("society_id")
            from app.services.auth_service import request_password_reset
            ok, msg, _ = request_password_reset(email.strip(), society_id)
            # On success close the "forgot" modal and open the "enter token" modal.
            return (not ok), bool(ok), {"type": "success" if ok else "error", "message": msg}

        if trigger == "confirm-reset-btn":
            if not token or not new_pass:
                return no_update, no_update, \
                       {"type": "error", "message": "Please fill in all fields"}
            if new_pass != confirm_pass:
                return no_update, no_update, \
                       {"type": "error", "message": "Passwords do not match"}

            from app.services.auth_service import reset_password
            ok, msg = reset_password(token.strip(), new_pass)
            return no_update, (not ok), {"type": "success" if ok else "error", "message": msg}

        raise PreventUpdate

    # ── 7. CLOSE FORGOT PASSWORD MODAL ───────────────────────────────────────
    @app.callback(
        Output("forgot-password-modal", "is_open", allow_duplicate=True),
        Input("close-forgot-modal", "n_clicks"),
        prevent_initial_call=True,
    )
    def close_forgot_modal(n_clicks):
        if not n_clicks:
            raise PreventUpdate
        return False

    # ── 8. CLOSE RESET PASSWORD MODAL ────────────────────────────────────────
    @app.callback(
        Output("reset-password-modal", "is_open", allow_duplicate=True),
        Input("close-reset-modal", "n_clicks"),
        prevent_initial_call=True,
    )
    def close_reset_modal(n_clicks):
        if not n_clicks:
            raise PreventUpdate
        return False

    # ── 9. PATTERN CLEAR BUTTON ────────────────────────────────────
    app.clientside_callback(
        """
        function(n) {
            if (!n) return window.dash_clientside.no_update;
            var inp = document.getElementById('login-pattern');
            if (inp) { inp.value = ''; inp.dispatchEvent(new Event('input',{bubbles:true})); }
            var prev = document.getElementById('pattern-preview');
            if (prev) prev.textContent = 'No pattern drawn';
            var dots = document.querySelectorAll('.pattern-dot');
            dots.forEach(function(d){ d.classList.remove('active'); });
            return '';
        }
        """,
        Output("login-pattern",    "value",  allow_duplicate=True),
        Input("pattern-clear-btn", "n_clicks"),
        prevent_initial_call=True,
    )

    # ── 10. SHOW/HIDE PASSWORD TOGGLE ────────────────────────────────
    app.clientside_callback(
        """
        function(n) {
            if (!n) return window.dash_clientside.no_update;
            var inp = document.getElementById('login-password');
            var btn = document.getElementById('toggle-login-password');
            if (inp && btn) {
                if (inp.type === 'password') {
                    inp.type = 'text';
                    btn.innerHTML = '<i class="fas fa-eye-slash"></i>';
                    btn.setAttribute('aria-label', 'Hide password');
                } else {
                    inp.type = 'password';
                    btn.innerHTML = '<i class="fas fa-eye"></i>';
                    btn.setAttribute('aria-label', 'Show password');
                }
            }
            return window.dash_clientside.no_update;
        }
        """,
        Output("toggle-login-password", "n_clicks"),
        Input("toggle-login-password", "n_clicks"),
        prevent_initial_call=True,
    )

    # ── 11. SHOW/HIDE PIN TOGGLE ─────────────────────────────────────
    app.clientside_callback(
        """
        function(n) {
            if (!n) return window.dash_clientside.no_update;
            var inp = document.getElementById('login-pin');
            var btn = document.getElementById('toggle-login-pin');
            if (inp && btn) {
                if (inp.type === 'password') {
                    inp.type = 'text';
                    btn.innerHTML = '<i class="fas fa-eye-slash"></i>';
                    btn.setAttribute('aria-label', 'Hide PIN');
                } else {
                    inp.type = 'password';
                    btn.innerHTML = '<i class="fas fa-eye"></i>';
                    btn.setAttribute('aria-label', 'Show PIN');
                }
            }
            return window.dash_clientside.no_update;
        }
        """,
        Output("toggle-login-pin", "n_clicks"),
        Input("toggle-login-pin", "n_clicks"),
        prevent_initial_call=True,
    )

    # ── 12. DOUBLE-SUBMIT PROTECTION: PASSWORD LOGIN ──────────────────
    app.clientside_callback(
        """
        function(n) {
            if (!n) return window.dash_clientside.no_update;
            var email = document.getElementById('login-email');
            var pass = document.getElementById('login-password');
            if (!email || !pass || !email.value.trim() || !pass.value) return window.dash_clientside.no_update;
            var btn = document.getElementById('login-btn');
            if (btn) {
                btn.disabled = true;
                btn.innerHTML = '<i class="fas fa-spinner fa-spin me-2"></i>Signing in...';
            }
            return window.dash_clientside.no_update;
        }
        """,
        Output("login-btn", "disabled"),
        Input("login-btn", "n_clicks"),
        prevent_initial_call=True,
    )

    # ── 13. DOUBLE-SUBMIT PROTECTION: PIN LOGIN ───────────────────────
    app.clientside_callback(
        """
        function(n) {
            if (!n) return window.dash_clientside.no_update;
            var email = document.getElementById('login-email-pin');
            var pin = document.getElementById('login-pin');
            if (!email || !pin || !email.value.trim() || !pin.value) return window.dash_clientside.no_update;
            var btn = document.getElementById('login-pin-btn');
            if (btn) {
                btn.disabled = true;
                btn.innerHTML = '<i class="fas fa-spinner fa-spin me-2"></i>Signing in...';
            }
            return window.dash_clientside.no_update;
        }
        """,
        Output("login-pin-btn", "disabled"),
        Input("login-pin-btn", "n_clicks"),
        prevent_initial_call=True,
    )

    # ── 14. DOUBLE-SUBMIT PROTECTION: PATTERN LOGIN ───────────────────
    app.clientside_callback(
        """
        function(n) {
            if (!n) return window.dash_clientside.no_update;
            var email = document.getElementById('login-email-pattern');
            var pattern = document.getElementById('login-pattern');
            if (!email || !pattern || !email.value.trim() || !pattern.value) return window.dash_clientside.no_update;
            var btn = document.getElementById('login-pattern-btn');
            if (btn) {
                btn.disabled = true;
                btn.innerHTML = '<i class="fas fa-spinner fa-spin me-2"></i>Signing in...';
            }
            return window.dash_clientside.no_update;
        }
        """,
        Output("login-pattern-btn", "disabled"),
        Input("login-pattern-btn", "n_clicks"),
        prevent_initial_call=True,
    )

    # ── 15. RE-ENABLE LOGIN BUTTONS ON TOAST (login success/error) ──────
    app.clientside_callback(
        """
        function(toast) {
            if (!toast) return window.dash_clientside.no_update;
            // Re-enable all login buttons when a toast appears (login attempt completed)
            var buttons = ['login-btn', 'login-pin-btn', 'login-pattern-btn'];
            buttons.forEach(function(id) {
                var btn = document.getElementById(id);
                if (btn) {
                    btn.disabled = false;
                    // Restore original text
                    if (id === 'login-btn') {
                        btn.innerHTML = '<i class="fas fa-sign-in-alt me-2"></i>Login';
                    } else if (id === 'login-pin-btn') {
                        btn.innerHTML = '<i class="fas fa-sign-in-alt me-2"></i>Login with PIN';
                    } else if (id === 'login-pattern-btn') {
                        btn.innerHTML = '<i class="fas fa-sign-in-alt me-2"></i>Login with Pattern';
                    }
                }
            });
            return window.dash_clientside.no_update;
        }
        """,
        Output("login-btn", "disabled", allow_duplicate=True),
        Input("toast-store", "data"),
        prevent_initial_call=True,
    )

    print("  ✓ Login callbacks registered")