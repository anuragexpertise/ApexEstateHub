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


# ── "your bill is ready" messages sent by the same 02:00 run ────────────────────────────────────────────────────────

class NoticeDb(FakeDb):
    """FakeDb plus the three lookups the notice step makes: DB clock, last stored watermark, new bills per resident."""
    def __init__(self, ids, bad=(), watermark=None, rows=None):
        super().__init__(ids, bad)
        self.watermark, self.rows, self.window = watermark, rows or [], None

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        if "SELECT NOW()::timestamp" in sql:
            return {"t": "2026-12-22 02:00:05"}
        if "(NOW() - INTERVAL '1 day')" in sql:
            return {"t": "2026-12-21 02:00:05"}
        if "FROM job_runs" in sql:
            return {"t": self.watermark} if self.watermark else None
        if "FROM receivables r" in sql:
            self.window = params
            return self.rows
        return super()._execute(sql, params, fetch_one, fetch_all)


def _row(uid, months=1, total=3600):
    from datetime import date
    return {"user_id": uid, "months": months, "total": total, "first_due": date(2026, 12, 5), "period_month": date(2026, 12, 1)}


def test_each_resident_with_new_bills_is_told_once_and_the_watermark_is_stored():
    db, sent = NoticeDb([1], watermark="2026-12-21 02:00:03", rows=[_row(7), _row(8, months=2, total=7200)]), []
    out = jr.job_billing_cycle(db, notify=lambda *a: sent.append(a))
    assert [s[0] for s in sent] == [7, 8]
    assert sent[0][1:] == (1, 3600, __import__("datetime").date(2026, 12, 5), "Dec 2026")
    assert sent[1][1] == 2
    assert out["notified_owners"] == 2 and out["notify_failed"] == 0 and out["societies_billed"] == 1
    assert out["notified_through"] == "2026-12-22 02:00:05"          # the next run starts here
    assert db.window == ("2026-12-21 02:00:03", "2026-12-22 02:00:05")


def test_first_ever_run_announces_only_the_last_day_not_the_whole_back_catalogue():
    db = NoticeDb([1], watermark=None, rows=[])
    jr.job_billing_cycle(db, notify=lambda *a: None)
    assert db.window == ("2026-12-21 02:00:05", "2026-12-22 02:00:05")


def test_one_failed_message_does_not_stop_the_others_or_fail_billing():
    def flaky(uid, *a):
        if uid == 7:
            raise RuntimeError("push service down")
    db = NoticeDb([1], rows=[_row(7), _row(8)])
    out = jr.job_billing_cycle(db, notify=flaky)
    assert out["notified_owners"] == 1 and out["notify_failed"] == 1


def test_a_broken_notice_step_is_reported_but_never_fails_billing_and_stores_no_watermark():
    class Broken(NoticeDb):
        def _execute(self, sql, *a, **k):
            if "FROM receivables r" in sql:
                raise RuntimeError("db hiccup")
            return super()._execute(sql, *a, **k)
    out = jr.job_billing_cycle(Broken([1]), notify=lambda *a: None)
    assert out["societies_billed"] == 1 and "db hiccup" in out["notify_error"]
    assert "notified_through" not in out                              # so the next run covers the same bills again


def test_a_failing_society_still_lets_the_others_be_told_and_the_job_still_fails():
    db = NoticeDb([1, 2], bad=[2], rows=[_row(7)])
    sent = []
    with pytest.raises(jr.JobFailed) as e:
        jr.job_billing_cycle(db, notify=lambda *a: sent.append(a))
    assert len(sent) == 1
    assert e.value.detail["notified_owners"] == 1 and e.value.detail["notified_through"]
    assert [f["society_id"] for f in e.value.detail["failed"]] == [2]


def test_the_cron_runs_the_notifying_cycle():
    assert jr.JOBS["billing"] is jr.job_billing_cycle
