"""The seed's day-by-day cash-in-hand audit: passes on the real demo society and FAILS when cash goes negative.

Needs a database seeded with society 1 (python3 database/seed.py), as the CI postgres job has.
"""
import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

pytestmark = [pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON), pytest.mark.postgres_integration]


@pytest.fixture()
def seeded():
    from database import seed
    conn = seed.get_conn()
    cur = conn.cursor()
    if not seed._one(cur, "SELECT 1 FROM societies WHERE id=%s", (seed.SOCIETY_ID,)):
        conn.close()
        pytest.skip("demo society is not seeded in this database")
    yield seed, conn, cur
    conn.rollback()      # every case below mutates inside a transaction that is never committed
    conn.close()


def test_the_seeded_year_never_has_negative_cash_in_hand(seeded, capsys):
    seed, conn, cur = seeded
    days = seed._one(cur, """
        SELECT MIN(fn_cih_balance_asof(%s, d::date)) AS lowest
          FROM generate_series(%s::date, %s::date, interval '1 day') d""",
        (seed.SOCIETY_ID, seed.SEED_FY_START, seed.SEED_CUTOFF_DATE))
    assert days["lowest"] >= 0
    seed.audit_seed_invariants(cur, seed.SOCIETY_ID)
    out = capsys.readouterr().out
    assert "Cash-in-Hand never negative on any day" in out and "Cash-in-Hand is negative on" not in out


def test_the_audit_fails_when_cash_in_hand_goes_negative(seeded, capsys):
    seed, conn, cur = seeded
    # Drop the opening cash below the first petty-cash expense (1,200 on 14 Apr 2026), uncommitted.
    cur.execute("""UPDATE brought_forward b SET bf_amount = 100
                     FROM accounts a
                    WHERE a.id = b.acc_id AND a.society_id = b.society_id AND a.society_id = %s
                      AND a.tab_name = 'CiH' AND b.financial_year = %s""", (seed.SOCIETY_ID, seed.BF_FY))
    assert cur.rowcount == 1
    assert seed.audit_seed_invariants(cur, seed.SOCIETY_ID) is False
    out = capsys.readouterr().out
    assert "Cash-in-Hand is negative on" in out
