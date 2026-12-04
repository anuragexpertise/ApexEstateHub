"""Tests for Phase 2 fixes: revoke clears verified_by (item 6)."""
from contextlib import contextmanager

from app.services import onboarding_service as ob


class _Cur:
    def __init__(self, log):
        self.log = log
        self.rows = []

    def execute(self, sql, params=None):
        self.log.append((" ".join(sql.split()), params))
        return None

    def fetchone(self):
        if self.rows:
            return self.rows.pop(0)
        return None


class _FakeDB:
    def __init__(self, first_row, second_row):
        self.log = []
        self.first_row = first_row
        self.second_row = second_row

    @contextmanager
    def _conn(self):
        yield self

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        self.log.append((" ".join(sql.split()), params, fetch_one))
        s = sql.upper()
        if "ONBOARDING_EVIDENCE" in s and fetch_one:
            if self.first_row is not None:
                row = self.first_row
                self.first_row = None
                return row
            return self.second_row
        if "UPDATE ONBOARDING_EVIDENCE" in s:
            return None
        return None


def test_revoke_clears_verified_by(monkeypatch):
    fake = _FakeDB(
        first_row={"id": 9},          # evidence exists
        second_row={"id": 9, "manually_verified": False,
                    "verified_by": None, "verified_at": None,
                    "verification_note": None},
    )
    monkeypatch.setattr(ob, "db", fake)

    result = ob.verify_evidence(1, 9, actor_id=42, ok=False, note="revoked")
    assert result is not None
    # The UPDATE must set verified_by=NULL (not 42) when revoking
    update = [q for q in fake.log if q[0].startswith("UPDATE onboarding_evidence")]
    assert len(update) == 1
    params = update[0][1]
    # params: (manually_verified, verified_by, verified_at, verification_note, id)
    assert params[0] is False      # manually_verified = False
    assert params[1] is None       # verified_by = None (cleared on revoke)
    assert params[2] is None       # verified_at = None


def test_verify_sets_verified_by(monkeypatch):
    fake = _FakeDB(
        first_row={"id": 9},
        second_row={"id": 9, "manually_verified": True,
                    "verified_by": 42, "verified_at": "2026-01-01",
                    "verification_note": "ok"},
    )
    monkeypatch.setattr(ob, "db", fake)

    result = ob.verify_evidence(1, 9, actor_id=42, ok=True, note="matches source")
    assert result is not None
    update = [q for q in fake.log if q[0].startswith("UPDATE onboarding_evidence")]
    assert len(update) == 1
    params = update[0][1]
    assert params[0] is True       # manually_verified = True
    assert params[1] == 42         # verified_by = actor_id
    assert params[2] is not None   # verified_at set
