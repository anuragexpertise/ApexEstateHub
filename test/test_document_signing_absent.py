# test/test_document_signing_absent.py
"""A committee member on leave (absent) cannot sign through the signature panel; the Python gate in document_signing."""
from __future__ import annotations

import pytest

from app.services import document_signing as ds


class Db:
    """Answers the committee_offices query (with the leave flag) and ignores everything else."""
    def __init__(self, seats):
        self.seats = seats            # [(id, office_code, on_leave)]

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        if "FROM committee_offices o" in sql:
            return [{"id": i, "office_code": c, "on_leave": lv} for i, c, lv in self.seats]
        return None if fetch_one else []


def test_a_seat_on_leave_is_not_a_signing_capacity():
    db = Db([(1, "secretary", True), (2, "working_committee_member", False)])
    assert [o["office_code"] for o in ds.serving_offices(1, 7, db=db)] == ["working_committee_member"]
    assert len(ds.serving_offices(1, 7, db=db, include_leave=True)) == 2     # display only


def test_absent_member_means_every_seat_on_leave():
    assert ds.absent_member(1, 7, db=Db([(1, "secretary", True)]))
    assert ds.absent_member(1, 7, db=Db([(1, "secretary", True), (2, "working_committee_member", True)]))
    assert not ds.absent_member(1, 7, db=Db([(1, "secretary", True), (2, "working_committee_member", False)]))
    assert not ds.absent_member(1, 7, db=Db([]))                              # not a committee member at all


def test_an_absent_member_is_refused_with_a_clear_message(monkeypatch):
    db = Db([(1, "president", True)])
    monkeypatch.setattr(ds, "item_text", lambda kind, sid, d=None: (1, "text"))
    monkeypatch.setattr(ds, "policy", lambda *a, **k: {"eligible": ["president"], "required": [], "min_signers": 1})
    with pytest.raises(ds.SigningRefused, match="on leave"):
        ds.sign("noc", 5, 7, "pw", db=db)
    # ...and a decline is a signature-panel action too
    with pytest.raises(ds.SigningRefused, match="on leave"):
        ds.sign("noc", 5, 7, "pw", db=db, action="decline", reason="not happy with this one")
