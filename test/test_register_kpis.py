"""Admin → Registers tab: each card counts only what is open, and the actions behind them work."""
import uuid
from contextlib import contextmanager

import pytest

from app.dash_apps.drilldown import curated
from app.services import up_aoa_actions as act
from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

pytestmark = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)


@pytest.fixture
def society(monkeypatch):
    """A seeded flat on one connection that is rolled back, so other suites see the seed untouched."""
    from database.db_manager import db

    with db._conn() as conn:
        @contextmanager
        def held():
            yield conn   # never committed

        monkeypatch.setattr(db, "_conn", held)
        flat = _one("SELECT a.id, a.society_id AS sid FROM apartments a WHERE a.active AND a.society_id=1 "
                    "AND NOT EXISTS (SELECT 1 FROM owner_admissions o WHERE o.apartment_id=a.id) ORDER BY a.id LIMIT 1")
        admin = _one("SELECT id FROM users WHERE society_id=1 AND role='admin' ORDER BY id LIMIT 1")["id"]
        try:
            yield {"sid": flat["sid"], "flat": flat["id"], "admin": admin}
        finally:
            conn.rollback()


def _one(sql, params=()):
    from database.db_manager import db
    return db._execute(sql, params, fetch_one=True)


def _card(plural, sid):
    return _one(curated.register_kpi_sql(plural), (sid,))["v"]


def test_an_expired_tenancy_is_not_an_active_tenant(society):
    sid, before = society["sid"], _card("tenants", society["sid"])
    name = f"kpi-{uuid.uuid4().hex[:6]}"
    ok, msg = act.record_tenant(sid, society["admin"], society["flat"], name, "2020-01-01", "2020-12-31")
    assert ok, msg
    assert _card("tenants", sid) == before
    rows, _ = curated.list_register("tenants", sid, name, 10, 0)
    assert rows[0]["is_active"] is False
    assert not act.record_tenant(sid, society["admin"], society["flat"], name, "2021-01-01", "2020-01-01")[0]


def test_admission_is_recorded_and_paying_its_fee_clears_the_card(society):
    from database.db_manager import db

    sid, before = society["sid"], _card("owner_admissions", society["sid"])
    ok, msg = act.record_admission(sid, society["admin"], society["flat"], "2026-12-01", "New Owner", False, True)
    assert ok, msg
    assert _card("owner_admissions", sid) == before + 1
    rec = _one("SELECT r.id, r.status, r.amount FROM owner_admissions o JOIN receivables r ON r.id=o.receivable_id "
               "WHERE o.society_id=%s AND o.apartment_id=%s", (sid, society["flat"]))
    assert rec["status"] == "pending" and rec["amount"] > 0
    db._execute("UPDATE receivables SET status='paid', paid_amount=amount WHERE id=%s", (rec["id"],))
    assert _card("owner_admissions", sid) == before


def test_borrowing_can_be_recorded_with_its_approval(society):
    sid, before = society["sid"], _card("borrowing_approvals", society["sid"])
    assert not act.record_borrowing(sid, society["admin"], 12345, "bank", "lift")[0]
    ok, msg = act.record_borrowing(sid, society["admin"], 12345, "bank", "lift", None, "CA/9", "2026-12-01")
    assert ok, msg
    assert _card("borrowing_approvals", sid) == before + 1


def test_open_rows_are_listed_first_and_history_is_kept(society):
    from database.db_manager import db

    sid = society["sid"]
    for status, since in (("in_progress", "2025-01-01"), ("withdrawn", "2026-01-01")):
        db._execute("INSERT INTO service_cutoff_proceedings (society_id, apartment_id, service_type, default_since, "
                    "status) VALUES (%s,%s,'kpi-water',%s,%s)", (sid, society["flat"], since, status))
    rows, total = curated.list_register("service_cutoff_proceedings", sid, "kpi-water", 10, 0)
    assert total == 2 and [r["status"] for r in rows] == ["in_progress", "withdrawn"]
    assert _card("service_cutoff_proceedings", sid) == 1


def test_a_future_audit_sign_off_is_refused(society):
    ok, _ = act.save_filing(society["sid"], society["admin"], 2025, None, None, None, "CA", False, False, "2999-01-01")
    assert not ok
