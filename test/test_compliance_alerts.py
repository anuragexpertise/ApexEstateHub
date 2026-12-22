"""ENIP P2.2 / P2.3 / P3.2 wiring, without a database: a recording fake stands in for db._execute.

The live counterpart (real Postgres, real notifications) is test/test_enip_followups_live.py."""
from __future__ import annotations

from datetime import date, datetime

from app.services import compliance_alerts as ca
from app.services import job_runner as jr


class FakeDb:
    def __init__(self, obligations=(), concerns=(), breaches=()):
        self.obligations, self.concerns, self.breaches = list(obligations), list(concerns), list(breaches)
        self.inserts: list[dict] = []
        self.notified: list[tuple] = []

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        s = " ".join(sql.split())
        if "FROM society_obligations" in s:
            return self.obligations
        if "FROM concerns" in s:
            return self.concerns
        if "fn_dpdp_breach_intimation_due" in s:
            return self.breaches
        if "fn_dpdp_notify_breach_intimation" in s:
            self.notified.append(params)
            return {"n": 2}
        if s.startswith("INSERT INTO notifications"):
            self.inserts.append(dict(params))
            return [{"?column?": 1}]
        raise AssertionError(f"unexpected SQL: {s[:80]}")


def _ob(i, code, due):
    return {"id": i, "society_id": 1, "rule_code": code, "due_date": due, "reference": None}


def test_obligations_warn_at_30_7_and_overdue_and_not_before():
    due = date(2027, 3, 31)
    expect = {60: None, 31: None, 30: "within 30", 8: "within 30", 7: "within 7", 0: "within 7", -1: "overdue"}
    for days_before, want in expect.items():
        db = FakeDb(obligations=[_ob(1, "society_insurance", due)])
        out = ca.obligation_alerts(db, date.fromordinal(due.toordinal() - days_before))
        if want is None:
            assert out["flagged"] == 0 and not db.inserts, days_before
        else:
            assert out["flagged"] == 1 and want in db.inserts[0]["title"].lower(), (days_before, db.inserts)


def test_obligation_dedupe_key_is_per_obligation_and_bucket():
    db = FakeDb(obligations=[_ob(7, "agm", date(2027, 6, 30))])
    ca.obligation_alerts(db, date(2027, 6, 1))
    assert db.inserts[0]["url"] == "obligation:7:due_within_30" and db.inserts[0]["ntype"] == "obligation"


def test_unknown_rule_codes_are_skipped_not_fatal():
    db = FakeDb(obligations=[_ob(1, "no_such_rule", date(2020, 1, 1))])
    assert ca.obligation_alerts(db, date(2027, 1, 1))["flagged"] == 0


def test_notification_sql_dedupes_and_targets_the_committee():
    sql = " ".join(ca._NOTIFY_COMMITTEE.split())
    assert "FROM committee_offices c" in sql and "c.status = 'active'" in sql and "c.user_id IS NOT NULL" in sql
    assert "NOT EXISTS (SELECT 1 FROM notifications n" in sql and "n.url = %(url)s" in sql


def test_concern_sla_states_and_keys():
    created = datetime(2027, 1, 1, 8, 0)
    rows = [{"id": 1, "society_id": 1, "concern_type": "plumbing", "created_at": created}]
    for as_of, state in ((datetime(2027, 1, 1, 9), None), (datetime(2027, 1, 2, 3), "due_soon"), (datetime(2027, 1, 2, 9), "overdue")):
        db = FakeDb(concerns=rows)
        ca.concern_sla_alerts(db, as_of)
        if state is None:
            assert not db.inserts
        else:
            assert db.inserts[0]["url"] == f"concern-sla:1:{state}" and db.inserts[0]["ntype"] == "concern_sla"


def test_breach_intimation_calls_the_sql_function_per_due_breach():
    db = FakeDb(breaches=[{"society_id": 1, "breach_id": 5}, {"society_id": 2, "breach_id": 9}])
    assert ca.breach_intimations(db) == {"breaches_due": 2, "notified": 4}
    assert db.notified == [(1, 5), (2, 9)]


def test_compliance_job_is_registered_scheduled_and_watched():
    assert "compliance" in jr.JOBS and jr.JOBS["compliance"] is jr.job_compliance
    assert jr.MAX_AGE_HOURS["compliance"] == 26
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    from scripts.run_job import DAILY
    assert "compliance" in DAILY and "/internal/cron/tick" in (root / "cloudflare" / "cron-worker" / "src" / "index.js").read_text()
    assert "`compliance`" in (root / "docs" / "SCHEDULER.md").read_text()
