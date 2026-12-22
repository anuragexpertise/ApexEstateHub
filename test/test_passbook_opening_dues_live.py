"""
Owner passbook ("My Transactions", loaders.get_member_ledger) must end at the Pending Dues figure.

A bill brought in from before EstateHub (Annex C arrears: onboarding_service.link_opening_receivable) has no
accrual journal, so the passbook used to leave it out and show the owner a balance lower than what they owe.
get_member_ledger now adds one synthetic "Opening dues brought forward" line for any bill whose posted Dr is
short of its amount.

Real Postgres only (same convention as test_owner_loan_dues_live.py): load estatehub.sql, run seed.py, set
PGHOST/PGDATABASE/PGUSER/PGPASSWORD (PGSSLMODE for non-TLS). Every test runs in one connection that is rolled back.
"""
import os
from decimal import Decimal as D

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

psycopg2 = pytest.importorskip("psycopg2")
pytestmark = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)

SOC = 1
OPEN_STATUSES = ("pending", "partial", "unverified")


@pytest.fixture()
def cur():
    from psycopg2.extras import RealDictCursor
    conn = psycopg2.connect(host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
                            user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"))
    c = conn.cursor(cursor_factory=RealDictCursor)
    yield c
    conn.rollback()
    conn.close()


@pytest.fixture()
def loaders(cur, monkeypatch):
    """drilldown loaders pointed at the test transaction."""
    from app.dash_apps.drilldown import loaders as L

    class _Shim:
        def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
            cur.execute(sql, params)
            if fetch_one:
                r = cur.fetchone()
                return dict(r) if r else None
            if fetch_all:
                return [dict(r) for r in cur.fetchall()]
            return None
    monkeypatch.setattr(L, "db", _Shim())
    return L


def q1(cur, sql, args=None):
    cur.execute(sql, args)
    return cur.fetchone()


def pending_dues(cur, apt):
    return D(str(q1(cur, "SELECT COALESCE(SUM(amount - paid_amount), 0) AS v FROM receivables "
                         "WHERE society_id=%s AND entity_id=%s AND role='apartment' AND status IN %s",
                    (SOC, apt, OPEN_STATUSES))["v"]))


def passbook(loaders, apt):
    rows, total, err = loaders.get_member_ledger(SOC, apt, "apartment", page=1, page_size=100000)
    assert err is None, err
    return rows


def closing(rows):
    return D(str(rows[0]["running_balance"])) if rows else D(0)      # newest first


def bare_apartment(cur):
    """An active flat with no bills at all, so the only dues are the ones the test creates."""
    row = q1(cur, "SELECT a.id FROM apartments a WHERE a.society_id=%s AND a.active AND NOT EXISTS "
                  "(SELECT 1 FROM receivables r WHERE r.entity_id=a.id AND r.role='apartment') ORDER BY a.id LIMIT 1", (SOC,))
    if not row:
        pytest.skip("no bill-free apartment in the seeded data")
    return row["id"]


def add_opening_bill(cur, apt, amount):
    """Column for column what onboarding_service.link_opening_receivable inserts: a bill and NO ledger entry."""
    acc = q1(cur, "SELECT id FROM accounts WHERE society_id=%s AND tab_name='SDr' ORDER BY id LIMIT 1", (SOC,))["id"]
    return q1(cur, """INSERT INTO receivables (society_id, entity_id, role, acc_id, description, period_month,
                                                base_amount, interest_amount, interest_months_applied, amount,
                                                paid_amount, paid_principal, due_date, status)
                      VALUES (%s,%s,'apartment',%s,'Opening dues - Annex C arrears','2026-03-31',%s,0,0,%s,0,0,'2026-03-31','pending')
                      RETURNING id""", (SOC, apt, acc, amount, amount))["id"]


def test_opening_arrears_appear_as_one_line_and_balance_matches(cur, loaders):
    apt = bare_apartment(cur)
    assert passbook(loaders, apt) == []
    add_opening_bill(cur, apt, 40000)

    rows = passbook(loaders, apt)
    opening = [r for r in rows if r["id"] == 0]
    assert len(opening) == 1
    assert opening[0]["acc_particulars"] == "Opening dues brought forward"
    assert opening[0]["entry_side"] == "Dr" and D(str(opening[0]["amount"])) == D(40000)
    assert closing(rows) == pending_dues(cur, apt) == D(40000)


def test_part_payment_against_opening_dues_keeps_passbook_and_card_equal(cur, loaders):
    apt = bare_apartment(cur)
    add_opening_bill(cur, apt, 40000)
    cur.execute("SELECT * FROM fn_pay_apartment_dues_fifo(%s, %s, 'cash', %s)",
                (apt, 15000, q1(cur, "SELECT id FROM users WHERE role='admin' AND society_id=%s LIMIT 1", (SOC,))["id"]))

    rows = passbook(loaders, apt)
    assert pending_dues(cur, apt) == D(25000)
    assert closing(rows) == D(25000)
    assert any(r["entry_side"] == "Cr" for r in rows)              # the payment is there too
    assert sum(1 for r in rows if r["id"] == 0) == 1               # and the opening line is not repeated


def test_overpayment_advance_credit_is_not_turned_into_opening_dues(cur, loaders):
    apt = bare_apartment(cur)
    add_opening_bill(cur, apt, 10000)
    cur.execute("SELECT * FROM fn_pay_apartment_dues_fifo(%s, %s, 'cash', %s)",
                (apt, 12000, q1(cur, "SELECT id FROM users WHERE role='admin' AND society_id=%s LIMIT 1", (SOC,))["id"]))

    rows = passbook(loaders, apt)
    assert [r for r in rows if r["id"] == 0 and D(str(r["amount"])) != D(10000)] == []   # only the 10,000 bill, never the 'credit' marker
    assert closing(rows) == pending_dues(cur, apt) == D(0)          # settled; the ₹2,000 excess is an advance credit, not a debit or a balance here


def test_bills_that_were_accrued_are_not_counted_twice(cur, loaders):
    """Every flat whose bills all carry a posted Dr must show no opening line and end at its Pending Dues."""
    cur.execute("SELECT a.id FROM apartments a WHERE a.society_id=%s AND a.active AND EXISTS "
                "(SELECT 1 FROM receivables r WHERE r.entity_id=a.id AND r.role='apartment' AND r.status IN %s "
                " AND r.description LIKE 'Maintenance%%') AND NOT EXISTS "
                "(SELECT 1 FROM receivables r WHERE r.entity_id=a.id AND r.role='apartment' AND r.status <> 'cancelled' "
                " AND r.amount > COALESCE((SELECT SUM(t.amount) FROM transactions t WHERE t.source_table='receivables' "
                "     AND t.source_id=r.id AND t.entry_side='Dr'), 0)) ORDER BY a.id LIMIT 5", (SOC, OPEN_STATUSES))
    flats = [r["id"] for r in cur.fetchall()]
    if not flats:
        pytest.skip("no fully accrued flat in the seeded data")
    for apt in flats:
        rows = passbook(loaders, apt)
        assert not [r for r in rows if r["id"] == 0], apt
        assert closing(rows) == pending_dues(cur, apt), apt
