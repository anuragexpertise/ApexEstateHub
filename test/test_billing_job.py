"""job_billing: every active society is billed, one failure does not stop the others, and the failure is reported."""
import pytest
from app.services import job_runner as jr


class FakeDb:
    def __init__(self, ids, bad=()):
        self.ids, self.bad, self.calls = ids, set(bad), []

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        if "FROM societies" in sql:
            return [{"id": i} for i in self.ids]
        sid = params[0]
        if sid in self.bad:
            raise RuntimeError("boom")
        self.calls.append((sql.split("(")[0].replace("SELECT ", "").strip(), sid))
        return None


def test_every_active_society_is_billed_and_interest_accrued():
    db = FakeDb([1, 2])
    out = jr.job_billing(db)
    assert out == {"societies_billed": 2, "failed": []}
    assert db.calls == [("fn_auto_generate_receivables", 1), ("fn_apply_receivable_interest", 1),
                        ("fn_auto_generate_receivables", 2), ("fn_apply_receivable_interest", 2)]


def test_one_failing_society_does_not_stop_the_rest_but_fails_the_job():
    db = FakeDb([1, 2, 3], bad=[2])
    with pytest.raises(jr.JobFailed) as e:
        jr.job_billing(db)
    assert e.value.detail["societies_billed"] == 2
    assert [f["society_id"] for f in e.value.detail["failed"]] == [2]


def test_billing_is_registered_and_watched():
    assert "billing" in jr.JOBS and "billing" in jr.MAX_AGE_HOURS
