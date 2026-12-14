"""Supervisor portal, 14 Dec 2026: capability set, assigning concerns to Staff and Security, Supervisor / Staff
as concern assignees, one identity for supervisor and staff, and the schema that backs it. No database."""
import re
import types
from pathlib import Path

import pandas as pd
import pytest

from app.security import authorization as az
from app.security import read_scope as rs
from app.security.authorization import Cap, Principal, authorize

ROOT = Path(__file__).resolve().parents[1]


def P(role, **kw):
    return Principal(base_role=role, user_id=10, society_id=1, **kw)


# ── capabilities ──────────────────────────────────────────────────────────────────────────────────────────────
def test_supervisor_has_no_gate_visitor_capability():
    assert Cap.GATE_VISITOR_PROCESS not in az.capabilities_of(P("supervisor"))
    assert not authorize(P("supervisor"), Cap.GATE_VISITOR_PROCESS, "visitor_pass")


def test_security_keeps_the_gate_visitor_capability():
    assert authorize(P("security", linked_security_id=4), Cap.GATE_VISITOR_PROCESS, "visitor_pass")


def test_supervisor_can_assign_and_triage_concerns_and_manage_the_roster():
    sup = P("supervisor")
    for cap, rt in ((Cap.CONCERN_ASSIGN, "concern"), (Cap.CONCERN_TRIAGE, "concern"),
                    (Cap.STAFF_ROSTER_MANAGE, "staff_roster")):
        assert authorize(sup, cap, rt), cap


def test_supervisor_gets_no_finance_or_admin_capability():
    sup = P("supervisor")
    for cap, rt in ((Cap.FINANCE_POST, "ledger"), (Cap.FINANCE_PAYMENT_APPROVE, "payment"),
                    (Cap.ROLES_MANAGE, "role_assignment"), (Cap.ENROLLMENT_COMMIT, "enrollment_batch")):
        assert not authorize(sup, cap, rt), cap


def test_staff_holds_no_capability_and_cannot_assign():
    assert not authorize(P("staff"), Cap.CONCERN_ASSIGN, "concern")
    assert not authorize(P("staff"), Cap.CONCERN_TRIAGE, "concern")


def test_supervisor_assign_is_tenant_scoped():
    foreign = Principal(base_role="supervisor", user_id=10, society_id=2)
    assert not authorize(foreign, Cap.CONCERN_ASSIGN, "concern", target_society_id=1)


# ── who may assign whom ───────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def atc():
    from app.dash_apps.callbacks import assign_to_callbacks
    return assign_to_callbacks


def test_supervisor_may_assign_only_staff_and_security(atc):
    assert atc.ROLES_ASSIGNABLE_BY["supervisor"] == {"STF", "SEC"}


def test_admin_and_owner_may_assign_every_role(atc):
    assert atc.ROLES_ASSIGNABLE_BY["admin"] == set(atc.ASSIGN_ROLES) == {"ADM", "VND", "SEC", "SPV", "STF"}
    assert atc.ROLES_ASSIGNABLE_BY["apartment"] == set(atc.ASSIGN_ROLES)


def test_other_roles_may_assign_nobody(atc):
    for role in ("staff", "vendor", "security", "accountant", "auditor", None):
        assert not atc.ROLES_ASSIGNABLE_BY.get(role, set())


def test_supervisor_adds_staff_and_security(atc):
    delete, insert, refused = atc.plan_assignment_changes("supervisor", {}, {"STF-4", "SEC-2"})
    assert insert == {"STF-4", "SEC-2"} and not delete and not refused


def test_supervisor_cannot_remove_an_admins_or_vendors_row(atc):
    """The modal opens with every existing row ticked; a supervisor who unticks nothing else must not lose them."""
    prior = {"ADM-1": "accepted", "VND-3": "assigned", "SEC-2": "assigned"}
    delete, insert, refused = atc.plan_assignment_changes("supervisor", prior, {"SEC-2"})
    assert not delete and not insert and not refused       # ADM-1 and VND-3 are left alone


def test_supervisor_can_untick_a_security_row_they_may_manage(atc):
    delete, _, _ = atc.plan_assignment_changes("supervisor", {"SEC-2": "assigned", "STF-4": "assigned"}, {"STF-4"})
    assert delete == {"SEC-2"}


@pytest.mark.parametrize("forged", ["ADM-9", "VND-9", "SPV-9"])
def test_supervisor_forged_assignment_of_a_role_outside_their_remit_is_refused(atc, forged):
    delete, insert, refused = atc.plan_assignment_changes("supervisor", {"SEC-2": "assigned"}, {"SEC-2", forged})
    assert refused == [forged] and not insert and not delete


def test_admin_can_assign_a_supervisor_and_staff(atc):
    _, insert, refused = atc.plan_assignment_changes("admin", {}, {"SPV-5", "STF-6"})
    assert insert == {"SPV-5", "STF-6"} and not refused


def test_unknown_caller_changes_nothing_and_unknown_roles_are_refused(atc):
    delete, insert, refused = atc.plan_assignment_changes("vendor", {"SEC-2": "assigned"}, {"ADM-1"})
    assert not delete and not insert and refused == ["ADM-1"]
    _, insert, refused = atc.plan_assignment_changes("admin", {}, {"XXX-1"})
    assert not insert and refused == ["XXX-1"]


def test_assign_modal_has_one_selector_card_per_role(atc):
    src = (ROOT / "app/dash_apps/app_shell.py").read_text()
    cards = re.findall(r'"type": "assign-card", "role": "([A-Z]{3})"', src)
    assert cards == list(atc.ASSIGN_ROLES)       # the callbacks' ALL outputs must match the cards one for one


# ── profile buttons ───────────────────────────────────────────────────────────────────────────────────────────
def _actions(entity, action_id):
    from app.dash_apps.drilldown.profile_actions import PROFILE_ACTIONS
    return [a for a in PROFILE_ACTIONS[entity] if a["action_id"] == action_id]


def test_assign_button_is_offered_to_the_supervisor_but_not_to_staff():
    (a,) = _actions("concerns", "assign")
    assert "supervisor" in a["roles"] and "staff" not in a["roles"]


def test_resolve_button_is_offered_to_supervisor_and_staff():
    (a,) = _actions("concerns", "vendor_resolve")
    assert {"vendor", "security", "supervisor", "staff"} <= set(a["roles"])


# ── supervisor / staff as assignees ───────────────────────────────────────────────────────────────────────────
class _Rec:
    def __init__(self, rows=None):
        self.calls, self.rows = [], rows or []

    def _execute(self, sql, params=(), fetch_one=False, fetch_all=False, **kw):
        self.calls.append((sql, tuple(params or ())))
        return self.rows if fetch_all else ({"id": 1} if fetch_one else None)


@pytest.mark.parametrize("fn,role,code", [("list_assignable_supervisors", "supervisor", "SPV"),
                                          ("list_assignable_staff", "staff", "STF")])
def test_assignable_lists_read_active_logins_of_this_society(monkeypatch, fn, role, code):
    from app.dash_apps.drilldown import loaders
    rec = _Rec([{"id": 5, "name": "A", "email": "a@x"}])
    monkeypatch.setattr(loaders, "db", rec)
    assert getattr(loaders, fn)(1, "ann", concern_id=9) == rec.rows
    sql, params = rec.calls[0]
    assert "FROM users u" in sql and "u.role=%s" in sql and "COALESCE(u.active, TRUE)=TRUE" in sql
    assert params[0] == code and 9 in params and 1 in params and role in params


def test_assignable_lists_without_a_concern_skip_the_join(monkeypatch):
    from app.dash_apps.drilldown import loaders
    rec = _Rec()
    monkeypatch.setattr(loaders, "db", rec)
    loaders.list_assignable_staff(7)
    sql, params = rec.calls[0]
    assert "concerns_assigns" not in sql and params == (7, "staff")


def test_humanize_names_the_new_roles():
    from app.dash_apps.drilldown.loaders import humanize_assignment
    assert humanize_assignment({"role": "SPV", "entity_name": "Rao"}) == "Supervisor: Rao"
    assert humanize_assignment({"role": "STF", "entity_name": "Devi"}) == "Staff: Devi"


@pytest.mark.parametrize("code", ["SPV", "STF"])
def test_team_assignee_resolves_its_own_assigned_row_without_an_admin_step(monkeypatch, code):
    from app.dash_apps.drilldown import loaders
    from app.services import workflow_service as ws
    rec = _Rec()
    monkeypatch.setattr(loaders, "db", rec)
    monkeypatch.setattr(ws, "append_audit", lambda *a, **k: 1)
    ok, msg = loaders.resolve_concern_assignment(11, 1, code, 5, resolved_by=5)
    assert ok and msg == "Marked resolved"
    sql, params = rec.calls[0]
    assert "SET status='resolved'" in sql and "status=%s" in sql
    assert params == (5, 11, 1, code, 5, "assigned")


@pytest.mark.parametrize("code", ["SPV", "STF"])
def test_team_assignee_cannot_decline_a_concern(code):
    from app.dash_apps.drilldown import loaders
    ok, msg = loaders.decline_concern_assignment(11, 1, code, 5)
    assert not ok


def test_assignment_push_goes_straight_to_the_user_for_team_logins(monkeypatch):
    from app.services import push_service as ps
    sent = []
    monkeypatch.setattr(ps, "notify_kpi_update", lambda *a, **k: None)
    monkeypatch.setattr(ps, "send_bulk_push", lambda ids, *a, **k: sent.append(list(ids)) or (len(ids), 0))
    monkeypatch.setattr(ps, "_resolve_linked_users", lambda sid, pairs: {})
    ps.notify_concern_assigned(1, 11, "plumbing", [("SPV", 21), ("STF", 22), ("ADM", 23)])
    assert sent == [[21, 22, 23]]


# ── one identity for supervisor and staff ────────────────────────────────────────────────────────────────────
def test_onboarding_roster_reads_the_login_row_not_a_free_text_designation():
    from app.services import onboarding_service as ob
    for key, role in (("supervisor", "supervisor"), ("staff", "staff")):
        sql = ob._ROSTER_SQL[key]
        assert "FROM users" in sql and f"role='{role}'" in sql and "employees" not in sql and "designation" not in sql


def test_supervisor_is_handled_as_staff_for_data_protection():
    from app.services import dpdp_service as dp
    assert dp.ROLE_MAP["supervisor"] == dp.ROLE_MAP["staff"] == "staff"


def test_supervisor_and_staff_exports_are_redacted_the_same_way():
    assert {"supervisor", "staff"} <= rs.REDACTED_EXPORT_ROLES
    df = pd.DataFrame({"name": ["A"], "email": ["a@x"], "mobile": ["1"], "phone": ["2"], "amount": [10]})
    a, b = rs.redact_export(df.copy(), "supervisor"), rs.redact_export(df.copy(), "staff")
    assert a.equals(b) and a.loc[0, "mobile"] == "REDACTED" and a.loc[0, "amount"] == 10


def test_supervisor_still_opens_apartments_and_vendors_on_screen():
    """Phone and email stay visible on screen: the supervisor needs them to resolve a concern. Only exports redact."""
    from app.dash_apps.drilldown.registry import to_plural
    for card in ("list_apartments", "list_vendors", "list_security"):
        assert rs.may_open_card("supervisor", card, to_plural), card


# ── schema ────────────────────────────────────────────────────────────────────────────────────────────────────
# estatehub.sql is the repo's only .sql file; `alter_database.py --upsert` brings a live database up to it
# (CHECKs are synced, functions and triggers re-created), so there is no separate migration script to keep.
SQL = (ROOT / "database/estatehub.sql").read_text()


def test_schema_allows_spv_and_stf_assignees_and_names_them():
    assert "CHECK (role IN ('ADM', 'VND', 'SEC', 'SPV', 'STF'))" in SQL
    assert "WHEN 'SPV' THEN" in SQL and "WHEN 'STF' THEN" in SQL
    assert "ca.role IN ('ADM', 'SPV', 'STF')" in SQL


def test_schema_locks_a_paid_shift():
    assert "CREATE OR REPLACE FUNCTION trg_roster_locked_by_payable" in SQL
    assert "BEFORE UPDATE OF security_id, roster_date, shift_type ON security_roster" in SQL
    assert "p.roster_id = OLD.id" in SQL
    # attendance_status is left out on purpose: fn_auto_generate_payables flips it to 'present'
    assert "OF security_id, roster_date, shift_type, attendance_status" not in SQL


def test_payables_function_still_updates_only_attendance_status_on_the_roster():
    """If it ever started moving shifts, the new trigger would block payroll."""
    m = re.search(r"UPDATE security_roster\s+SET (\w+) = '", SQL)
    assert m and m.group(1) == "attendance_status"
