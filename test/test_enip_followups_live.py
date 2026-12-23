"""ENIP follow-ups on a REAL Postgres (rolled back): P1.1 kind sum, P1.2 hold gate, P2.2 / P2.3 / P3.2 compliance job.

Opt-in like the other *_live modules (see test/live_db_gate.py): load database/estatehub.sql into a LOCAL throwaway
database, set PGHOST/PGDATABASE/PGUSER/PGPASSWORD and ESTATEHUB_LIVE_TESTS=1. Every test rolls back.

    P1.1  Salary + Bonus cards sum to kpi_security_salaries_due, and no text matching is involved
    P1.2  wages with no EPF/ESIC challan for the month are held, for security_staff and employees as well as agencies
    P2.3  seeded obligation rules fire at 30 / 7 days and when overdue in a time-travel run, once each
    P3.2  a concern past its response window raises one warning
    P2.2  a breach past 72 hours produces the Board notification task, once
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

psycopg2 = pytest.importorskip("psycopg2")
pytestmark = [pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON), pytest.mark.postgres_integration]

import psycopg2.extras  # noqa: E402,F401

MONTH = date.today().replace(day=1)


class Tx:
    """db adapter on ONE connection so everything rolls back; same shape as database.db_manager.db."""
    def __init__(self, conn):
        self.conn = conn

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as c:
            c.execute(sql, params)
            if fetch_one:
                r = c.fetchone()
                return dict(r) if r else None
            if fetch_all:
                return [dict(r) for r in c.fetchall()] if c.description else []


@pytest.fixture()
def db():
    c = psycopg2.connect(host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
                         user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"))
    d = Tx(c)
    ok = d._execute("SELECT to_regclass('society_obligations') IS NOT NULL AS ok", fetch_one=True)["ok"]
    if not ok:
        c.close()
        pytest.skip("estatehub.sql with society_obligations is not installed")
    yield d
    c.rollback()
    c.close()


@pytest.fixture()
def soc(db):
    return db._execute("INSERT INTO societies (name) VALUES (%s) RETURNING id",
                       ("ENIP Test " + os.urandom(4).hex(),), fetch_one=True)["id"]


@pytest.fixture()
def committee(db, soc):
    """One active treasurer with a login, the recipient of every compliance warning."""
    apt = db._execute("INSERT INTO apartments (society_id, flat_number) VALUES (%s,'A-101') RETURNING id", (soc,), fetch_one=True)["id"]
    uid = db._execute("INSERT INTO users (society_id, name, email, password_hash, role) VALUES (%s,'Tre',%s,'x','admin') RETURNING id",
                      (soc, f"t{os.urandom(3).hex()}@example.test"), fetch_one=True)["id"]
    db._execute("INSERT INTO committee_offices (society_id, apartment_id, office_code, holder_name, user_id, status) "
                "VALUES (%s,%s,'treasurer','Tre',%s,'active')", (soc, apt, uid))
    return uid


def _notes(db, uid, ntype):
    return db._execute("SELECT title, url FROM notifications WHERE user_id=%s AND notification_type=%s ORDER BY id",
                       (uid, ntype), fetch_all=True)


# ── P1.2 labour hold gate ────────────────────────────────────────────────────
def _hold(db, soc, name):
    return db._execute("SELECT hold, reason FROM fn_labour_invoice_hold_gate(%s,%s,%s)", (soc, name, MONTH), fetch_one=True)


def _challan(db, soc, name, entity="direct_employee"):
    db._execute("INSERT INTO labour_challans (society_id, challan_month, challan_type, entity_type, entity_name, "
                "epf_challan_no, esic_challan_no) VALUES (%s,%s,'BOTH',%s,%s,'E1','S1')", (soc, MONTH, entity, name))


def test_security_staff_wages_without_a_challan_are_held_and_released_by_one(db, soc):
    db._execute("INSERT INTO security_staff (society_id, name, active) VALUES (%s,'Guard One',TRUE)", (soc,))
    assert _hold(db, soc, "Guard One")["hold"] is True
    _challan(db, soc, "Guard One")
    assert _hold(db, soc, "Guard One")["hold"] is False


def test_employee_wages_without_a_challan_are_held_without_releasing_other_staff(db, soc):
    db._execute("INSERT INTO employees (society_id, name, date_of_joining, is_active) VALUES (%s,'Ravi Kumar',CURRENT_DATE,TRUE)", (soc,))
    db._execute("INSERT INTO security_staff (society_id, name, active) VALUES (%s,'Guard One',TRUE)", (soc,))
    _challan(db, soc, "Guard One")
    assert _hold(db, soc, "Ravi Kumar")["hold"] is True      # the guard's challan does not release the employee
    assert _hold(db, soc, "Guard One")["hold"] is False


def test_manpower_agency_without_a_challan_is_held(db, soc):
    db._execute("INSERT INTO manpower_agencies (society_id, agency_name, service_type, contract_start) "
                "VALUES (%s,'SafeGuard Ltd','security',CURRENT_DATE - 30)", (soc,))
    assert _hold(db, soc, "SafeGuard Ltd")["hold"] is True
    _challan(db, soc, "SafeGuard Ltd", "manpower_agency")
    assert _hold(db, soc, "SafeGuard Ltd")["hold"] is False


def test_an_untracked_payee_is_never_held_and_an_empty_society_has_no_phantom_row(db, soc):
    assert _hold(db, soc, "Corner Shop")["hold"] is False
    rows = db._execute("SELECT * FROM fn_labour_compliance_check(%s,%s)", (soc, MONTH), fetch_all=True)
    assert len(rows) == 1 and rows[0]["entity_name"] is None and rows[0]["compliant"] is True


def test_an_agency_alone_does_not_add_a_no_entities_row(db, soc):
    """The old FOUND test reported 'No employees or agencies' after an employee loop with no agency."""
    db._execute("INSERT INTO employees (society_id, name, date_of_joining, is_active) VALUES (%s,'Ravi Kumar',CURRENT_DATE,TRUE)", (soc,))
    rows = db._execute("SELECT entity_name FROM fn_labour_compliance_check(%s,%s)", (soc, MONTH), fetch_all=True)
    assert [r["entity_name"] for r in rows] == ["Ravi Kumar"]


# ── P1.1 payables.kind ───────────────────────────────────────────────────────
def test_salary_and_bonus_cards_sum_to_the_security_salaries_due_total(db, soc):
    from app.dash_apps.pages.card_catalogue import KPI_CARDS
    for kind, amt in (("salary", "1000.00"), ("salary", "250.50"), ("bonus", "400.00"), ("other", "77.00")):
        db._execute("INSERT INTO payables (society_id, role, kind, amount, status, description) VALUES (%s,'security',%s,%s,'pending','x')",
                    (soc, kind, amt))

    def v(key):
        return Decimal(db._execute(KPI_CARDS[key]["query"], (soc,), fetch_one=True)["v"])

    total, salary, bonus = v("kpi_security_salaries_due"), v("kpi_security_salary_due"), v("kpi_security_bonus_due")
    assert salary == Decimal("1250.50") and bonus == Decimal("400.00")
    assert salary + bonus == total


def test_the_kpi_split_does_not_match_on_description_text(db, soc):
    from app.dash_apps.pages.card_catalogue import KPI_CARDS
    for key in ("kpi_security_salaries_due", "kpi_security_salary_due", "kpi_security_bonus_due"):
        assert "ilike" not in KPI_CARDS[key]["query"].lower() and "like" not in KPI_CARDS[key]["query"].lower()
    # a salary row whose text says "bonus" stays a salary: only `kind` decides
    db._execute("INSERT INTO payables (society_id, role, kind, amount, status, description) VALUES (%s,'security','salary',100,'pending','Diwali bonus advance')", (soc,))
    assert Decimal(db._execute(KPI_CARDS["kpi_security_bonus_due"]["query"], (soc,), fetch_one=True)["v"]) == 0


# ── P2.3 obligations, time travel ────────────────────────────────────────────
def test_seeded_obligations_fire_at_30_7_and_overdue_once_each(db, soc, committee):
    from app.services import compliance_alerts as ca
    due = date(2027, 3, 31)
    db._execute("INSERT INTO society_obligations (society_id, rule_code, due_date) VALUES (%s,'society_insurance',%s)", (soc, due))

    assert ca.obligation_alerts(db, due - timedelta(days=60))["notified"] == 0          # far ahead: nothing
    assert ca.obligation_alerts(db, due - timedelta(days=30))["notified"] == 1          # 30-day warning
    assert ca.obligation_alerts(db, due - timedelta(days=30))["notified"] == 0          # same day again: no repeat
    assert ca.obligation_alerts(db, due - timedelta(days=7))["notified"] == 1           # 7-day warning
    assert ca.obligation_alerts(db, due + timedelta(days=1))["notified"] == 1           # overdue
    titles = [n["title"] for n in _notes(db, committee, "obligation")]
    assert titles == ["Obligation due within 30 days", "Obligation due within 7 days", "Obligation overdue"]


def test_a_completed_obligation_stops_warning(db, soc, committee):
    from app.services import compliance_alerts as ca
    due = date(2027, 3, 31)
    db._execute("INSERT INTO society_obligations (society_id, rule_code, due_date, completed_at) VALUES (%s,'agm',%s,NOW())", (soc, due))
    assert ca.obligation_alerts(db, due + timedelta(days=5)) == {"open": 0, "flagged": 0, "notified": 0}


# ── P3.2 complaint SLA ───────────────────────────────────────────────────────
def test_a_concern_past_its_window_raises_one_overdue_warning(db, soc, committee):
    from app.services import compliance_alerts as ca
    cid = db._execute("INSERT INTO concerns (society_id, concern_type, status, created_at) VALUES (%s,'plumbing','open',%s) RETURNING id",
                      (soc, datetime(2020, 1, 1, 8, 0)), fetch_one=True)["id"]
    # 'plumbing' is high priority: 24h window
    assert ca.concern_sla_alerts(db, datetime(2020, 1, 1, 9, 0))["notified"] == 0
    assert ca.concern_sla_alerts(db, datetime(2020, 1, 2, 3, 0))["notified"] == 1       # inside the last quarter: due soon
    assert ca.concern_sla_alerts(db, datetime(2020, 1, 2, 9, 0))["overdue"] >= 1
    assert ca.concern_sla_alerts(db, datetime(2020, 1, 2, 10, 0))["notified"] == 0      # overdue already warned
    urls = [n["url"] for n in _notes(db, committee, "concern_sla")]
    assert urls == [f"concern-sla:{cid}:due_soon", f"concern-sla:{cid}:overdue"]


def test_a_resolved_concern_is_never_warned(db, soc, committee):
    from app.services import compliance_alerts as ca
    before = ca.concern_sla_alerts(db, datetime(2020, 2, 1))["open_concerns"]     # other societies' seeded complaints
    db._execute("INSERT INTO concerns (society_id, concern_type, status, created_at) VALUES (%s,'plumbing','resolved',%s)",
                (soc, datetime(2020, 1, 1, 8, 0)))
    assert ca.concern_sla_alerts(db, datetime(2020, 2, 1))["open_concerns"] == before
    assert _notes(db, committee, "concern_sla") == []


# ── P2.2 breach → notification task ──────────────────────────────────────────
def test_a_breach_past_72_hours_generates_one_board_task(db, soc, committee):
    from app.services import compliance_alerts as ca
    db._execute("INSERT INTO breach_register (society_id, occurred_at, discovered_at, description) VALUES (%s,NOW() - INTERVAL '80 hours', NOW() - INTERVAL '75 hours','test breach')", (soc,))
    db._execute("INSERT INTO breach_register (society_id, occurred_at, discovered_at, description) VALUES (%s,NOW(), NOW() - INTERVAL '2 hours','fresh breach')", (soc,))
    out = ca.breach_intimations(db)
    assert out["breaches_due"] >= 1 and out["notified"] >= 1
    assert len(_notes(db, committee, "dpdp_breach")) == 1                      # the fresh breach is inside its window
    assert ca.breach_intimations(db)["notified"] == 0                          # already intimated: no repeat
    assert len(_notes(db, committee, "dpdp_breach")) == 1


# ── the job wires all three, and the watchdog knows it ───────────────────────
def test_the_compliance_job_runs_all_three_sweeps_and_is_logged(db, soc, committee):
    from app.services import job_runner as jr
    out = jr.run_job("compliance", db, alert=lambda *a: None)
    assert out["status"] == "ok", out
    assert set(out["detail"]) == {"obligations", "concern_sla", "breach"}
    assert "compliance" in jr.MAX_AGE_HOURS
