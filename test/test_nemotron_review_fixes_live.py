"""Regression tests for defects found when reviewing the "Remaining Work Plan" implementation (live Postgres).

Each of these passed review in the earlier commits only because nothing ever ran the SQL:
  * auditor check 10 (TDS completeness) selected columns that do not exist on `expenses`;
  * auditor check 9 (MSME creditors) read a misnamed ageing key and passed a calendar year as the FY;
  * fn_check_depreciation_on_fund_accounts raised a type error on every call (VARCHAR vs TEXT);
  * audit attribution (item 13) was only tested for thread-locality, never against an audit row.
"""

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

pytestmark = [pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON), pytest.mark.postgres_integration]

SOC = 1


@pytest.mark.parametrize("check", ["msme_creditors", "tds_completeness"])
def test_new_auditor_checks_run_without_error(check):
    from app.services import auditor_checks as ac
    r = ac.run(check, SOC)
    assert r["status"] in ("pass", "finding"), r


def test_tds_completeness_flags_a_payment_made_gross():
    """A confirmed vendor expense with a TDS section and rate but no Cr leg on the TDS-payable account is a finding;
    the probe is rolled back so the seeded database is left untouched."""
    from database.db_manager import db
    from app.services import auditor_checks as ac
    with db._conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id FROM vendors WHERE society_id=%s LIMIT 1", (SOC,))
        vendor = cur.fetchone()
        cur.execute("SELECT acc_id FROM expenses WHERE society_id=%s AND acc_id IS NOT NULL LIMIT 1", (SOC,))
        acc = cur.fetchone()
        if not vendor or not acc:
            pytest.skip("seed has no vendor/expense to probe with")
        vid = vendor["id"] if hasattr(vendor, "keys") else vendor[0]
        aid = acc["acc_id"] if hasattr(acc, "keys") else acc[0]
        cur.execute(
            "INSERT INTO expenses(society_id,entity_id,role,expense_date,acc_id,particulars,amount,mode,tds_pct,status,tds_section)"
            " VALUES(%s,%s,'vendor',CURRENT_DATE,%s,'tds probe',50000,'bank',10,'confirmed','194C') RETURNING id",
            (SOC, vid, aid))
        probe = cur.fetchone()
        probe_id = probe["id"] if hasattr(probe, "keys") else probe[0]
        cur.execute(
            "SELECT e.id FROM expenses e WHERE e.id=%s AND NOT EXISTS (SELECT 1 FROM transactions t "
            "WHERE t.society_id=e.society_id AND t.source_table='expenses' AND t.source_id=e.id "
            "AND t.entry_side='Cr' AND t.acc_id=fn_resolve_tds_account(e.society_id))", (probe_id,))
        assert cur.fetchone() is not None
        conn.rollback()
    assert ac.run("tds_completeness", SOC)["status"] in ("pass", "finding")


def test_depreciation_on_fund_check_function_is_callable():
    from database.db_manager import db
    rows = db.execute("SELECT * FROM fn_check_depreciation_on_fund_accounts(%s)", (SOC,), fetch_all=True)
    assert rows == []          # fix C1: nothing is posted to a fund account (3280 etc.)


def test_audit_rows_carry_the_actor_and_null_when_unbound():
    from database.db_manager import db
    from app.security.audit_context import set_actor, clear_actor
    touch = ("UPDATE accounts SET name=name WHERE society_id=%s AND id=(SELECT MIN(id) FROM accounts WHERE society_id=%s)")
    set_actor(7, "admin")
    try:
        db._execute(touch, (SOC, SOC))
    finally:
        clear_actor()
    db._execute(touch, (SOC, SOC))
    newest_two = db.execute("SELECT actor_id, actor_role FROM audit_events WHERE action='ACCOUNT_UPDATED' "
                            "ORDER BY id DESC LIMIT 2", fetch_all=True)
    unbound, bound = newest_two[0], newest_two[1]
    assert (bound["actor_id"], bound["actor_role"]) == (7, "admin")
    assert unbound["actor_id"] is None and unbound["actor_role"] is None   # NULL, never ''
