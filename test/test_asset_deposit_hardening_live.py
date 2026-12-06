"""
Security / functional hardening of asset and deposit purchase and disposal (database/estatehub.sql).

Covers: tenant scoping of the disposal functions, account-class validation on purchase, date / ITC / TDS validation,
interest-gain-loss posting on deposit disposal, the GST-on-disposal posting (account tab 'GSTD'), the CGST/SGST rounding
split, the receipt/expense guard, and the reversal functions.

The first test reads the SQL file only. The rest are live tests against a REAL throwaway Postgres, rolled back:

    ESTATEHUB_LIVE_TESTS=1 PGHOST=... PGDATABASE=... PGUSER=... pytest test/test_asset_deposit_hardening_live.py
"""
import os
from datetime import date, timedelta
from pathlib import Path

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

SQL = (Path(__file__).resolve().parent.parent / "database" / "estatehub.sql").read_text(encoding="utf-8")


def test_gst_disposal_account_tab_matches_the_chart():
    assert "tab_name = 'GSTDisp'" not in SQL, "the chart's GST on Asset Disposal tab is 'GSTD'"
    assert "tab_name = 'GSTD'" in SQL


_skip = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)


def live(fn):
    return pytest.mark.postgres_integration(_skip(fn))


psycopg2 = pytest.importorskip("psycopg2")
SOC = 1
OTHER_SOC = 99999
BANK = 1311
INV, MCH, INCOME = 1200, 1140, 4120
TODAY = date.today()
D_BUY = (TODAY - timedelta(days=120)).isoformat()
D_SELL = (TODAY - timedelta(days=5)).isoformat()


@pytest.fixture()
def conn():
    c = psycopg2.connect(host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
                         user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"))
    cur = c.cursor()
    cur.execute("SELECT to_regprocedure('fn_reverse_deposit_disposal(integer,integer,integer,text,date)') IS NOT NULL")
    if not cur.fetchone()[0]:
        c.close()
        pytest.skip("the hardened estatehub.sql is not installed in this database")
    yield c
    c.rollback()
    c.close()


@pytest.fixture()
def cur(conn):
    return conn.cursor()


@pytest.fixture()
def admin(cur):
    cur.execute("SELECT id FROM users WHERE society_id=%s AND role='admin' ORDER BY id LIMIT 1", (SOC,))
    return cur.fetchone()[0]


def err(cur, sql, params=()):
    """Run a statement that must fail; return the message and keep the transaction usable."""
    cur.execute("SAVEPOINT s")
    try:
        cur.execute(sql, params)
    except psycopg2.Error as e:
        cur.execute("ROLLBACK TO SAVEPOINT s")
        return str(e)
    cur.execute("RELEASE SAVEPOINT s")
    return None


def buy_asset(cur, admin, name="Hardening Pump", value=10000, acc=MCH, day=D_BUY, itc=0, rate=None, mode="bank", sno="HP-1"):
    cur.execute("SELECT * FROM fn_buy_asset(%s,'ACME',%s,%s,%s,%s,%s::date,NULL,%s,%s,NULL,%s,%s)",
                (SOC, name, sno, value, acc, day, mode, admin, itc, rate))
    return cur.fetchone()


def buy_deposit(cur, admin, name="Hardening FD", value=150000, acc=INV, day=D_BUY, mode="bank", **kw):
    cur.execute("SELECT * FROM fn_buy_deposit(%s,%s,'HFD1',%s,%s,%s::date,%s,%s,NULL,%s,%s,%s)",
                (SOC, name, value, acc, day, mode, admin, kw.get("inst"), kw.get("mat"), kw.get("rate")))
    return cur.fetchone()


def legs(cur, table, sid):
    cur.execute("""SELECT acc_id, entry_side, amount FROM transactions WHERE source_table=%s AND source_id=%s
                    AND NOT is_reversal ORDER BY id""", (table, sid))
    return [(a, s, float(m)) for a, s, m in cur.fetchall()]


def balanced(cur, jid):
    cur.execute("SELECT COALESCE(SUM(CASE WHEN entry_side='Dr' THEN amount ELSE -amount END),0) FROM transactions "
                "WHERE journal_id=%s", (jid,))
    return float(cur.fetchone()[0]) == 0.0


# ── purchase ────────────────────────────────────────────────────────────────────────────────────────────────
@live
def test_asset_purchase_refuses_a_non_asset_account(cur, admin):
    for acc in (INCOME, 1190, 1100, BANK):           # income, accumulated depreciation, FA header, a bank account
        assert "not a fixed-asset class account" in err(
            cur, "SELECT * FROM fn_buy_asset(%s,'A','x','s',100,%s,CURRENT_DATE,NULL,'bank',%s)", (SOC, acc, admin)), acc


@live
def test_asset_purchase_validates_itc_date_rate_and_duplicates(cur, admin):
    assert "itc_claimed must be between" in err(
        cur, "SELECT * FROM fn_buy_asset(%s,'A','x','s',100,%s,CURRENT_DATE,NULL,'bank',%s,NULL,500)", (SOC, MCH, admin))
    assert "cannot be paid in neft mode" in err(
        cur, "SELECT * FROM fn_buy_asset(%s,'A','x','s',100,%s,CURRENT_DATE,NULL,'neft',%s)", (SOC, MCH, admin))
    assert "future" in err(
        cur, "SELECT * FROM fn_buy_asset(%s,'A','x','s',100,%s,CURRENT_DATE+1,NULL,'bank',%s)", (SOC, MCH, admin))
    assert "depreciation_rate" in err(
        cur, "SELECT * FROM fn_buy_asset(%s,'A','x','s',100,%s,CURRENT_DATE,NULL,'bank',%s,NULL,0,150)", (SOC, MCH, admin))
    buy_asset(cur, admin)
    assert "duplicate submission" in err(
        cur, "SELECT * FROM fn_buy_asset(%s,'ACME','Hardening Pump','HP-1',10000,%s,%s::date,NULL,'bank',%s)",
        (SOC, MCH, D_BUY, admin))


@live
def test_asset_purchase_stores_itc_and_rate_atomically(cur, admin):
    aid = buy_asset(cur, admin, itc=900, rate=12.5)[0]
    cur.execute("SELECT itc_claimed, depreciation_rate FROM assets WHERE id=%s", (aid,))
    assert cur.fetchone() == (900, 12.5)
    aid2 = buy_asset(cur, admin, name="Default rate", sno="HP-2")[0]
    cur.execute("SELECT depreciation_rate FROM assets WHERE id=%s", (aid2,))
    assert float(cur.fetchone()[0]) == 15.0           # the account's own rate (Machinery) is kept when none is given


@live
def test_deposit_purchase_validation(cur, admin):
    assert "not an investment account" in err(
        cur, "SELECT * FROM fn_buy_deposit(%s,'d','i',100,%s,CURRENT_DATE,'bank',%s)", (SOC, MCH, admin))
    assert "cannot be bought in cash mode" in err(
        cur, "SELECT * FROM fn_buy_deposit(%s,'d','i',100,%s,CURRENT_DATE,'cash',%s)", (SOC, INV, admin))
    assert "future" in err(
        cur, "SELECT * FROM fn_buy_deposit(%s,'d','i',100,%s,CURRENT_DATE+1,'bank',%s)", (SOC, INV, admin))
    assert "maturity_date" in err(
        cur, "SELECT * FROM fn_buy_deposit(%s,'d','i',100,%s,CURRENT_DATE,'bank',%s,NULL,NULL,CURRENT_DATE-5)", (SOC, INV, admin))
    did = buy_deposit(cur, admin, inst="coop_bank", mat=TODAY.isoformat(), rate=7.25)[0]
    cur.execute("SELECT institution_type, maturity_date, interest_rate FROM deposits WHERE id=%s", (did,))
    inst, mat, rate = cur.fetchone()
    assert inst == "coop_bank" and mat == TODAY and float(rate) == 7.25


# ── disposal: tenant scoping and validation ────────────────────────────────────────────────────────────────
@live
def test_disposals_of_another_societys_holdings_are_refused(cur, admin):
    aid = buy_asset(cur, admin)[0]
    did = buy_deposit(cur, admin)[0]
    assert "Asset not found" in err(
        cur, "SELECT * FROM fn_dispose_asset(%s,9000,'bank',%s,%s::date,NULL,NULL,0,%s)", (aid, admin, D_SELL, OTHER_SOC))
    assert "Deposit not found" in err(
        cur, "SELECT * FROM fn_dispose_deposit(%s,9000,'bank',%s,%s::date,NULL,NULL,0,%s)", (did, admin, D_SELL, OTHER_SOC))
    cur.execute("SELECT disposed FROM assets WHERE id=%s", (aid,))
    assert cur.fetchone()[0] is False
    # the owner's own society still works
    cur.execute("SELECT * FROM fn_dispose_asset(%s,9000,'bank',%s,%s::date,NULL,NULL,0,%s)", (aid, admin, D_SELL, SOC))
    assert balanced(cur, cur.fetchone()[2])


@live
def test_disposal_date_and_tds_validation(cur, admin):
    aid = buy_asset(cur, admin)[0]
    did = buy_deposit(cur, admin)[0]
    for fn, ident in (("fn_dispose_asset", aid), ("fn_dispose_deposit", did)):
        assert "cannot be before the purchase date" in err(
            cur, f"SELECT * FROM {fn}(%s,9000,'bank',%s,%s::date)", (ident, admin, (TODAY - timedelta(days=300)).isoformat()))
        assert "future" in err(cur, f"SELECT * FROM {fn}(%s,9000,'bank',%s,CURRENT_DATE+1)", (ident, admin))
        assert "cannot be negative" in err(
            cur, f"SELECT * FROM {fn}(%s,9000,'bank',%s,%s::date,NULL,NULL,-5)", (ident, admin, D_SELL))


# ── deposit disposal accounting ─────────────────────────────────────────────────────────────────────────────
@live
def test_deposit_maturing_with_interest_books_the_interest_and_relieves_cost(cur, admin):
    did = buy_deposit(cur, admin)[0]
    cur.execute("SELECT * FROM fn_dispose_deposit(%s,160000,'bank',%s,%s::date,NULL,NULL,700,%s)", (did, admin, D_SELL, SOC))
    _r, _t, jid = cur.fetchone()
    cur.execute("SELECT id FROM accounts WHERE society_id=%s AND tab_name='IntFD'", (SOC,))
    int_fd = cur.fetchone()[0]
    book = {(a, s): m for a, s, m in legs(cur, "deposits", did) if s == "Cr" or a != INV}
    assert book[(INV, "Cr")] == 150000.0                # relieved at cost, NOT at the 160000 proceeds
    assert book[(int_fd, "Cr")] == 10000.0              # the interest now reaches income
    assert book[(1350, "Dr")] == 700.0 and book[(BANK, "Dr")] == 159300.0
    assert balanced(cur, jid)
    cur.execute("""SELECT COALESCE(SUM(CASE WHEN entry_side='Dr' THEN amount ELSE -amount END),0) FROM transactions
                    WHERE source_table='deposits' AND source_id=%s AND acc_id=%s""", (did, INV))
    assert float(cur.fetchone()[0]) == 0.0              # the investment account for this deposit nets to nil


@live
def test_deposit_sold_at_a_loss_books_the_loss(cur, admin):
    did = buy_deposit(cur, admin)[0]
    cur.execute("SELECT * FROM fn_dispose_deposit(%s,140000,'bank',%s,%s::date,NULL,NULL,0,%s)", (did, admin, D_SELL, SOC))
    jid = cur.fetchone()[2]
    cur.execute("SELECT id FROM accounts WHERE society_id=%s AND tab_name='Loss'", (SOC,))
    loss = cur.fetchone()[0]
    book = {(a, s): m for a, s, m in legs(cur, "deposits", did) if s == "Cr" or a != INV}
    assert book[(loss, "Dr")] == 10000.0 and book[(INV, "Cr")] == 150000.0 and book[(BANK, "Dr")] == 140000.0
    assert balanced(cur, jid)


@live
def test_deposit_gain_account_must_be_a_credit_account_of_the_society(cur, admin):
    did = buy_deposit(cur, admin)[0]
    assert "not a credit-natured account" in err(
        cur, "SELECT * FROM fn_dispose_deposit(%s,160000,'bank',%s,%s::date,NULL,NULL,0,%s,%s)", (did, admin, D_SELL, SOC, BANK))


# ── GST on disposal (sec 18(6)) ─────────────────────────────────────────────────────────────────────────────
@live
def test_gst_on_disposal_is_posted_and_the_journal_balances(cur, admin):
    aid = buy_asset(cur, admin, value=100001, itc=18001, sno="HP-GST")[0]      # odd paisa to exercise the CGST/SGST split
    msg = err(cur, "SELECT * FROM fn_dispose_asset(%s,100001,'bank',%s,%s::date,NULL,NULL,0,%s)", (aid, admin, D_SELL, SOC))
    if msg and "No active GST rate" in msg:
        pytest.skip("no GST rate configured in this database")
    assert msg is None, msg
    cur.execute("SELECT id FROM accounts WHERE society_id=%s AND tab_name='GSTD'", (SOC,))
    gstd = cur.fetchone()[0]
    rows = legs(cur, "assets", aid)
    dr_gst = [m for a, s, m in rows if a == gstd and s == "Dr"]
    assert dr_gst, "the GST liability must reach the ledger"
    cur.execute("SELECT gst_disposal_liability FROM assets WHERE id=%s", (aid,))
    assert float(cur.fetchone()[0]) == dr_gst[0]
    cur.execute("SELECT DISTINCT journal_id FROM transactions WHERE source_table='assets' AND source_id=%s", (aid,))
    assert all(balanced(cur, j) for (j,) in cur.fetchall())


# ── receipt / expense guard and reversal ────────────────────────────────────────────────────────────────────
@live
def test_a_disposal_receipt_cannot_be_cancelled_edited_or_deleted_directly(cur, admin):
    did = buy_deposit(cur, admin)[0]
    rid = None
    cur.execute("SELECT * FROM fn_dispose_deposit(%s,160000,'bank',%s,%s::date,NULL,NULL,0,%s)", (did, admin, D_SELL, SOC))
    rid = cur.fetchone()[0]
    assert "reverse that with" in err(cur, "UPDATE receipts SET status='cancelled' WHERE id=%s", (rid,))
    assert "frozen" in err(cur, "UPDATE receipts SET amount=1 WHERE id=%s", (rid,))
    assert "cannot be deleted" in err(cur, "DELETE FROM receipts WHERE id=%s", (rid,))
    cur.execute("SELECT status FROM receipts WHERE id=%s", (rid,))
    assert cur.fetchone()[0] == "confirmed"
    # the purchase expense is protected the same way
    cur.execute("SELECT id FROM expenses WHERE role='deposits' AND entity_id=%s", (did,))
    assert "reverse that with" in err(cur, "UPDATE expenses SET status='cancelled' WHERE id=%s", (cur.fetchone()[0],))


@live
def test_a_deposit_disposal_can_be_reversed_and_redone(cur, admin):
    did = buy_deposit(cur, admin)[0]
    cur.execute("SELECT * FROM fn_dispose_deposit(%s,160000,'bank',%s,%s::date,NULL,NULL,0,%s)", (did, admin, D_SELL, SOC))
    rid, _t, jid = cur.fetchone()
    assert "required" in err(cur, "SELECT fn_reverse_deposit_disposal(%s,%s,%s,'')", (did, SOC, admin))
    assert "Deposit not found" in err(cur, "SELECT fn_reverse_deposit_disposal(%s,%s,%s,'x')", (did, OTHER_SOC, admin))
    cur.execute("SELECT fn_reverse_deposit_disposal(%s,%s,%s,'booked in error')", (did, SOC, admin))
    rev = cur.fetchone()[0]
    assert balanced(cur, rev)
    cur.execute("SELECT disposed, sale_value FROM deposits WHERE id=%s", (did,))
    assert cur.fetchone() == (False, None)
    cur.execute("SELECT status FROM receipts WHERE id=%s", (rid,))
    assert cur.fetchone()[0] == "cancelled"
    cur.execute("""SELECT COALESCE(SUM(CASE WHEN entry_side='Dr' THEN amount ELSE -amount END),0) FROM transactions
                    WHERE source_table='deposits' AND source_id=%s AND acc_id=%s""", (did, INV))
    assert float(cur.fetchone()[0]) == 150000.0          # back to the purchase cost
    assert "not disposed" in err(cur, "SELECT fn_reverse_deposit_disposal(%s,%s,%s,'again')", (did, SOC, admin))
    cur.execute("SELECT * FROM fn_dispose_deposit(%s,155000,'bank',%s,%s::date,NULL,NULL,0,%s)", (did, admin, D_SELL, SOC))
    assert balanced(cur, cur.fetchone()[2])


@live
def test_an_asset_disposal_can_be_reversed(cur, admin):
    aid = buy_asset(cur, admin, sno="HP-REV")[0]
    cur.execute("SELECT * FROM fn_dispose_asset(%s,9000,'bank',%s,%s::date,NULL,NULL,0,%s)", (aid, admin, D_SELL, SOC))
    rid = cur.fetchone()[0]
    cur.execute("SELECT fn_reverse_asset_disposal(%s,%s,%s,'wrong buyer')", (aid, SOC, admin))
    assert balanced(cur, cur.fetchone()[0])
    cur.execute("SELECT disposed, sale_value, gst_disposal_liability FROM assets WHERE id=%s", (aid,))
    assert cur.fetchone() == (False, None, None)
    cur.execute("SELECT status FROM receipts WHERE id=%s", (rid,))
    assert cur.fetchone()[0] == "cancelled"
