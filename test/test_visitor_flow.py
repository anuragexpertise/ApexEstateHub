# test/test_visitor_flow.py
"""ENIP P3.1: visitor flow. Hermetic (no DB).

Part 1 covers the pure state machine and QR validity window in
app/services/visitor_flow.py. Part 2 covers its wiring into
qr_service.validate_visitor_qr: visit-window enforcement, check-out at the exit
gate, no replay of a used pass, and the per-scanner lookup rate limit.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import patch

import pytest

from app.services import visitor_flow as vf
from app.services.visitor_flow import (
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_ENTERED,
    STATUS_EXITED,
    STATUS_PENDING,
    ScanOutcome,
    VisitorState,
    VisitorWindow,
)
from app.utils.rate_limit import reset as reset_rate_limits

D = date(2026, 11, 10)


def at(h, m=0, day=D):
    return datetime.combine(day, time(h, m))


# ── Part 1: pure logic ───────────────────────────────────────────────────────

class TestValidityWindow:
    def test_both_times_set_adds_grace_to_the_end(self):
        w = VisitorWindow(D, time(10, 0), time(12, 0))
        assert vf.validity_window(w) == (at(10), at(12, 15))
        assert vf.validity_window(w, grace_minutes=0) == (at(10), at(12))

    def test_only_time_from_defaults_to_a_fixed_duration(self):
        w = VisitorWindow(D, time(10, 0), None)
        assert vf.validity_window(w) == (at(10), at(14, 15))

    def test_only_time_to_runs_from_midnight(self):
        w = VisitorWindow(D, None, time(18, 0))
        assert vf.validity_window(w) == (at(0), at(18, 15))

    def test_date_only_pass_is_valid_for_the_whole_day(self):
        # Regression: a date-only pass used to expire at 04:15.
        w = VisitorWindow(D)
        start, expires = vf.validity_window(w)
        assert start == at(0)
        assert expires > at(23, 59)
        assert vf.scan_visitor(STATUS_APPROVED, at(15), w) is ScanOutcome.ENTER_OK
        assert vf.scan_visitor(STATUS_APPROVED, at(23, 30), w) is ScanOutcome.ENTER_OK

    def test_overnight_visit_ends_the_next_day(self):
        w = VisitorWindow(D, time(22, 0), time(2, 0))
        start, expires = vf.validity_window(w)
        assert start == at(22)
        assert expires == at(2, 15, day=D + timedelta(days=1))
        assert vf.scan_visitor(STATUS_APPROVED, at(1, 0, day=D + timedelta(days=1)), w) is ScanOutcome.ENTER_OK


class TestScanVisitor:
    W = VisitorWindow(D, time(10, 0), time(12, 0))

    def test_boundaries(self):
        assert vf.scan_visitor(STATUS_APPROVED, at(9, 59), self.W) is ScanOutcome.NOT_YET
        assert vf.scan_visitor(STATUS_APPROVED, at(10, 0), self.W) is ScanOutcome.ENTER_OK
        assert vf.scan_visitor(STATUS_APPROVED, at(12, 15), self.W) is ScanOutcome.ENTER_OK   # end + grace
        assert vf.scan_visitor(STATUS_APPROVED, at(12, 16), self.W) is ScanOutcome.EXPIRED

    def test_status_outcomes(self):
        assert vf.scan_visitor(STATUS_DENIED, at(11), self.W) is ScanOutcome.DENIED
        assert vf.scan_visitor(STATUS_PENDING, at(11), self.W) is ScanOutcome.NOT_APPROVED
        assert vf.scan_visitor(STATUS_EXITED, at(11), self.W) is ScanOutcome.ALREADY_EXITED

    def test_entered_visitor_can_leave_after_the_window_closed(self):
        # The grace/expiry only gates ENTRY; someone still on site is never stranded.
        assert vf.scan_visitor(STATUS_ENTERED, at(23), self.W) is ScanOutcome.EXIT_OK


class TestTransitions:
    W = VisitorWindow(D, time(10, 0), time(12, 0))

    def test_full_lifecycle_replay(self):
        s = VisitorState(STATUS_APPROVED)
        s, err = vf.enter(s, at(10, 30), self.W)
        assert err is None and s.status == STATUS_ENTERED and s.entered_at == at(10, 30)
        s, err = vf.check_out(s, at(11, 30))
        assert err is None and s.status == STATUS_EXITED
        assert s.entered_at == at(10, 30) and s.exited_at == at(11, 30)

    def test_enter_refused_when_not_approved_or_out_of_window(self):
        for status, now in [(STATUS_PENDING, at(11)), (STATUS_DENIED, at(11)),
                            (STATUS_APPROVED, at(9)), (STATUS_APPROVED, at(13))]:
            s, err = vf.enter(VisitorState(status), now, self.W)
            assert err and s.status == status and s.entered_at is None

    def test_cannot_enter_twice(self):
        s, _ = vf.enter(VisitorState(STATUS_APPROVED), at(11), self.W)
        s2, err = vf.enter(s, at(11, 5), self.W)
        assert err and s2 == s

    def test_check_out_refusals(self):
        assert vf.check_out(VisitorState(STATUS_APPROVED), at(11))[1] == "Cannot exit: visitor has not entered"
        assert vf.check_out(VisitorState(STATUS_PENDING), at(11))[1] == "Cannot exit: visitor has not entered"
        assert vf.check_out(VisitorState(STATUS_EXITED), at(11))[1] == "Already exited"


class TestWindowFromRow:
    def test_none_without_a_visit_date(self):
        assert vf.window_from_row({"visit_date": None}) is None
        assert vf.window_from_row({}) is None
        assert vf.window_from_row(None) is None

    def test_builds_window_and_accepts_a_datetime_date(self):
        row = {"visit_date": datetime(2026, 11, 10, 0, 0), "visit_time_from": time(9), "visit_time_to": None}
        assert vf.window_from_row(row) == VisitorWindow(D, time(9), None)


# ── Part 2: wiring into qr_service.validate_visitor_qr ──────────────────────

IST = timezone(timedelta(hours=5, minutes=30))


class _FakeDB:
    """db._execute stand-in (same shape as test_qr_and_alerts._FakeDB)."""

    def __init__(self, selects, returning=None):
        self._selects = list(selects)
        self._returning = returning
        self.calls = []

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        s = str(sql).upper()
        self.calls.append((s, params))
        if s.lstrip().startswith("SELECT"):
            return self._selects.pop(0) if self._selects else None
        if "RETURNING" in s:
            return self._returning
        return None

    def wrote(self):
        return [c for c in self.calls if c[0].lstrip().startswith(("UPDATE", "INSERT"))]


def _row(status="approved", approved_by=3, visit_date=D, t_from=time(10), t_to=time(12)):
    return {
        "id": 50, "name": "Bob", "status": status, "approved_by": approved_by,
        "flat_number": "A-101", "purpose": "guest", "mobile": "1234",
        "owner_name": "Owner", "owner_phone": "99999", "apartment_id": 7,
        "society_id": 2, "visit_date": visit_date,
        "visit_time_from": t_from, "visit_time_to": t_to,
    }


def _scan(fake, now_ist_dt, mode="entry", scanner=9):
    from app.services.qr_service import validate_visitor_qr
    with patch("app.services.qr_service.db", fake), patch("app.utils.now_ist", return_value=now_ist_dt):
        return validate_visitor_qr(50, 2, security_user_id=scanner, mode=mode)


@pytest.fixture(autouse=True)
def _clean_rate_limits():
    reset_rate_limits()
    yield
    reset_rate_limits()


def ist(h, m=0, day=D):
    return datetime.combine(day, time(h, m), tzinfo=IST)


class TestVisitWindowAtTheGate:
    def test_in_window_pre_approved_visitor_is_admitted(self):
        fake = _FakeDB([_row()], returning={"id": 50})
        res = _scan(fake, ist(11))
        assert res["status"] == "PASS" and res["gate_action"] == "allow"

    def test_before_window_is_denied_and_nothing_is_written(self):
        fake = _FakeDB([_row()])
        res = _scan(fake, ist(8))
        assert res["status"] == "FAIL" and res["gate_action"] == "deny"
        assert "not valid yet" in res["reason"]
        assert fake.wrote() == []

    def test_after_window_is_denied_and_nothing_is_written(self):
        fake = _FakeDB([_row()])
        res = _scan(fake, ist(13))
        assert res["status"] == "FAIL" and res["reason"] == "Visitor pass has expired"
        assert fake.wrote() == []

    def test_other_day_is_expired(self):
        fake = _FakeDB([_row()])
        res = _scan(fake, ist(11, day=D + timedelta(days=1)))
        assert res["status"] == "FAIL" and fake.wrote() == []

    def test_pass_without_visit_date_has_no_window(self):
        fake = _FakeDB([_row(visit_date=None)], returning={"id": 50})
        assert _scan(fake, ist(3))["status"] == "PASS"

    def test_pending_visitor_still_goes_to_owner_confirmation_regardless_of_time(self):
        fake = _FakeDB([_row(status="pending", approved_by=None)])
        res = _scan(fake, ist(23))
        assert res["status"] == "PENDING_CONFIRMATION" and fake.wrote() == []


class TestCheckOutAtTheExitGate:
    def test_entered_visitor_is_checked_out_even_after_the_window(self):
        fake = _FakeDB([_row(status="entered")], returning={"id": 50})
        res = _scan(fake, ist(23), mode="exit")
        assert res["status"] == "PASS" and res["gate_action"] == "allow"
        assert res["reason"] == "Visitor checked out"
        sql, params = fake.wrote()[0]
        assert "STATUS = 'ENTERED'" in sql
        assert params == ("exited", 50, 2)   # one-time pass is used up; scoped to the society

    @pytest.mark.parametrize("status", ["approved", "pending"])
    def test_exit_scan_never_admits_a_visitor_who_has_not_entered(self, status):
        fake = _FakeDB([_row(status=status)])
        res = _scan(fake, ist(11), mode="exit")
        assert res["status"] == "FAIL" and res["gate_action"] == "deny"
        assert fake.wrote() == []

    def test_exit_race_lost_reports_already_checked_out(self):
        fake = _FakeDB([_row(status="entered")], returning=None)
        res = _scan(fake, ist(11), mode="exit")
        assert res["status"] == "PASS" and res["reason"] == "Visitor already checked out"

    def test_repeat_exit_scan_is_harmless(self):
        fake = _FakeDB([_row(status="exited")])
        res = _scan(fake, ist(11), mode="exit")
        assert res["status"] == "PASS" and fake.wrote() == []

    def test_used_pass_cannot_be_replayed_for_entry(self):
        fake = _FakeDB([_row(status="exited")])
        res = _scan(fake, ist(11), mode="entry")
        assert res["status"] == "FAIL" and res["gate_action"] == "deny" and fake.wrote() == []

    def test_entry_rescan_of_an_entered_visitor_is_unchanged(self):
        fake = _FakeDB([_row(status="entered")])
        res = _scan(fake, ist(11), mode="entry")
        assert res["status"] == "PASS" and res["reason"] == "Visitor already admitted"
        assert fake.wrote() == []


class TestLookupRateLimit:
    def test_scanner_is_limited_per_minute(self):
        from app.services import qr_service
        limit = qr_service.VISITOR_SCAN_LIMIT
        for _ in range(limit):
            res = _scan(_FakeDB([_row(status="denied")]), ist(11))
            assert res["reason"] == "Visitor pass was denied"
        res = _scan(_FakeDB([_row(status="denied")]), ist(11))
        assert res["status"] == "FAIL" and "Too many" in res["reason"]

    def test_limit_is_per_scanner_and_checked_before_any_query(self):
        from app.services import qr_service
        for _ in range(qr_service.VISITOR_SCAN_LIMIT):
            _scan(_FakeDB([_row(status="denied")]), ist(11), scanner=9)
        blocked = _FakeDB([_row()])
        assert _scan(blocked, ist(11), scanner=9)["status"] == "FAIL"
        assert blocked.calls == []                                   # no DB work when limited
        other = _scan(_FakeDB([_row(status="denied")]), ist(11), scanner=10)
        assert other["reason"] == "Visitor pass was denied"          # a different scanner is unaffected
