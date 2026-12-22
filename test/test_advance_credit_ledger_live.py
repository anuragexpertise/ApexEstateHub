"""Using an advance credit against a bill must also relieve Sundry Debtors, or the ledger says the member owes more
than the bill list does (test_financial_kpis_live.test_total_receivables_ties_to_sundry_debtors)."""
import os
from decimal import Decimal as D

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

psycopg2 = pytest.importorskip("psycopg2")
pytestmark = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)

SOC = 1


@pytest.fixture()
def cur():
    from psycopg2.extras import RealDictCursor
    conn = psycopg2.connect(host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
                            user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"))
    c = conn.cursor(cursor_factory=RealDictCursor)
    yield c
    conn.rollback()
    conn.close()


def _v(cur, sql, a=()):
    cur.execute(sql, a)
    return D(str(list(cur.fetchone().values())[0]))


def test_drawing_down_an_advance_keeps_sundry_debtors_equal_to_open_bills(cur):
    cur.execute("SELECT id FROM apartments WHERE society_id=%s ORDER BY id DESC LIMIT 1", (SOC,))
    apt = cur.fetchone()["id"]
    cur.execute("UPDATE receivables SET status='cancelled' WHERE society_id=%s AND entity_id=%s AND role='apartment' "
                "AND status IN ('pending','partial','unverified','credit')", (SOC, apt))
    cur.execute("SELECT id FROM accounts WHERE society_id=%s AND name ILIKE 'Sundry Debtors' LIMIT 1", (SOC,))
    sdr = cur.fetchone()["id"]
    cur.execute("SELECT id FROM users WHERE society_id=%s LIMIT 1", (SOC,))
    uid = cur.fetchone()["id"]
    cur.execute("SELECT id FROM accounts WHERE society_id=%s AND name ILIKE '%%maintenance%%' ORDER BY id LIMIT 1", (SOC,))
    inc = cur.fetchone()["id"]

    def debtors():
        return _v(cur, "SELECT COALESCE(SUM(CASE WHEN entry_side='Dr' THEN amount ELSE -amount END),0) FROM transactions "
                       "WHERE society_id=%s AND entity_id=%s AND role='apartment' AND status='paid' "
                       "AND acc_id IN (1500,1510,1520)",
                  (SOC, apt))

    base = debtors()
    # an advance of 700 (nothing is due), then a 1000 bill accrued the way billing does
    cur.execute("SELECT fn_pay_apartment_dues_fifo(%s,%s,'cash',%s,'adv')", (apt, 700, uid))
    cur.execute("""INSERT INTO receivables (society_id, entity_id, role, acc_id, description, period_month, due_date,
                   base_amount, amount, paid_amount, status)
                   VALUES (%s,%s,'apartment',%s,'Maintenance',date_trunc('month',CURRENT_DATE)::date,CURRENT_DATE,1000,1000,0,'pending')
                   RETURNING id""", (SOC, apt, inc))
    rid = cur.fetchone()["id"]
    cur.execute("SELECT fn_post_receivable_accrual(%s,%s,%s,'apartment',%s,1000,'bill')", (SOC, rid, apt, inc))
    cur.execute("SELECT fn_apply_advance_credit(%s,'apartment')", (apt,))
    owed = _v(cur, "SELECT COALESCE(SUM(amount-paid_amount),0) FROM receivables WHERE society_id=%s AND entity_id=%s "
                   "AND role='apartment' AND status IN ('pending','partial','unverified')", (SOC, apt))
    assert owed == D("300")
    assert debtors() - base == owed
