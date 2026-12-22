"""Correcting journals: the Treasurer prepares, another Core member approves (database/estatehub.sql, fn_cj_*).
Real Postgres only; everything runs in one rolled-back transaction."""
import os
from decimal import Decimal as D

import psycopg2
import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

pytestmark = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
SOC = 1
REASON = "Maintenance for Dec was booked to the wrong income head; moving it to the right one."


@pytest.fixture()
def cur():
    from psycopg2.extras import RealDictCursor
    conn = psycopg2.connect(host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
                            user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"))
    c = conn.cursor(cursor_factory=RealDictCursor)
    c.execute("SELECT to_regclass('correcting_journals') IS NOT NULL AS ok")
    if not c.fetchone()["ok"]:
        conn.close()
        pytest.skip("estatehub.sql with correcting_journals is not installed in this database")
    yield c
    conn.rollback()
    conn.close()


def one(cur, sql, a=()):
    cur.execute(sql, a)
    return list(cur.fetchone().values())[0]


def office_user(cur, code):
    return one(cur, "SELECT user_id FROM committee_offices WHERE society_id=%s AND office_code=%s AND status='active' LIMIT 1", (SOC, code))


def acc(cur, name):
    return one(cur, "SELECT id FROM accounts WHERE society_id=%s AND name ILIKE %s ORDER BY id LIMIT 1", (SOC, name))


def two_incomes(cur):
    cur.execute("SELECT id FROM accounts WHERE society_id=%s AND is_active AND drcr_account='Cr' AND id BETWEEN 4000 AND 4999 "
                "AND NOT EXISTS (SELECT 1 FROM accounts c WHERE c.parent_account_id=accounts.id) ORDER BY id LIMIT 2", (SOC,))
    return [r["id"] for r in cur.fetchall()]


def lines(a, b, amt=500, ent=None):
    return psycopg2.extras.Json([{"acc_id": a, "side": "Dr", "amount": amt}, {"acc_id": b, "side": "Cr", "amount": amt}])


def prepare(cur, maker, ls, reason=REASON, date=None):
    cur.execute("SELECT fn_cj_prepare(%s,%s,COALESCE(%s, fn_today_ist()),%s,'ref',%s) AS id", (SOC, maker, date, reason, ls))
    return cur.fetchone()["id"]


def refused(cur, sql, args, fragment):
    cur.execute("SAVEPOINT s")
    with pytest.raises(psycopg2.Error) as e:
        cur.execute(sql, args)
    cur.execute("ROLLBACK TO s")
    assert fragment in str(e.value)


def test_treasurer_prepares_core_member_approves_and_ledger_gets_one_balanced_journal(cur):
    a, b = two_incomes(cur)
    tre, pres = office_user(cur, "treasurer"), office_user(cur, "president")
    cid = prepare(cur, tre, lines(a, b))
    assert one(cur, "SELECT status FROM correcting_journals WHERE id=%s", (cid,)) == "pending"
    assert one(cur, "SELECT count(*) FROM transactions WHERE source_table='correcting_journals' AND source_id=%s", (cid,)) == 0
    cur.execute("SELECT fn_cj_decide(%s,%s,%s,true,'checked against the voucher') AS j", (SOC, cid, pres))
    j = cur.fetchone()["j"]
    cur.execute("SELECT entry_side, amount, mode, acc_particulars FROM transactions WHERE journal_id=%s AND society_id=%s", (j, SOC))
    rows = cur.fetchall()
    assert sorted(r["entry_side"] for r in rows) == ["Cr", "Dr"] and all(r["mode"] == "journal" for r in rows)
    assert all(r["acc_particulars"].startswith(f"Correction #{cid}: Maintenance for Dec") for r in rows)
    assert one(cur, "SELECT status FROM correcting_journals WHERE id=%s", (cid,)) == "posted"
    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")                    # the deferred balance trigger passes


def test_only_the_treasurer_prepares_and_the_maker_cannot_approve(cur):
    a, b = two_incomes(cur)
    sec, tre = office_user(cur, "secretary"), office_user(cur, "treasurer")
    refused(cur, "SELECT fn_cj_prepare(%s,%s,fn_today_ist(),%s,'r',%s)", (SOC, sec, REASON, lines(a, b)), "Only the serving Treasurer")
    cid = prepare(cur, tre, lines(a, b))
    refused(cur, "SELECT fn_cj_decide(%s,%s,%s,true,NULL)", (SOC, cid, tre), "someone else must decide")
    outsider = one(cur, "SELECT id FROM users WHERE society_id=%s AND role='apartment' LIMIT 1", (SOC,))
    refused(cur, "SELECT fn_cj_decide(%s,%s,%s,true,NULL)", (SOC, cid, outsider), "Only a serving President")


def test_bad_journals_are_refused(cur):
    a, b = two_incomes(cur)
    tre = office_user(cur, "treasurer")
    bank, sdr = acc(cur, "SBI A/c - Society"), acc(cur, "Sundry Debtors (Digital)")
    refused(cur, "SELECT fn_cj_prepare(%s,%s,fn_today_ist(),%s,'r',%s)", (SOC, tre, "too short", lines(a, b)), "at least 20 characters")
    refused(cur, "SELECT fn_cj_prepare(%s,%s,fn_today_ist()+1,%s,'r',%s)", (SOC, tre, REASON, lines(a, b)), "future")
    refused(cur, "SELECT fn_cj_prepare(%s,%s,fn_today_ist(),%s,'r',%s)", (SOC, tre, REASON, lines(a, bank)), "Bank or Cash")
    refused(cur, "SELECT fn_cj_prepare(%s,%s,fn_today_ist(),%s,'r',%s)", (SOC, tre, REASON, lines(a, sdr)), "name the flat")
    unbalanced = psycopg2.extras.Json([{"acc_id": a, "side": "Dr", "amount": 5}, {"acc_id": b, "side": "Cr", "amount": 4}])
    refused(cur, "SELECT fn_cj_prepare(%s,%s,fn_today_ist(),%s,'r',%s)", (SOC, tre, REASON, unbalanced), "does not balance")
    refused(cur, "SELECT fn_cj_prepare(%s,%s,fn_today_ist(),%s,'r',%s)", (SOC, tre, REASON, psycopg2.extras.Json([{"acc_id": a, "side": "Dr", "amount": 5}])), "at least two lines")


def test_reject_needs_a_note_and_a_decided_journal_is_final(cur):
    a, b = two_incomes(cur)
    tre, sec = office_user(cur, "treasurer"), office_user(cur, "secretary")
    cid = prepare(cur, tre, lines(a, b))
    refused(cur, "SELECT fn_cj_decide(%s,%s,%s,false,'')", (SOC, cid, sec), "Say why")
    cur.execute("SELECT fn_cj_decide(%s,%s,%s,false,'wrong head again')", (SOC, cid, sec))
    assert one(cur, "SELECT status FROM correcting_journals WHERE id=%s", (cid,)) == "rejected"
    refused(cur, "SELECT fn_cj_decide(%s,%s,%s,true,NULL)", (SOC, cid, sec), "already been rejected")
    refused(cur, "UPDATE correcting_journals SET reason='x' WHERE id=%s", (cid,), "can no longer be changed")


def test_nobody_decides_a_journal_that_touches_their_own_flat(cur):
    a, b = two_incomes(cur)
    tre, sec = office_user(cur, "treasurer"), office_user(cur, "secretary")
    flat = one(cur, "SELECT fn_mc_user_apartment(%s,%s)", (SOC, sec))
    if not flat:
        pytest.skip("the demo secretary has no flat")
    sdr = acc(cur, "Sundry Debtors (Digital)")
    ls = psycopg2.extras.Json([{"acc_id": a, "side": "Dr", "amount": 10}, {"acc_id": sdr, "side": "Cr", "amount": 10, "entity_id": flat}])
    cid = prepare(cur, tre, ls)
    refused(cur, "SELECT fn_cj_decide(%s,%s,%s,true,NULL)", (SOC, cid, sec), "your own flat")


def test_one_off_advance_credit_correction_clears_the_ledger_gap(cur):
    """A flat whose advance credit was used under the OLD function: the bill is paid but Sundry Debtors was never relieved."""
    tre, pres = office_user(cur, "treasurer"), office_user(cur, "president")
    apt = one(cur, "SELECT id FROM apartments WHERE society_id=%s AND id NOT IN (SELECT COALESCE(fn_mc_user_apartment(%s,%s),0)) "
                   "AND id NOT IN (SELECT COALESCE(fn_mc_user_apartment(%s,%s),0)) ORDER BY id DESC LIMIT 1", (SOC, SOC, pres, SOC, tre))
    inc = two_incomes(cur)[0]
    sdr = acc(cur, "Sundry Debtors")
    cur.execute("UPDATE receivables SET status='cancelled' WHERE society_id=%s AND entity_id=%s AND role='apartment' "
                "AND status IN ('pending','partial','unverified','credit')", (SOC, apt))
    jid = one(cur, "SELECT NEXTVAL('seq_transaction_number')")
    for side, a in (("Dr", sdr), ("Cr", inc)):                      # a bill of 1000 accrued, then settled by an advance
        cur.execute("INSERT INTO transactions (society_id,entry_side,trx_date,acc_id,entity_id,role,acc_particulars,amount,mode,status,"
                    "source_table,source_id,journal_id) VALUES (%s,%s,CURRENT_DATE,%s,%s,'apartment','bill',1000,'journal','paid','receivables',0,%s)",
                    (SOC, side, a, apt, jid))
    cur.execute("INSERT INTO receivables (society_id,entity_id,role,acc_id,description,base_amount,amount,paid_amount,status) "
                "VALUES (%s,%s,'apartment',%s,'Advance Credit',700,700,700,'paid')", (SOC, apt, inc))

    def owed_in_ledger():
        return D(str(one(cur, "SELECT COALESCE(SUM(CASE WHEN entry_side='Dr' THEN amount ELSE -amount END),0) FROM transactions "
                              "WHERE society_id=%s AND entity_id=%s AND role='apartment' AND status='paid' AND acc_id IN (1500,1510,1520)", (SOC, apt))))
    assert owed_in_ledger() == D("1000")                            # the bill list says 300 (1000 - 700 advance)
    cur.execute("SELECT * FROM fn_cj_advance_credit_gap(%s) WHERE entity_id=%s", (SOC, apt))
    g = cur.fetchone()
    assert g["amount"] == D("700") and g["acc_id"] == inc
    cid = one(cur, "SELECT fn_cj_prepare_advance_credit_fix(%s,%s)", (SOC, tre))
    refused(cur, "SELECT fn_cj_prepare_advance_credit_fix(%s,%s)", (SOC, tre), "already waiting")
    assert owed_in_ledger() == D("1000")                            # nothing posts until a Core member approves
    cur.execute("SELECT fn_cj_decide(%s,%s,%s,true,'gap list checked')", (SOC, cid, pres))
    assert owed_in_ledger() == D("300")
    cur.execute("SELECT count(*) AS n FROM fn_cj_advance_credit_gap(%s) WHERE entity_id=%s", (SOC, apt))
    assert cur.fetchone()["n"] == 0                                  # idempotent: a second run finds nothing for this flat
