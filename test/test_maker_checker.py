# test/test_maker_checker.py
"""The maker/checker table (app/security/maker_checker.py), exercised as the spec reads. Pure unit tests; no DB."""
from __future__ import annotations

import itertools

import pytest

from app.security import maker_checker as mc
from app.security.maker_checker import Actor

F, N = mc.FINANCIAL, mc.NON_FINANCIAL


def A(uid, fn=None, *offices):
    return Actor(uid, fn, frozenset(offices))


ACC, SUP = A(1, mc.ACCOUNTANT), A(2, mc.SUPERVISOR)
TRE, SEC, PRE = A(3, mc.OWNER, mc.TREASURER), A(4, mc.OWNER, mc.SECRETARY), A(5, mc.OWNER, mc.PRESIDENT)
VP, JS, WM = A(6, mc.OWNER, mc.VICE_PRESIDENT), A(7, mc.OWNER, mc.JOINT_SECRETARY), A(8, mc.OWNER, mc.WORKING_MEMBER)
OWN, SEC_G, VEN, STF, SYS = A(10, mc.OWNER), A(11, mc.SECURITY), A(12, mc.VENDOR), A(13, mc.STAFF), A(0, mc.SYSTEM)


@pytest.mark.parametrize("activity", [mc.RECEIPT, mc.EXPENSE])
@pytest.mark.parametrize("action", [mc.CREATE, mc.REVERSE])
def test_accountant_made_entries_are_checked_by_treasurer_or_core(activity, action):
    for ok in (TRE, SEC, PRE):
        assert mc.may_check(F, activity, action, ACC, ok)
    for no in (SUP, OWN, WM, VP, JS, SEC_G, ACC):
        assert not mc.may_check(F, activity, action, ACC, no)


@pytest.mark.parametrize("action", [mc.CREATE, mc.REVERSE])
def test_receipts_by_owner_or_security_are_checked_by_the_accountant_or_core(action):
    for maker in (OWN, SEC_G):
        for ok in (ACC, TRE, SEC, PRE):
            assert mc.may_check(F, mc.RECEIPT, action, maker, ok)
        for no in (SUP, WM, VEN, VP, JS):
            assert not mc.may_check(F, mc.RECEIPT, action, maker, no)


@pytest.mark.parametrize("action", [mc.CREATE, mc.REVERSE])
def test_expenses_by_security_or_supervisor_are_checked_by_the_accountant_only(action):
    for maker in (SEC_G, SUP):
        assert mc.may_check(F, mc.EXPENSE, action, maker, ACC)
        assert not mc.may_check(F, mc.EXPENSE, action, maker, TRE)
    assert not mc.may_check(F, mc.EXPENSE, mc.CREATE, OWN, ACC)   # an owner raises receipts, not expenses


@pytest.mark.parametrize("activity", [mc.RECEIPT, mc.EXPENSE])
@pytest.mark.parametrize("action", [mc.CREATE, mc.REVERSE])
def test_system_postings_have_no_checker(activity, action):
    assert mc.needs_checker(F, activity, action, SYS) is False
    assert mc.signoff_complete(F, activity, action, SYS, [])
    for c in (ACC, TRE, PRE):
        assert not mc.may_check(F, activity, action, SYS, c)        # nothing to check


def test_officer_made_receipts_and_expenses():
    assert mc.needs_checker(F, mc.RECEIPT, mc.CREATE, P_) is False       # fines post at once
    assert mc.signoff_complete(F, mc.RECEIPT, mc.CREATE, P_, [])
    for act, action in ((mc.RECEIPT, mc.REVERSE), (mc.EXPENSE, mc.CREATE), (mc.EXPENSE, mc.REVERSE)):
        assert mc.needs_checker(F, act, action, P_) is True
        assert not mc.signoff_complete(F, act, action, P_, [S_])
        assert mc.signoff_complete(F, act, action, P_, [S_, T_])
        assert not mc.signoff_complete(F, act, action, P_, [S_, ACC, SUP])
        assert not mc.signoff_complete(F, act, action, P_, [P_, S_])     # the maker cannot sign


def test_non_financial_matrix():
    for maker in (OWN, VEN, SEC_G, STF):
        assert mc.may_check(N, "anything", mc.ANY, maker, SUP)
        assert not mc.may_check(N, "anything", mc.ANY, maker, SEC)
        assert not mc.may_check(N, "anything", mc.ANY, maker, ACC)
    for ok in (SEC, PRE, TRE):
        assert mc.may_check(N, "anything", mc.ANY, SUP, ok)
    for no in (ACC, OWN, WM, VP, JS):
        assert not mc.may_check(N, "anything", mc.ANY, SUP, no)


def test_nobody_checks_their_own_entry():
    twin = A(3, mc.ACCOUNTANT, mc.TREASURER)  # same login as TRE holding both hats
    assert not mc.may_check(F, mc.RECEIPT, mc.CREATE, twin, TRE)
    assert not mc.may_check(F, mc.RECEIPT, mc.CREATE, OWN, A(OWN.user_id, mc.ACCOUNTANT))


def test_unlisted_makers_are_denied_not_guessed():
    for maker in (A(20, None), VEN, STF, A(8, None, mc.WORKING_MEMBER)):          # no working function and no Core seat, or not a financial maker
        assert mc.needs_checker(F, mc.RECEIPT, mc.CREATE, maker) is None
        for checker in (ACC, TRE, SEC, PRE, SUP):
            assert not mc.may_check(F, mc.RECEIPT, mc.CREATE, maker, checker)
    # financial work made by an officer acting as the office: the table is silent, so denied


# ── escalation ───────────────────────────────────────────────────────────────
def test_escalation_goes_up_only_when_the_primary_is_missing():
    assert not mc.may_check(F, mc.EXPENSE, mc.CREATE, SEC_G, TRE)
    assert mc.may_check(F, mc.EXPENSE, mc.CREATE, SEC_G, TRE, primary_available=False)
    assert mc.may_check(F, mc.EXPENSE, mc.CREATE, SEC_G, PRE, primary_available=False)
    assert not mc.may_check(F, mc.EXPENSE, mc.CREATE, SEC_G, SUP, primary_available=False)   # never sideways
    assert not mc.may_check(F, mc.EXPENSE, mc.CREATE, SEC_G, WM, primary_available=False)
    assert mc.may_check(N, "x", mc.ANY, OWN, SEC, primary_available=False)
    assert not mc.may_check(N, "x", mc.ANY, OWN, TRE, primary_available=True)
    assert mc.may_check(N, "x", mc.ANY, OWN, TRE, primary_available=False)  # Core is a superior of the Supervisor


# ── deputies ─────────────────────────────────────────────────────────────────
def test_deputy_has_no_extra_power_while_the_principal_is_present():
    assert mc.effective_offices({mc.VICE_PRESIDENT}) == {mc.VICE_PRESIDENT}
    assert not mc.is_core(VP) and not mc.is_core(JS)
    assert not mc.may_check(F, mc.RECEIPT, mc.CREATE, ACC, VP)
    assert not mc.may_check(N, "x", mc.ANY, SUP, JS)


def test_vice_president_acts_as_president_and_joint_secretary_as_secretary_when_absent():
    assert mc.effective_offices({mc.VICE_PRESIDENT}, {mc.PRESIDENT}) == {mc.VICE_PRESIDENT, mc.PRESIDENT}
    assert mc.is_core(VP, absent={mc.PRESIDENT})
    assert mc.may_check(F, mc.EXPENSE, mc.CREATE, ACC, VP, absent={mc.PRESIDENT})
    assert mc.may_check(N, "x", mc.ANY, SUP, JS, absent={mc.SECRETARY})
    assert mc.acting_title({mc.VICE_PRESIDENT}, {mc.PRESIDENT}) == mc.PRESIDENT


def test_deputy_never_borrows_the_wrong_principal():
    assert not mc.is_core(VP, absent={mc.SECRETARY})
    assert not mc.is_core(JS, absent={mc.PRESIDENT})
    assert not mc.is_core(VP, absent={mc.TREASURER})   # no deputy is defined for the Treasurer
    assert not mc.is_core(WM, absent=set(mc.ALL_OFFICES))


def test_deputy_does_not_duplicate_when_he_also_holds_the_principal_seat():
    assert mc.effective_offices({mc.VICE_PRESIDENT, mc.PRESIDENT}, {mc.PRESIDENT}) == {mc.VICE_PRESIDENT, mc.PRESIDENT}


# ── polls / portal ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("office", sorted(mc.ALL_OFFICES))
def test_every_sitting_member_may_vote_in_committee_polls(office):
    assert mc.may_vote_committee_poll(A(1, mc.OWNER, office))


def test_non_members_may_not_vote_in_committee_polls():
    for a in (OWN, ACC, SUP, SEC_G, VEN, STF):
        assert not mc.may_vote_committee_poll(a)


def test_core_officers_land_on_admin_everyone_else_on_owner():
    for o in mc.CORE_OFFICES:
        assert mc.landing_portal({o}) == "admin"
    for o in (mc.VICE_PRESIDENT, mc.JOINT_SECRETARY, mc.WORKING_MEMBER):
        assert mc.landing_portal({o}) == "owner"
    assert mc.landing_portal(set()) == "owner"


# ── the table itself ─────────────────────────────────────────────────────────
def test_the_table_has_exactly_the_specified_rows():
    fin = [r for r in mc.RULES if r.domain == F]
    assert len(fin) == 16 and len([r for r in mc.RULES if r.domain == N]) == 4
    for a, b in itertools.combinations(mc.RULES, 2):
        assert a != b


def test_core_is_exactly_president_secretary_treasurer():
    assert mc.CORE_OFFICES == {"president", "secretary", "treasurer"}


def test_core_offices_match_the_committee_service_and_offices_match_the_schema():
    from app.services import committee_service as cs
    assert set(cs.CORE_OFFICES) == set(mc.CORE_OFFICES)
    assert {c for c, *_ in cs.OFFICES} == set(mc.ALL_OFFICES)


# ── added rows: Accountant non-financial, officers as makers (two signees), admin == President ──
ADM = Actor(30, None, frozenset(), society_admin=True)
P_ = A(5, None, mc.PRESIDENT)
S_ = A(4, None, mc.SECRETARY)
T_ = A(3, None, mc.TREASURER)


def test_accountant_non_financial_work_is_checked_by_treasurer_or_core():
    for ok in (TRE, SEC, PRE):
        assert mc.may_check(N, "x", mc.ANY, ACC, ok)
    for no in (SUP, OWN, WM, VP):
        assert not mc.may_check(N, "x", mc.ANY, ACC, no)


def test_core_officer_as_maker_needs_two_other_core_seats():
    assert mc.signoff_complete(N, "x", mc.ANY, P_, [S_, T_])
    assert not mc.signoff_complete(N, "x", mc.ANY, P_, [S_])
    assert not mc.signoff_complete(N, "x", mc.ANY, P_, [S_, S_])            # same person twice
    assert not mc.signoff_complete(N, "x", mc.ANY, P_, [S_, SUP, ACC, OWN])  # non-core signers do not count
    assert not mc.signoff_complete(N, "x", mc.ANY, S_, [S_, T_])            # the maker cannot sign
    assert mc.signoff_complete(N, "x", mc.ANY, T_, [P_, S_])


def test_admin_login_is_the_president_and_counts_as_the_same_seat():
    assert mc.is_core(ADM)
    assert not mc.is_core(ADM, president_seated=False)                       # before a President is seated: plain admin
    assert mc.may_check(F, mc.RECEIPT, mc.CREATE, ACC, ADM)
    assert mc.may_check(N, "x", mc.ANY, SUP, ADM)
    # the admin login cannot be a second signee next to the President ...
    assert not mc.signoff_complete(N, "x", mc.ANY, S_, [P_, ADM])
    # ... nor sign for the President's own entry
    assert not mc.may_check(N, "x", mc.ANY, P_, ADM)
    # but it is a valid signee for the Secretary together with the Treasurer
    assert mc.signoff_complete(N, "x", mc.ANY, S_, [ADM, T_])


def test_a_deputy_standing_in_for_the_president_is_that_seat():
    vp = A(6, None, mc.VICE_PRESIDENT)
    assert mc.signoff_complete(N, "x", mc.ANY, S_, [vp, T_], absent={mc.PRESIDENT})
    assert not mc.signoff_complete(N, "x", mc.ANY, S_, [vp, T_])             # President present: VP is not Core


# ── committee_service.sync_admin_president: SQL shape with a scripted cursor (no DB) ──
class _Cur:
    def __init__(self, admins, seated):
        self.admins, self.seated, self.sql = admins, seated, []
        self._last = None

    def execute(self, sql, params=None):
        self.sql.append((" ".join(sql.split()), params))
        self._last = sql

    def fetchall(self):
        return [{"id": a} for a in self.admins]

    def fetchone(self):
        if self._last and "office_code = 'president'" in self._last:
            return {"x": 1} if self.seated else None
        return {"id": 9}


def test_admin_login_gets_the_president_role_while_a_president_is_seated():
    from app.services import committee_service as cs
    cur = _Cur([2], True)
    cs.sync_admin_president(cur, 1, 5)
    assert any("INSERT INTO user_role_assignments" in q for q, _ in cur.sql)
    assert not any("revoked" in q for q, _ in cur.sql)


def test_admin_login_loses_it_when_the_presidency_is_vacant():
    from app.services import committee_service as cs
    cur = _Cur([2], False)
    cs.sync_admin_president(cur, 1, 5)
    assert any("'revoked'" in q for q, _ in cur.sql)
    assert not any("INSERT INTO user_role_assignments" in q for q, _ in cur.sql)


# ── stale requests widen UP to any Core seat (mirrors fn_mc_reversal_check_error) ───────────────────────────
def test_stale_request_widens_to_core_but_never_to_the_maker_or_a_non_core_seat():
    sec_maker = Actor(40, mc.SECURITY, frozenset())
    treasurer = Actor(41, None, frozenset({mc.TREASURER}))
    supervisor = Actor(42, mc.SUPERVISOR, frozenset())
    args = (mc.FINANCIAL, mc.EXPENSE, mc.REVERSE, sec_maker)
    # the table names the Accountant for a security guard's expense: a treasurer may not check it while fresh ...
    assert mc.may_check(*args, treasurer) is False
    assert mc.may_check(*args, treasurer, stale=True) is True        # ... but may once it has waited STALE_DAYS
    assert mc.may_check(*args, supervisor, stale=True) is False      # widened to Core only, never sideways
    assert mc.may_check(*args, sec_maker, stale=True) is False       # a maker never checks their own entry


def test_stale_never_lets_the_makers_own_seat_sign_a_two_signee_rule():
    pres = Actor(50, None, frozenset({mc.PRESIDENT}))
    pres_admin = Actor(51, None, frozenset({mc.PRESIDENT}), society_admin=True)
    assert mc.may_check(mc.FINANCIAL, mc.EXPENSE, mc.REVERSE, pres, pres_admin, stale=True) is False


# ── a person on leave cannot sign ────────────────────────────────────────────
def test_a_president_on_leave_cannot_check_but_the_vice_president_can():
    away = Actor(5, mc.OWNER, frozenset({mc.PRESIDENT}), on_leave=frozenset({mc.PRESIDENT}))
    absent = frozenset({mc.PRESIDENT})                       # the office is absent while its only holder is on leave
    assert not mc.may_check(F, mc.RECEIPT, mc.CREATE, ACC, away, absent=absent)
    assert mc.may_check(F, mc.RECEIPT, mc.CREATE, ACC, VP, absent=absent)
    assert not mc.may_check(F, mc.RECEIPT, mc.CREATE, ACC, away)          # on leave: no seat even if called


def test_on_leave_alone_removes_the_seat_even_without_the_absent_set():
    away = Actor(5, mc.OWNER, frozenset({mc.PRESIDENT}), on_leave=frozenset({mc.PRESIDENT}))
    assert mc.effective_offices(away.offices, frozenset(), away.on_leave) == frozenset()
    assert not mc.is_core(away)


def test_one_of_two_working_members_on_leave_loses_only_their_own_seat():
    away = Actor(8, mc.OWNER, frozenset({mc.WORKING_MEMBER}), on_leave=frozenset({mc.WORKING_MEMBER}))
    other = A(9, mc.OWNER, mc.WORKING_MEMBER)
    assert mc.effective_offices(away.offices, frozenset(), away.on_leave) == frozenset()
    assert mc.effective_offices(other.offices, frozenset()) == frozenset({mc.WORKING_MEMBER})


def test_a_deputy_who_is_himself_on_leave_does_not_stand_in():
    vp_away = Actor(6, mc.OWNER, frozenset({mc.VICE_PRESIDENT}), on_leave=frozenset({mc.VICE_PRESIDENT}))
    assert mc.effective_offices(vp_away.offices, frozenset({mc.PRESIDENT}), vp_away.on_leave) == frozenset()


def test_the_admin_login_does_not_become_president_while_the_president_is_on_leave():
    admin = Actor(20, None, frozenset(), society_admin=True)
    assert mc.PRESIDENT in mc._eff(admin, frozenset())
    assert mc.PRESIDENT not in mc._eff(admin, frozenset({mc.PRESIDENT}))


def test_quorum_counts_neither_an_absent_principal_nor_an_absent_deputy():
    # President on leave, Vice-President present: seats = Secretary, Treasurer, President (via VP) minus the maker's own
    assert mc.signee_seats_available(ACC, {mc.PRESIDENT, mc.SECRETARY, mc.TREASURER, mc.VICE_PRESIDENT},
                                     absent=frozenset({mc.PRESIDENT}), needed=3)
    # ...but with the Vice-President on leave too nobody stands in for the President
    assert not mc.signee_seats_available(ACC, {mc.PRESIDENT, mc.SECRETARY, mc.TREASURER, mc.VICE_PRESIDENT},
                                         absent=frozenset({mc.PRESIDENT, mc.VICE_PRESIDENT}), needed=3)
