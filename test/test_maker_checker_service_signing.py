"""Password-signed reversals and checks (hermetic: the database is replaced by a recording fake)."""
import pytest

from app.services import document_signing as ds
from app.services import maker_checker_service as mcs


class FakeDb:
    """Answers _row()/_rows() by substring match and records the statements sent."""

    def __init__(self, answers):
        self.answers, self.sent = answers, []

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        self.sent.append(sql)
        for needle, result in self.answers.items():
            if needle in sql:
                return result if (fetch_one or not isinstance(result, list)) and not fetch_all else result
        return None if fetch_one else []


def test_a_checker_cannot_sign_by_pressing_the_makers_button():
    db = FakeDb({"FROM mc_reversal_requests WHERE society_id": {"id": 9, "requested_by": 1}})
    ok, msg = mcs.reversal_gate("receipts", 5, 1, actor_id=2, reason="entered twice by mistake", db=db)
    assert ok is False and "To Do" in msg and "#9" in msg
    assert not any("fn_mc_reversal_gate" in q for q in db.sent)           # never reached the database gate


def test_the_maker_may_press_it_again():
    db = FakeDb({"FROM mc_reversal_requests WHERE society_id": {"id": 9, "requested_by": 1},
                 "fn_mc_reversal_gate": {"proceed": False, "msg": "waiting", "request_id": 9}})
    ok, msg = mcs.reversal_gate("receipts", 5, 1, actor_id=1, reason="entered twice by mistake", db=db)
    assert ok is False and msg == "waiting"
    assert any("fn_mc_reversal_gate" in q for q in db.sent)


def test_a_wrong_password_records_no_proof_and_no_signature(monkeypatch):
    db = FakeDb({"FROM mc_reversal_requests WHERE id": {"id": 9, "resource_type": "receipts", "resource_id": 5,
                                                          "reason": "entered twice by mistake", "status": "pending"},
                 "fn_mc_reversal_check_error": {"e": None}})

    def refuse(user_id, password):
        raise ds.SigningRefused("The password did not match.")
    monkeypatch.setattr(ds, "_confirm_password", refuse)
    ok, msg, run = mcs.approve_reversal(1, 9, 2, "wrong", db=db)
    assert (ok, run) == (False, None) and "password" in msg.lower()
    assert not any("fn_mc_record_proof" in q or "fn_mc_reversal_gate" in q for q in db.sent)


def test_a_right_password_records_a_proof_before_the_gate(monkeypatch):
    db = FakeDb({"FROM mc_reversal_requests WHERE id": {"id": 9, "resource_type": "receipts", "resource_id": 5,
                                                          "reason": "entered twice by mistake", "status": "pending"},
                 "fn_mc_reversal_check_error": {"e": None},
                 "FROM mc_reversal_requests WHERE society_id": None,
                 "fn_mc_reversal_gate": {"proceed": True, "msg": "", "request_id": 9}})
    monkeypatch.setattr(ds, "_confirm_password", lambda u, p: None)
    monkeypatch.setattr(ds, "_audit", lambda *a, **k: None)
    ok, msg, run = mcs.approve_reversal(1, 9, 2, "right", db=db)
    assert ok and run == ("receipts", 5)
    proof = next(i for i, q in enumerate(db.sent) if "fn_mc_record_proof" in q)
    gate = next(i for i, q in enumerate(db.sent) if "fn_mc_reversal_gate" in q)
    assert proof < gate


def test_refusing_a_check_needs_no_password(monkeypatch):
    db = FakeDb({"fn_mc_check_decide": {"done": True, "new_status": "rejected", "msg": ""}})
    monkeypatch.setattr(ds, "_confirm_password", lambda u, p: pytest.fail("a refusal must not ask for a password"))
    ok, msg, status = mcs.decide_check(1, 3, 2, False, "not needed, duplicate", db=db)
    assert ok and status == "rejected"
    assert not any("fn_mc_record_proof" in q for q in db.sent)


def test_known_divergences_lists_exactly_the_open_points():
    """Seven entries, one per open point. Adding or removing one is a deliberate change to this test."""
    from app.security import maker_checker as mc
    entries = mc.KNOWN_DIVERGENCES
    assert len(entries) == 7
    keywords = ("concern closure", "own approval rules", "password", "SoD rule", "one vote per FLAT",
                "Vice-President / Joint Secretary", "In office / On leave")
    for keyword, entry in zip(keywords, entries):
        assert keyword in " ".join(entry.split()), (keyword, entry[:60])
    sod = entries[3]
    assert "approval ladder" in sod and "payment release" in sod       # the ladder step is now logged, not listed as a gap


def test_leave_switch_passes_the_state_to_the_database_and_reports_it():
    db = FakeDb({"fn_committee_set_leave": {"ok": True, "msg": "You are on leave.", "on_leave": True}})
    ok, msg, leave = mcs.set_leave(1, 7, True, db=db)
    assert ok and leave and "leave" in msg
    db = FakeDb({"fn_committee_set_leave": {"ok": False, "msg": "You hold no committee office today", "on_leave": False}})
    ok, msg, leave = mcs.set_leave(1, 8, True, db=db)
    assert not ok and not leave


def test_on_leave_reads_the_database_flag():
    assert mcs.on_leave(1, 7, db=FakeDb({"fn_committee_on_leave": {"l": True}})) is True
    assert mcs.on_leave(1, 7, db=FakeDb({"fn_committee_on_leave": {"l": False}})) is False
