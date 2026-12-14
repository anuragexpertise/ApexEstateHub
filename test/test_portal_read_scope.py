"""Read gate, export redaction and roster tenant check for the supervisor / accountant / auditor / staff portals."""
import pandas as pd
import pytest

from app.security import read_scope as rs
from app.dash_apps.drilldown.registry import to_plural


@pytest.mark.parametrize("role", ["staff", "supervisor", "accountant", "auditor"])
def test_finance_cards_closed_to_non_finance_roles(role):
    blocked = {"staff": True, "supervisor": True, "accountant": False, "auditor": False}[role]
    for card in ("list_receipts", "list_expenses", "list_cashbook", "profile_receipt", "form_financial_statements"):
        assert rs.may_open_card(role, card, to_plural) is (not blocked), (role, card)


def test_staff_only_reads_its_own_four_entities():
    for ok in ("list_concerns", "list_events", "list_event_ticket_items", "list_channels", "profile_concern"):
        assert rs.may_open_card("staff", ok, to_plural), ok
    for no in ("list_apartments", "list_vendors", "list_security", "list_gate_logs", "list_payables", "form_expense"):
        assert not rs.may_open_card("staff", no, to_plural), no


def test_supervisor_cannot_read_money():
    for no in ("list_receipts", "list_expenses", "list_ledger", "list_accounts", "list_receivables", "form_fund_management"):
        assert not rs.may_open_card("supervisor", no, to_plural), no
    for ok in ("list_security_roster", "list_gate_logs", "list_visitors", "list_concerns"):
        assert rs.may_open_card("supervisor", ok, to_plural), ok


def test_accountant_and_auditor_keep_the_books_but_lose_operations():
    for role in ("accountant", "auditor"):
        for ok in ("list_receipts", "list_expenses", "list_cashbook", "list_ledger", "list_payables",
                   "list_apartments", "list_vendors", "profile_receipt"):
            assert rs.may_open_card(role, ok, to_plural), (role, ok)
        for no in ("list_gate_logs", "list_visitors", "list_security_roster", "list_event_ticket_items"):
            assert not rs.may_open_card(role, no, to_plural), (role, no)
    assert not rs.may_open_card("auditor", "list_security", to_plural)
    assert rs.may_open_card("accountant", "list_security", to_plural)  # payroll


def test_other_roles_unchanged():
    for role in ("admin", "master", "apartment", "vendor", "security", None):
        assert rs.may_open_card(role, "list_receipts", to_plural)
        assert rs.may_read_entity(role, "gate_logs")


def test_non_entity_cards_pass_for_everyone():
    assert rs.may_open_card("staff", "kpi_receipts_month", to_plural)


@pytest.mark.parametrize("role,redacted", [("staff", True), ("supervisor", True), ("accountant", True),
                                           ("auditor", True), ("adviser", True), ("admin", False), ("master", False)])
def test_export_redaction_by_role(role, redacted):
    df = pd.DataFrame({"name": ["A"], "email": ["a@x"], "mobile": ["1"], "amount": [10]})
    out = rs.redact_export(df.copy(), role)
    assert (out.loc[0, "email"] == "REDACTED") is redacted
    assert out.loc[0, "amount"] == 10


# ── roster tenant check ────────────────────────────────────────────────────────────────────────────────────
class _DB:
    def __init__(self, guards, locked=False, raced=False, trigger_error=None):
        # raced: a payable appears between the lock SELECT and the UPDATE, so the UPDATE matches no row.
        # trigger_error: the database trigger roster_locked_by_payable fires on the UPDATE.
        self.guards, self.locked, self.sql = guards, locked, []
        self.raced, self.trigger_error, self.params = raced, trigger_error, []

    def _execute(self, q, params=(), fetch_one=False, **kw):
        self.sql.append(q)
        if q.lstrip().startswith("UPDATE security_roster"):
            self.params.append(params)
            if self.trigger_error:
                raise RuntimeError(self.trigger_error)
            return None if self.raced else {"id": params[3]}
        if "FROM security_staff" in q:
            return {"id": params[0]} if (params[0], params[1]) in self.guards else None
        if "FROM payables" in q:
            return {"x": 1} if self.locked else None
        if q.lstrip().startswith("SELECT security_id"):
            return {"security_id": 1, "roster_date": "2026-01-01", "shift_type": "day"}
        if "INSERT INTO security_roster" in q:
            return {"id": 99}
        return None


@pytest.fixture
def roster(monkeypatch):
    import sys
    import types
    from app.dash_apps.callbacks import drilldown_callbacks as dc
    events = []
    # A fake service_guard, installed only for this test (monkeypatch restores sys.modules), so other test files'
    # stubs of the real module cannot affect the result.
    sg = types.ModuleType("app.security.service_guard")
    sg.Cap = types.SimpleNamespace(STAFF_ROSTER_MANAGE="staff.roster.manage")
    sg.audit_event = lambda *a, **k: events.append((a, k)) or True
    sg.check_calls = []

    def _check(action, resource_type, *a, **k):
        sg.check_calls.append((action, resource_type))
        return types.SimpleNamespace(allowed=True)
    sg.check = _check
    monkeypatch.setitem(sys.modules, "app.security.service_guard", sg)
    monkeypatch.setattr(dc, "get_current_user_role", lambda: "supervisor")
    return dc, events


D = {"security_id": 7, "roster_date": "2026-01-02", "shift_type": "day", "user_id": 3}


def test_roster_rejects_other_societys_guard(roster):
    dc, events = roster
    db = _DB(guards={(7, 2)})            # guard 7 belongs to society 2, caller is society 1
    ok, msg, _ = dc._save_security_roster(db, dict(D), 1, False, None)
    assert not ok and "does not belong" in msg
    assert not any("INSERT" in q for q in db.sql) and not events


def test_roster_insert_audited_for_own_guard(roster):
    dc, events = roster
    db = _DB(guards={(7, 1)})
    ok, _, new_id = dc._save_security_roster(db, dict(D), 1, False, None)
    assert ok and new_id == 99 and events[0][0][0] == "roster.created"


def test_roster_edit_blocked_once_paid_and_cross_tenant(roster):
    dc, events = roster
    ok, msg, _ = dc._save_security_roster(_DB({(7, 1)}, locked=True), dict(D), 1, True, 5)
    assert not ok and "payable run" in msg
    ok, msg, _ = dc._save_security_roster(_DB({(7, 2)}), dict(D), 1, True, 5)
    assert not ok and "does not belong" in msg


def test_roster_denied_without_capability(roster, monkeypatch):
    dc, _ = roster
    import sys
    import types
    monkeypatch.setattr(sys.modules["app.security.service_guard"], "check",
                        lambda *a, **k: types.SimpleNamespace(allowed=False))
    ok, msg, _ = dc._save_security_roster(_DB({(7, 1)}), dict(D), 1, False, None)
    assert not ok and "not allowed" in msg


def test_roster_edit_succeeds_for_unpaid_shift_in_own_society(roster):
    dc, events = roster
    db = _DB({(7, 1)})
    ok, msg, pk = dc._save_security_roster(db, dict(D), 1, True, 5)
    assert ok and pk == 5 and msg == "Roster updated"
    assert events[0][0][0] == "roster.edited"


def test_roster_update_statement_carries_the_payable_lock(roster):
    """The lock is in the UPDATE itself, so a check-then-write race cannot move a paid shift."""
    dc, _ = roster
    db = _DB({(7, 1)})
    dc._save_security_roster(db, dict(D), 1, True, 5)
    upd = next(q for q in db.sql if q.lstrip().startswith("UPDATE security_roster"))
    assert "NOT EXISTS" in upd and "payables" in upd and "RETURNING" in upd
    assert db.params[0][-2:] == (5, 1)           # scoped to the row and to the caller's society


def test_roster_edit_refused_when_a_payable_appears_after_the_check(roster):
    dc, events = roster
    ok, msg, _ = dc._save_security_roster(_DB({(7, 1)}, raced=True), dict(D), 1, True, 5)
    assert not ok and "payable run" in msg and not events


def test_roster_edit_refused_when_the_database_trigger_fires(roster):
    dc, events = roster
    err = "This shift is already part of a payable run and cannot be changed"
    ok, msg, _ = dc._save_security_roster(_DB({(7, 1)}, trigger_error=err), dict(D), 1, True, 5)
    assert not ok and "payable run" in msg and not events


def test_roster_new_row_needs_no_pk_for_the_capability_check(roster):
    """pk is None when a row is being created; the capability check must still run and pass."""
    dc, events = roster
    ok, _, new_id = dc._save_security_roster(_DB({(7, 1)}), dict(D), 1, False, None)
    assert ok and new_id == 99


def test_roster_requires_all_three_fields(roster):
    dc, _ = roster
    for missing in ("security_id", "roster_date", "shift_type"):
        d = dict(D); d.pop(missing)
        ok, msg, _ = dc._save_security_roster(_DB({(7, 1)}), d, 1, False, None)
        assert not ok and "required" in msg


def test_roster_capability_check_uses_a_resource_type_the_policy_accepts(roster):
    """Contract test against the REAL policy table. The check was once called with "security_roster", which the
    policy rejects as an unknown resource type, so every supervisor roster write was denied in production while
    the tests (which fake check()) stayed green."""
    import sys

    from app.security import authorization as az
    dc, _ = roster
    dc._save_security_roster(_DB({(7, 1)}), dict(D), 1, False, None)
    calls = sys.modules["app.security.service_guard"].check_calls
    assert calls, "the capability check did not run for a supervisor"
    for action, resource_type in calls:
        assert resource_type in az._RES[action], (action, resource_type)
    principal = az.Principal(base_role="supervisor", user_id=3, society_id=1)
    assert az.authorize(principal, *calls[0]).allowed
