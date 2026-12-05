"""TDS completeness against a REAL Postgres schema (the hermetic fake DB cannot catch a wrong column name).

"TDS deducted" means expenses.tds_pct > 0. Everything is written inside one transaction that is rolled back.

    ESTATEHUB_LIVE_TESTS=1 PGHOST=... PGDATABASE=... PGUSER=... pytest test/test_tds_completeness_live.py
"""
import psycopg2
import psycopg2.extras
import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

pytestmark = [pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON), pytest.mark.postgres_integration]

SOC = 1


def test_check_runs_on_the_real_schema():
    from app.services import auditor_checks as ac
    res = ac.run("tds_completeness", SOC)
    assert res["status"] in ("pass", "finding"), res["note"]


def test_zero_tds_pct_is_flagged_and_positive_tds_pct_is_not(monkeypatch):
    from app.services import auditor_checks as ac
    from database.db_config import connection_params
    conn = psycopg2.connect(**connection_params())
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT id FROM vendors WHERE society_id=%s ORDER BY id LIMIT 1", (SOC,))
        vendor = cur.fetchone()
        cur.execute("SELECT id FROM accounts WHERE society_id=%s ORDER BY id LIMIT 1", (SOC,))
        acc = cur.fetchone()
        if not vendor or not acc:
            pytest.skip("seed has no vendor/account to hang a test expense on")
        ids = {}
        for label, pct in (("zero", 0), ("ten", 10)):
            cur.execute(
                """INSERT INTO expenses (society_id, entity_id, role, expense_date, acc_id, particulars, amount, mode,
                                         tds_pct, status, tds_section)
                   VALUES (%s,%s,'vendor',CURRENT_DATE,%s,%s,10000,'cash',%s,'confirmed','194C') RETURNING id""",
                (SOC, vendor["id"], acc["id"], f"tds-live-{label}", pct))
            ids[label] = cur.fetchone()["id"]

        class _OnThisConn:
            def execute(self, sql, params=None, fetch_one=False, fetch_all=False):
                cur.execute(sql, params or ())
                return [dict(r) for r in cur.fetchall()]

        monkeypatch.setattr(ac, "db", _OnThisConn())
        res = ac.run("tds_completeness", SOC)
        flagged = {str(row[0]) for row in res["rows"]}
        assert str(ids["zero"]) in flagged, "tds_pct = 0 with a TDS section must be flagged"
        assert str(ids["ten"]) not in flagged, "tds_pct > 0 means TDS was deducted"
    finally:
        conn.rollback()
        conn.close()
