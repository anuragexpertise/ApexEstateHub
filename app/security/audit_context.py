# app/security/audit_context.py
"""
Server-side actor resolution for audit fields.

`auth-store` is a Dash dcc.Store — it lives in the browser's localStorage
and can be edited via devtools. It's fine for portal routing / UI scoping,
but it must NEVER be trusted as the source of `created_by`, `updated_by`,
`confirmed_by`, or role-based permission checks, since anyone can forge it
to impersonate another user in the audit trail or escalate privileges.

This module resolves the acting user and role from the server-side Flask-Login
session instead, which is set by `login_user()` in login_callbacks.py at
authentication time and can't be edited by the client. get_current_linked_id()
extends this to apartment_id/vendor_id/security_id (users.linked_id) for
ownership checks — see its docstring below.
"""

from __future__ import annotations

import threading


_actor_local = threading.local()


def set_actor(actor_id: int | None, actor_role: str | None) -> None:
    """Set the current request's actor so DB audit triggers capture who acted.

    Call once per request (e.g. in a Flask ``before_request`` or Dash callback
    entry) with the server-resolved user id and role. Audit triggers read
    ``app.actor_id`` / ``app.actor_role`` PostgreSQL session variables; without
    them every audit row has NULL actor, which defeats the audit trail.
    """
    _actor_local.actor_id = actor_id
    _actor_local.actor_role = actor_role


def get_actor() -> tuple[int | None, str | None]:
    """Return ``(actor_id, actor_role)`` for the current request, or ``(None, None)``."""
    return (
        getattr(_actor_local, "actor_id", None),
        getattr(_actor_local, "actor_role", None),
    )


def clear_actor() -> None:
    """Clear the actor for the current request (call at request teardown)."""
    _actor_local.actor_id = None
    _actor_local.actor_role = None


def get_current_user_id() -> int | None:
    """
    Return the authenticated user's id from the Flask-Login session for
    the current request, or None if there isn't one (not logged in, or
    the login_user()/session wiring isn't active in this environment).

    Callers should treat None as "server identity unavailable" and decide
    explicitly whether to fall back to a client-supplied value.
    """
    try:
        from flask_login import current_user
        if current_user and current_user.is_authenticated:
            return int(current_user.get_id())
    except Exception:  # noqa: BLE001, S110
        # No request context, flask_login not initialised, etc.
        pass
    return None


def get_current_user_role() -> str | None:
    """
    Return the authenticated user's role from the Flask-Login session.
    Never trust client-side auth-store for role-based permission checks.
    """
    try:
        from flask_login import current_user
        if current_user and current_user.is_authenticated:
            return getattr(current_user, 'role', None)
    except Exception:  # noqa: BLE001, S110
        pass
    return None


def get_current_society_id() -> int | None:
    """
    Return the authenticated user's society_id from the Flask-Login session.

    Never trust client-side auth-store for tenant scoping on a write —
    society_id there can be edited via devtools the same as role can, and
    an INSERT/UPDATE that scopes itself off that value can be redirected
    into a different tenant's data by an otherwise-legitimate admin.
    """
    try:
        from flask_login import current_user
        if current_user and current_user.is_authenticated:
            return getattr(current_user, 'society_id', None)
    except Exception:  # noqa: BLE001, S110
        pass
    return None


def get_current_linked_id() -> int | None:
    """
    Return the authenticated user's linked_id (apartments.id / vendors.id /
    security_staff.id — whichever applies to their role; None for
    admin/master) from the Flask-Login session.

    role and society_id alone can't answer "is this the caller's own
    record" — that's what most ownership checks actually need (an owner
    approving their own gate alert, a vendor bidding on their own concern
    invite, security clocking their own shift). Those checks were
    resolving apartment_id/vendor_id/security_id from the client-editable
    auth-store, the same trust gap as role/society_id before
    get_current_user_role()/get_current_society_id() existed — this
    closes it the same way, for the same reason: never trust client-side
    auth-store for a check that gates a write or a cross-user read.
    """
    try:
        from flask_login import current_user
        if current_user and current_user.is_authenticated:
            return getattr(current_user, 'linked_id', None)
    except Exception:  # noqa: BLE001, S110
        pass
    return None


def get_server_auth(client_auth: dict | None = None) -> dict:
    """
    Build the `auth` dict that renderers and permission helpers consume from
    the SERVER session, never from the browser's `auth-store`.

    Identity keys (user_id, role, society_id, linked_id, apartment_id,
    vendor_id, security_id, user_type, authenticated) are always overwritten
    with server-resolved values, so a forged auth-store cannot raise the
    role, switch tenant, or claim another unit's record. Purely cosmetic
    client keys (e.g. display name) are carried through untouched.

    With no valid session this returns an empty dict (role missing -> the
    renderers fall back to their least-privileged "guest" path).
    """
    uid = get_current_user_id()
    if uid is None:
        return {}
    role = get_current_user_role()
    linked = get_current_linked_id()
    out = {k: v for k, v in (client_auth or {}).items()
           if k not in _IDENTITY_KEYS}
    out.update({
        "authenticated": True,
        "user_id": uid,
        "role": role,
        "society_id": get_current_society_id(),
        "linked_id": linked,
        "apartment_id": linked if role == "apartment" else None,
        "vendor_id": linked if role == "vendor" else None,
        "security_id": linked if role == "security" else None,
        "user_type": _server_user_type(uid),
    })
    return out


_IDENTITY_KEYS = frozenset({
    "authenticated", "user_id", "role", "society_id", "linked_id",
    "apartment_id", "vendor_id", "security_id", "user_type", "token",
})


def _server_user_type(uid: int) -> str | None:
    """users.user_type for the session user (owner/family/tenant/visitor),
    cached on flask.g for the request so repeated renders don't re-query."""
    try:
        from flask import g, has_request_context
        if has_request_context() and getattr(g, "_server_user_type", None) is not None:
            cached_uid, cached = g._server_user_type
            if cached_uid == uid:
                return cached
    except Exception:  # noqa: BLE001
        has_request_context = None
    try:
        from database.db_manager import db
        row = db._execute("SELECT user_type FROM users WHERE id=%s", (uid,), fetch_one=True)
        value = (row or {}).get("user_type")
    except Exception:  # noqa: BLE001
        value = None
    try:
        from flask import g, has_request_context
        if has_request_context():
            g._server_user_type = (uid, value)
    except Exception:  # noqa: BLE001, S110
        pass
    return value
