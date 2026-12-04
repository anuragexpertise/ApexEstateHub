"""Item 16: real route/callback deny tests for the adviser / auditor surface.

Complements the `authorize()`-level tests in `test_authorization_core.py` by
driving the REAL Flask view and the REAL Dash callbacks, so a gap that only
shows up at the route/callback layer fails here.

No DB: the adviser appointment lookup and the session accessors are patched.
"""
import dash_bootstrap_components as dbc
import pytest
from flask import Flask

from app.routes import api as api_mod
from app.security import adviser_access as aa


class _User:
    def __init__(self, role, society_id=1):
        self.role = role
        self.society_id = society_id
        self.id = 7


def _call_view(view, current_user):
    """Invoke a @token_required view's raw body with a fake authenticated user."""
    app = Flask(__name__)
    with app.test_request_context("/"):
        return view.__wrapped__(current_user)


# ── API routes: adviser / auditor are not in FINANCIAL_ROLES ────────────────

@pytest.mark.parametrize("role", ["adviser", "auditor", "advocate", "resident_owner", "vendor"])
def test_api_statements_denies_non_financial_roles(role):
    body, status = _call_view(api_mod.get_icai_statements, _User(role))
    assert status == 403, f"{role} must be denied /api/statements"


@pytest.mark.parametrize("role", ["adviser", "auditor", "advocate"])
def test_api_msme_and_export_deny_non_financial_roles(role):
    for view in (api_mod.get_msme_compliance, api_mod.export_icai_trial_balance):
        _body, status = _call_view(view, _User(role))
        assert status == 403, f"{role} must be denied {view.__name__}"


def test_api_statements_allows_accountant():
    # accountant IS a financial role; the view proceeds past the role gate
    # (it may 404/500 on the empty test DB, but never 403).
    _body, status = _call_view(api_mod.get_icai_statements, _User("accountant"))
    assert status != 403


# ── Adviser ledger export callback: advocate is refused before any query ─────

class _FakeApp:
    def __init__(self):
        self.fns = {}

    def callback(self, *_a, **_kw):
        def deco(f):
            self.fns[f.__name__] = f
            return f
        return deco


def _adviser_export_raw():
    from app.dash_apps.callbacks import adviser_portal_callbacks as apc
    app = _FakeApp()
    apc.register_adviser_portal_callbacks(app)
    return getattr(app.fns["adviser_export"], "__wrapped__", app.fns["adviser_export"])


def test_adviser_export_callback_denies_advocate(monkeypatch):
    from app.dash_apps.callbacks import adviser_portal_callbacks as apc
    monkeypatch.setattr(apc, "get_current_user_id", lambda: 7)
    monkeypatch.setattr(apc, "get_current_user_role", lambda: "adviser")
    # An advocate appointment in force, but WITHOUT the 'export' capability.
    monkeypatch.setattr(aa, "in_force", lambda uid: {"appointment_id": 1, "kind": "advocate", "society_id": 1})
    raw = _adviser_export_raw()
    dl, msg = raw(1)
    assert dl is no_update_sentinel()               # no download
    assert isinstance(msg, dbc.Alert) and msg.color == "danger"


def test_adviser_export_service_refuses_advocate_before_query(monkeypatch):
    """The service itself raises AdviserRefused for an advocate (defence in depth)."""
    from app.services import adviser_export as ae
    monkeypatch.setattr(aa, "in_force", lambda uid: {"appointment_id": 1, "kind": "advocate", "society_id": 1})
    with pytest.raises(aa.AdviserRefused):
        ae.ledger_csv(7)


def no_update_sentinel():
    from dash import no_update
    return no_update


# ── Auditor callbacks: non-auditor gets a danger alert, never data ──────────

def test_auditor_run_checks_denies_non_auditor(monkeypatch):
    from app.dash_apps.callbacks import auditor_callbacks as acb
    monkeypatch.setattr(acb, "get_current_user_role", lambda: "accountant")   # not auditor
    monkeypatch.setattr(acb, "get_current_society_id", lambda: 1)
    monkeypatch.setattr(acb, "ctx", type("C", (), {"triggered_id": {"check": "cashbook"}})())
    app = _FakeApp()
    acb.register_auditor_callbacks(app)
    raw = getattr(app.fns["run_checks"], "__wrapped__", app.fns["run_checks"])
    # Any non-empty click list so the callback does not PreventUpdate before the role check.
    outs, toast = raw([1] * len(acb._KEYS), 0, None, None, None)
    assert isinstance(toast, dbc.Alert) and toast.color == "danger"
    assert "Auditor role required" in (toast.children or "")


def test_auditor_scope_requires_auditor_role(monkeypatch):
    from app.dash_apps.callbacks import auditor_callbacks as acb
    monkeypatch.setattr(acb, "get_current_user_role", lambda: "admin")
    assert acb._scope() is None
    monkeypatch.setattr(acb, "get_current_user_role", lambda: "auditor")
    monkeypatch.setattr(acb, "get_current_society_id", lambda: 3)
    assert acb._scope() == 3