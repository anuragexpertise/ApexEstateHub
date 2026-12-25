"""One-time, day and period visitor passes; signed VST codes; who may issue a pass. Hermetic (no DB)."""
from datetime import date, datetime, time, timedelta
from unittest.mock import patch

import pytest

from app.services import qr_service, visitor_pass_service
from app.services import visitor_flow as vf
from app.utils.rate_limit import reset as reset_rate_limits
from test.test_visitor_flow import D, _FakeDB, _row, _scan, ist


@pytest.fixture(autouse=True)
def _clean():
    reset_rate_limits()
    yield
    reset_rate_limits()


def _period(status="approved", days=5, t_from=time(8), t_to=time(11)):
    return dict(_row(status=status, t_from=t_from, t_to=t_to),
                pass_type="period", valid_until=D + timedelta(days=days))


@pytest.mark.parametrize("args, reason", [
    (("weekly", None, None), "Choose a pass type."),
    (("one_time", D - timedelta(days=1), None), "Visit date cannot be in the past."),
    (("period", D, None), "A period pass needs a 'valid until' date."),
    (("period", D, D - timedelta(days=1)), "'Valid until' cannot be before the visit date."),
])
def test_bad_terms_are_refused(args, reason):
    assert vf.pass_terms(*args, None, None, D) == (None, reason)


def test_period_is_capped_and_other_types_drop_the_end_date():
    last = D + timedelta(days=vf.MAX_PERIOD_DAYS - 1)
    assert vf.pass_terms("period", D, last, None, None, D)[1] is None
    assert vf.pass_terms("period", D, last + timedelta(days=1), None, None, D)[0] is None
    assert vf.pass_terms("day", None, last, "", "", D)[0] == {
        "pass_type": "day", "visit_date": D, "valid_until": None,
        "visit_time_from": None, "visit_time_to": None}


@pytest.mark.parametrize("when, status", [
    (ist(9), "PASS"),
    (ist(9, day=D + timedelta(days=3)), "PASS"),
    (ist(12, day=D + timedelta(days=3)), "FAIL"),
    (ist(9, day=D + timedelta(days=6)), "FAIL"),
])
def test_period_pass_applies_its_hours_to_every_day(when, status):
    assert _scan(_FakeDB([_period()], returning={"id": 50}), when)["status"] == status


def test_overnight_period_pass_covers_the_next_morning():
    fake = _FakeDB([_period(days=1, t_from=time(22), t_to=time(6))], returning={"id": 50})
    assert _scan(fake, ist(5, day=D + timedelta(days=2)))["status"] == "PASS"


@pytest.mark.parametrize("row, when, expected", [
    (dict(_row(status="entered"), pass_type="day"), ist(11), "approved"),
    (_period(status="entered"), ist(9, day=D + timedelta(days=2)), "approved"),
    (_period(status="entered"), ist(9, day=D + timedelta(days=9)), "exited"),
    (dict(_row(status="entered"), pass_type="one_time"), ist(11), "exited"),
])
def test_exit_reopens_only_a_reusable_pass_that_is_still_valid(row, when, expected):
    fake = _FakeDB([row], returning={"id": 50})
    with patch("app.security.service_guard.audit_event"):
        assert _scan(fake, when, mode="exit")["status"] == "PASS"
    assert fake.wrote()[0][1][0] == expected


def test_missed_exit_scan_does_not_keep_an_expired_pass_alive():
    fake = _FakeDB([_row(status="entered")])
    res = _scan(fake, ist(11, day=D + timedelta(days=1)))
    assert res["status"] == "FAIL" and fake.wrote() == []


def test_typed_unsigned_visitor_code_is_refused_once_the_society_signs():
    with patch.object(qr_service, "_get_signing_secret", return_value="s3cret"):
        res = qr_service.validate_qr_code("2-VST-50", 2, security_user_id=9)
    assert res["status"] == "FAIL" and "not signed" in res["reason"]


def test_signed_visitor_code_reaches_the_visitor_check():
    fake = _FakeDB([{"qr_version": 1}])
    code = qr_service.build_qr_payload(2, "VST", 50, "s3cret", 1)
    with patch.object(qr_service, "db", fake), \
         patch.object(qr_service, "_get_signing_secret", return_value="s3cret"), \
         patch.object(qr_service, "validate_visitor_qr", return_value={"status": "PASS"}) as check:
        assert qr_service.validate_qr_code(code, 2, security_user_id=9) == {"status": "PASS"}
    check.assert_called_once()


def test_visitor_member_cannot_issue_a_pass():
    with patch.object(visitor_pass_service.db, "_execute", return_value={"user_type": "visitor"}), \
         patch.object(visitor_pass_service, "create_walk_in_visitor") as create:
        visitor_id, _terms, message = visitor_pass_service.create_visitor_pass(1, 3, 9, "Ravi")
    assert visitor_id is None and "cannot issue" in message
    create.assert_not_called()
