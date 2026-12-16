# test/test_maker_checker_completions.py
"""The spec gaps filled in app/security/maker_checker.py. Pure unit tests; no DB."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app.security import maker_checker as mc
from app.security.maker_checker import Actor

F, N = mc.FINANCIAL, mc.NON_FINANCIAL
POL = mc.Policy(Decimal(20000), 2)


def A(uid, fn=None, *offices, apt=None, admin=False):
    return Actor(uid, fn, frozenset(offices), society_admin=admin, apartment_id=apt)


ACC, SUP = A(1, mc.ACCOUNTANT), A(2, mc.SUPERVISOR)
TRE, SEC, PRE = A(3, None, mc.TREASURER), A(4, None, mc.SECRETARY), A(5, None, mc.PRESIDENT)
VP, JS = A(6, None, mc.VICE_PRESIDENT), A(7, None, mc.JOINT_SECRETARY)
OWN, GUARD = A(10, mc.OWNER), A(11, mc.SECURITY)
ADM = A(9, None, admin=True)          # society admin login: no seat of its own, equals the President once seated
SYS = A(0, mc.SYSTEM)


# ── officers as financial makers ─────────────────────────────────────────────
def test_core_receipt_creation_has_no_checker():
    for maker in (TRE, SEC, PRE):
        v = mc.evaluate(F, mc.RECEIPT, mc.CREATE, maker)
        assert v.state == mc.AUTO and v.needed == 0
        assert mc.needs_checker(F, mc.RECEIPT, mc.CREATE, maker) is False
        assert mc.signoff_complete(F, mc.RECEIPT, mc.CREATE, maker, [])
        assert not mc.may_check(F, mc.RECEIPT, mc.CREATE, maker, ACC)   # and nobody is asked


@pytest.mark.parametrize("activity,action", [(mc.RECEIPT, mc.REVERSE), (mc.EXPENSE, mc.CREATE), (mc.EXPENSE, mc.REVERSE)])
def test_core_maker_needs_two_other_core_seats(activity, action):
    assert mc.needs_checker(F, activity, action, SEC) is True
    assert mc.evaluate(F, activity, action, SEC).needed == 2
    assert not mc.signoff_complete(F, activity, action, SEC, [PRE])            # one is not enough
    assert mc.signoff_complete(F, activity, action, SEC, [PRE, TRE])
    assert not mc.signoff_complete(F, activity, action, SEC, [PRE, A(4, None, mc.PRESIDENT)])   # the maker is never a signee
    assert not mc.may_check(F, activity, action, SEC, ACC)                      # accountant cannot stand in for Core


def test_one_person_holding_two_offices_signs_once():
    both = A(8, None, mc.PRESIDENT, mc.TREASURER)
    assert not mc.signoff_complete(F, mc.EXPENSE, mc.CREATE, SEC, [both])
    assert not mc.signoff_complete(F, mc.EXPENSE, mc.CREATE, SEC, [both, both])
    assert mc.signoff_complete(F, mc.EXPENSE, mc.CREATE, SEC, [both, TRE])


def test_admin_login_and_president_are_one_signee():
    assert not mc.signoff_complete(F, mc.EXPENSE, mc.CREATE, SEC, [PRE, ADM])
    assert mc.signoff_complete(F, mc.EXPENSE, mc.CREATE, SEC, [ADM, TRE])
    # no President seated: the admin login is nothing but the onboarding admin and signs nothing
    assert not mc.may_check(F, mc.EXPENSE, mc.CREATE, SEC, ADM, president_seated=False)


# ── system postings ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("activity", [mc.RECEIPT, mc.EXPENSE])
@pytest.mark.parametrize("action", [mc.CREATE, mc.REVERSE])
def test_system_postings_have_no_checker(activity, action):
    assert mc.evaluate(F, activity, action, SYS).state == mc.AUTO
    assert mc.needs_checker(F, activity, action, SYS) is False


def test_amount_ladder_never_touches_a_system_posting():
    assert mc.evaluate(F, mc.EXPENSE, mc.CREATE, SYS, amount=900000, policy=POL).state == mc.AUTO


# ── amount ladder ────────────────────────────────────────────────────────────
def test_expense_above_threshold_needs_two_core_seats_even_from_the_accountant():
    small = mc.evaluate(F, mc.EXPENSE, mc.CREATE, ACC, [TRE], amount=20000, policy=POL)
    assert small.state == mc.APPROVED and small.needed == 1                   # at the threshold: unchanged
    big = mc.evaluate(F, mc.EXPENSE, mc.CREATE, ACC, [TRE], amount=20000.01, policy=POL)
    assert big.state == mc.PENDING and big.needed == 2
    assert mc.evaluate(F, mc.EXPENSE, mc.CREATE, ACC, [TRE, PRE], amount=50000, policy=POL).state == mc.APPROVED


def test_front_line_expense_above_threshold_skips_the_accountant():
    assert mc.may_check(F, mc.EXPENSE, mc.CREATE, GUARD, ACC, amount=1000, policy=POL)
    assert not mc.may_check(F, mc.EXPENSE, mc.CREATE, GUARD, ACC, amount=21000, policy=POL)
    assert mc.evaluate(F, mc.EXPENSE, mc.CREATE, GUARD, [TRE, SEC], amount=21000, policy=POL).state == mc.APPROVED


def test_big_receipt_reversal_needs_two_core_seats_but_a_big_receipt_does_not():
    assert mc.evaluate(F, mc.RECEIPT, mc.CREATE, OWN, [ACC], amount=500000, policy=POL).state == mc.APPROVED
    assert mc.evaluate(F, mc.RECEIPT, mc.REVERSE, OWN, [ACC], amount=500000, policy=POL).state == mc.PENDING
    assert mc.evaluate(F, mc.RECEIPT, mc.REVERSE, OWN, [ACC], amount=500, policy=POL).state == mc.APPROVED


def test_min_signers_is_honoured():
    pol3 = mc.Policy(Decimal(1000), 3)
    assert mc.evaluate(F, mc.EXPENSE, mc.CREATE, ACC, [TRE, PRE], amount=5000, policy=pol3).state == mc.PENDING
    assert mc.evaluate(F, mc.EXPENSE, mc.CREATE, ACC, [TRE, PRE, SEC], amount=5000, policy=pol3).state == mc.APPROVED


# ── conflicts of interest ────────────────────────────────────────────────────
def test_nobody_from_the_makers_flat_or_the_subject_flat_checks():
    maker, kin = A(10, mc.OWNER, apt=7), A(30, mc.ACCOUNTANT, apt=7)
    assert not mc.may_check(F, mc.RECEIPT, mc.CREATE, maker, kin)                 # same household
    assert mc.may_check(F, mc.RECEIPT, mc.CREATE, maker, A(30, mc.ACCOUNTANT, apt=8))
    assert not mc.may_check(F, mc.RECEIPT, mc.CREATE, maker, A(30, mc.ACCOUNTANT, apt=9), subject_apartment_id=9)
    assert not mc.may_check(F, mc.EXPENSE, mc.CREATE, GUARD, A(3, None, mc.TREASURER, apt=4), subject_apartment_id=4)


# ── quorum, absence, deputies ────────────────────────────────────────────────
def test_quorum_needs_two_other_core_seats():
    assert mc.signee_seats_available(SEC, {mc.PRESIDENT, mc.SECRETARY, mc.TREASURER})
    assert not mc.signee_seats_available(SEC, {mc.PRESIDENT, mc.SECRETARY})        # Treasurer vacant
    assert not mc.signee_seats_available(SEC, {mc.SECRETARY})


def test_a_deputy_fills_an_absent_principals_seat_for_quorum():
    seated = {mc.PRESIDENT, mc.SECRETARY, mc.VICE_PRESIDENT}                        # Treasurer vacant, no deputy
    assert not mc.signee_seats_available(SEC, seated, absent=mc.absent_offices(seated))
    seated2 = {mc.SECRETARY, mc.TREASURER, mc.VICE_PRESIDENT}                       # President vacant, VP seated
    assert mc.signee_seats_available(SEC, seated2, absent=mc.absent_offices(seated2))


def test_absent_offices_are_vacant_seats_plus_declared_absences():
    seated = {mc.PRESIDENT, mc.SECRETARY, mc.TREASURER}
    day = date(2026, 12, 16)
    assert mc.PRESIDENT not in mc.absent_offices(seated, asof=day)
    away = [(mc.PRESIDENT, date(2026, 12, 10), date(2026, 12, 20))]
    assert mc.PRESIDENT in mc.absent_offices(seated, away, asof=day)
    assert mc.PRESIDENT not in mc.absent_offices(seated, away, asof=date(2026, 12, 21))
    assert mc.PRESIDENT in mc.absent_offices(seated, [(mc.PRESIDENT, date(2026, 12, 1), None)], asof=day)
    assert mc.VICE_PRESIDENT in mc.absent_offices(seated, asof=day)                  # vacant optional seat


def test_vice_president_signs_as_president_only_while_the_president_is_away():
    away = mc.absent_offices({mc.SECRETARY, mc.TREASURER, mc.VICE_PRESIDENT, mc.PRESIDENT},
                             [(mc.PRESIDENT, date(2026, 1, 1), None)], asof=date(2026, 12, 16))
    assert mc.signoff_complete(F, mc.EXPENSE, mc.CREATE, SEC, [VP, TRE], absent=away)
    assert not mc.signoff_complete(F, mc.EXPENSE, mc.CREATE, SEC, [VP, TRE])        # president present: VP is a member


# ── reversal ─────────────────────────────────────────────────────────────────
def test_reversal_kind():
    assert mc.reversal_kind("pending") == "void" and mc.reversal_kind("confirmed") == "contra"
    assert mc.reversal_kind("cancelled") is None and mc.reversal_kind("rejected") is None


@pytest.mark.parametrize("kw,fragment", [
    (dict(status="cancelled", reason="duplicate entry"), "already reversed"),
    (dict(status="confirmed", reason="duplicate entry", already_reversed=True), "already reversed"),
    (dict(status="rejected", reason="duplicate entry"), "cannot be reversed"),
    (dict(status="confirmed", reason="short"), "reason"),
    (dict(status="confirmed", reason="   "), "reason"),
    (dict(status="confirmed", reason="duplicate entry", reconciled=True), "reconciliation"),
    (dict(status="confirmed", reason="duplicate entry", fy_locked=True), "locked"),
])
def test_reversal_refusals(kw, fragment):
    assert fragment in mc.reversal_error(**kw)


def test_reversal_allowed_and_a_locked_period_does_not_block_voiding_a_pending_entry():
    assert mc.reversal_error(status="confirmed", reason="wrong flat credited") is None
    assert mc.reversal_error(status="pending", reason="wrong flat credited", fy_locked=True) is None


# ── staleness and segregation ────────────────────────────────────────────────
def test_stale_requests():
    now = datetime(2026, 12, 16, 12, 0)
    assert not mc.is_stale(now - timedelta(days=7), now)
    assert mc.is_stale(now - timedelta(days=7, seconds=1), now)
    assert mc.is_stale(now - timedelta(days=2), now, max_days=1)


def test_segregation_of_duties():
    assert mc.sod_conflicts({"vendor_create": 1, "invoice_approve": 1, "payment_release": 1})
    assert not mc.sod_conflicts({"vendor_create": 1, "invoice_approve": 1, "payment_release": 2})
    assert mc.sod_conflicts({"vendor_create": 1, "invoice_approve": 1, "payment_release": 2}, strict=True)
    assert not mc.sod_conflicts({"vendor_create": 1, "invoice_approve": 2, "payment_release": 3}, strict=True)
    assert not mc.sod_conflicts({})


def test_no_rule_is_denied_not_guessed():
    v = mc.evaluate(F, mc.RECEIPT, mc.CREATE, A(20, None))
    assert v.state == mc.DENIED and mc.needs_checker(F, mc.RECEIPT, mc.CREATE, A(20, None)) is None
