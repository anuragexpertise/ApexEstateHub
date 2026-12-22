"""Maintenance invoice / demand letter data (app.services.bill_documents) against real Postgres. Rolled back."""
import os
from datetime import date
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


@pytest.fixture()
def db(cur):
    class _Shim:
        def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
            cur.execute(sql, params)
            if fetch_one:
                r = cur.fetchone()
                return dict(r) if r else None
            if fetch_all:
                return [dict(r) for r in cur.fetchall()]
    return _Shim()


def _flat(cur):
    cur.execute("SELECT id, flat_number FROM apartments WHERE society_id=%s ORDER BY id LIMIT 1", (SOC,))
    return cur.fetchone()


def _bill(cur, apt, desc, period, base, interest=0, paid=0, group=None, status="pending", acc=None):
    cur.execute("""INSERT INTO receivables (society_id, entity_id, role, description, period_month, due_date,
                   base_amount, interest_amount, amount, paid_amount, status, bill_group_id, acc_id)
                   VALUES (%s,%s,'apartment',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (SOC, apt, desc, period, period.replace(day=5), base, interest, D(base) + D(interest), paid, status, group, acc))
    return cur.fetchone()["id"]


def _accs(cur):
    cur.execute("SELECT id FROM accounts WHERE society_id=%s ORDER BY id LIMIT 2", (SOC,))
    return [r["id"] for r in cur.fetchall()]


@pytest.fixture()
def flat(cur):
    a = _flat(cur)
    cur.execute("UPDATE receivables SET status='cancelled' WHERE society_id=%s AND entity_id=%s AND role='apartment' "
                "AND status NOT IN ('paid','cancelled')", (SOC, a["id"]))
    return a


def test_invoice_adds_previous_arrears_interest_and_gst(cur, db, flat):
    from app.services import bill_documents as bd
    old = _bill(cur, flat["id"], "Maintenance Oct 2026", date(2026, 10, 1), 1000, interest=50, paid=200)
    g = "11111111-1111-1111-1111-111111111111"
    m = _bill(cur, flat["id"], "Maintenance Dec 2026", date(2026, 12, 1), 3000, group=g)
    _bill(cur, flat["id"], "CGST on Maintenance Dec 2026", date(2026, 12, 1), 270, group=g, acc=_accs(cur)[0])
    _bill(cur, flat["id"], "SGST on Maintenance Dec 2026", date(2026, 12, 1), 270, group=g, acc=_accs(cur)[1])
    inv = bd.load_invoice(db, SOC, m)
    assert inv["bill_no"] == f"#{m}-202612-{flat['flat_number']}"
    assert inv["gst"] == D("540") and inv["bill_total"] == D("3540")
    assert inv["prev_arrears"] == D("850")            # 1050 - 200 paid, interest included
    assert inv["total_payable"] == D("4390")
    assert len(inv["lines"]) == 3


def test_invoice_spec_and_demand_spec_build_and_sign(cur, db, flat):
    from app.services import bill_documents as bd
    _bill(cur, flat["id"], "Maintenance Oct 2026", date(2026, 10, 1), 1000, interest=50)
    g = "22222222-2222-2222-2222-222222222222"
    m = _bill(cur, flat["id"], "Maintenance Dec 2026", date(2026, 12, 1), 3000, group=g)
    spec = bd.invoice_spec(bd.load_invoice(db, SOC, m), {})
    assert spec["kind"] == "invoice" and "TOTAL PAYABLE" in str(spec["blocks"])
    dem = bd.load_demand(db, SOC, flat["id"])
    assert len(dem["items"]) == 2 and dem["total_outstanding"] == D("4050") and dem["total_interest"] == D("50")
    dspec = bd.demand_spec(dem, {}, date(2026, 12, 22))
    txt = str(dspec["blocks"])
    assert "not be liable" in txt and "responsibility" in txt and "₹4,050.00" in txt


def test_paid_and_cancelled_bills_are_left_out(cur, db, flat):
    from app.services import bill_documents as bd
    _bill(cur, flat["id"], "Maintenance Sep 2026", date(2026, 9, 1), 1000, paid=1000, status="paid")
    _bill(cur, flat["id"], "Maintenance Nov 2026", date(2026, 11, 1), 1000, status="cancelled")
    assert bd.load_demand(db, SOC, flat["id"])["items"] == []


def test_bill_apartment_id_only_for_apartment_bills(cur, db, flat):
    from app.services import bill_documents as bd
    r = _bill(cur, flat["id"], "x", date(2026, 12, 1), 10)
    assert bd.bill_apartment_id(db, SOC, r) == flat["id"]
    assert bd.bill_apartment_id(db, SOC + 999, r) is None
