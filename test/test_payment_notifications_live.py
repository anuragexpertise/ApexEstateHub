"""
Who is told when a payment is waiting to be verified: the verifiers (admins; for an office-bearer's own flat, the officers),
never the person who raised it, and never "payment received" before anything has been received.
"""
import os

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

psycopg2 = pytest.importorskip("psycopg2")
pytest.importorskip("psycopg2.extras")
pytestmark = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)

SOC = 1


def _real_app():
    import sys
    app = sys.modules.get("app")
    return app is None or hasattr(app, "__path__")     # not imported yet is fine; a stub without __path__ is not


@pytest.fixture()
def conn():
    if not _real_app():
        pytest.skip("another test module replaced the `app` package with a stub in this session; run this file on its own")
    c = psycopg2.connect(host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
                         user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"),
                         cursor_factory=psycopg2.extras.RealDictCursor)
    k = c.cursor()
    k.execute("SELECT to_regproc('fn_todo_tasks') IS NOT NULL AS ok")
    if not k.fetchone()["ok"]:
        c.close()
        pytest.skip("To Do Tasks is not installed in this database")
    yield c
    c.rollback()
    c.close()


class TxDB:
    def __init__(self, conn):
        self.conn = conn

    def _execute(self, sql, params=(), fetch_one=False, fetch_all=False, **_kw):
        if isinstance(params, dict):          # the app's db layer accepts :name placeholders; so does this stand-in
            import re
            sql = re.sub(r"(?<!:):([A-Za-z_]\w*)", r"%(\1)s", sql)
        with self.conn.cursor() as cur:
            cur.execute("SAVEPOINT h")
            try:
                cur.execute(sql, params)
                result = cur.fetchone() if fetch_one else cur.fetchall() if fetch_all else None
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT h")
                raise
            cur.execute("RELEASE SAVEPOINT h")
            return result


@pytest.fixture()
def w(conn):
    cur = conn.cursor()
    g = {}
    cur.execute("SELECT id FROM users WHERE society_id=%s AND role='admin' AND active ORDER BY id LIMIT 1", (SOC,)); g["admin"] = cur.fetchone()["id"]
    cur.execute("SELECT id FROM users WHERE society_id=%s AND role='accountant' AND active LIMIT 1", (SOC,)); g["acct"] = cur.fetchone()["id"]
    cur.execute("""SELECT u.id, u.linked_id FROM users u WHERE u.society_id=%s AND u.role='apartment' AND u.active AND u.user_type='owner'
                      AND u.linked_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM committee_offices o WHERE o.user_id=u.id)
                    ORDER BY u.id LIMIT 1""", (SOC,))
    r = cur.fetchone(); g["owner"], g["apt"] = r["id"], r["linked_id"]
    for off in ("treasurer", "secretary", "joint_secretary"):
        cur.execute("SELECT o.user_id FROM committee_offices o WHERE o.society_id=%s AND o.office_code=%s AND o.status='active' LIMIT 1", (SOC, off))
        g[off] = cur.fetchone()["user_id"]
    cur.execute("SELECT flat_number FROM apartments WHERE id=%s", (g["apt"],)); g["flat"] = cur.fetchone()["flat_number"]
    return g


@pytest.fixture()
def push(monkeypatch, conn):
    """push_service with the database on the test transaction and the delivery captured."""
    from app.services import push_service as ps
    import database.db_manager as dbm
    sent, kpis = [], []
    monkeypatch.setattr(ps, "send_bulk_push", lambda targets, title, body, url=None, society_id=None, **kw: sent.append((sorted(targets), title, body)) or (len(targets), 0))
    monkeypatch.setattr(ps, "notify_kpi_update", lambda sid, group, *a, **k: kpis.append((sid, group)))
    monkeypatch.setattr(dbm.db, "_execute", TxDB(conn)._execute)
    ps.sent, ps.kpis = sent, kpis
    return ps


def test_the_verifiers_are_the_admins_or_for_an_office_bearers_flat_the_officers(push, w):
    assert set(push.get_verifier_targets(SOC)) >= {w["admin"]}
    assert set(push.get_verifier_targets(SOC, officer_only=True)) == {w["treasurer"], w["secretary"], w["joint_secretary"]}
    assert w["treasurer"] not in push.get_verifier_targets(SOC, officer_only=True, exclude_user_id=w["treasurer"])


def test_an_owners_report_tells_the_admins_what_to_verify_and_refreshes_the_dashboards(push, w):
    push.notify_owner_payment_reported(SOC, f"Flat {w['flat']}", 3900, "upi", "UTR123", exclude_user_id=w["owner"])
    targets, title, body = push.sent[0]
    assert w["admin"] in targets and w["owner"] not in targets
    assert title == "💰 Payment to verify" and f"Flat {w['flat']}" in body and "3,900.00" in body and "UPI" in body and "UTR123" in body
    assert push.kpis == [(SOC, "dashboard")]


def test_a_receipt_for_an_office_bearers_flat_tells_only_the_officers(push, w):
    push.notify_owner_payment_reported(SOC, "Flat X", 500, "cash", officer_only=True, exclude_user_id=w["treasurer"])
    targets, _t, _b = push.sent[0]
    assert set(targets) == {w["secretary"], w["joint_secretary"]}      # not the admin, not the treasurer who raised it


def test_a_cash_handover_tells_the_admins_and_flags_a_difference(push, w):
    push.notify_cash_handover(SOC, "Ramesh", "09 Dec", 450, 500)
    assert push.sent[-1][1] == "⚠️ Cash hand-over differs" and "expected ₹500.00" in push.sent[-1][2]
    push.notify_cash_handover(SOC, "Ramesh", "09 Dec", 500, 500)
    assert push.sent[-1][1] == "💵 Cash hand-over" and "expected" not in push.sent[-1][2]


def test_an_accountant_is_told_when_a_guard_records_a_payment(push, w):
    push.notify_admin_payment_recorded(SOC, 250, "gate fee")
    assert {w["admin"], w["acct"]} <= set(push.sent[-1][0])


# ── the handlers send them ───────────────────────────────────────────────────────────────────────
@pytest.fixture()
def handlers(monkeypatch, conn, w):
    from app.security import audit_context as ac
    from app.dash_apps.callbacks import drilldown_callbacks as dc
    from app.dash_apps.drilldown import loaders
    tx = TxDB(conn)
    monkeypatch.setattr(dc, "db", tx)
    monkeypatch.setattr(loaders, "db", tx)
    calls = []
    monkeypatch.setattr(dc, "_notify_payment_awaiting", lambda *a, **k: calls.append((a, k)))
    monkeypatch.setattr(dc.PushService, "notify_payment_received", lambda *a, **k: calls.append(("RECEIVED", a)))

    def as_user(uid, role):
        for mod in (ac, dc):
            monkeypatch.setattr(mod, "get_current_user_id", lambda: uid, raising=False)
            monkeypatch.setattr(mod, "get_current_user_role", lambda: role, raising=False)
            monkeypatch.setattr(mod, "get_current_society_id", lambda: SOC, raising=False)
            monkeypatch.setattr(mod, "get_current_linked_id", lambda: w["apt"], raising=False)
    return dc, tx, calls, as_user


def test_an_owners_fifo_report_notifies_the_verifiers_once(handlers, w):
    dc, tx, calls, as_user = handlers
    as_user(w["owner"], "apartment")
    ok, msg, _ = dc._save_pay_dues(tx, {"entity_id": w["apt"], "amount": "100", "mode": "upi", "transaction_id": "UTR-NOTIF-1"}, SOC)
    assert ok, msg
    assert len(calls) == 1 and calls[0][0][:5] == (SOC, w["apt"], __import__("decimal").Decimal("100"), "upi", "UTR-NOTIF-1")


def test_a_refused_report_notifies_nobody(handlers, w):
    dc, tx, calls, as_user = handlers
    as_user(w["owner"], "apartment")
    ok, msg, _ = dc._save_pay_dues(tx, {"entity_id": w["apt"], "amount": "100", "mode": "upi"}, SOC)      # no UTR
    assert not ok and calls == []


def test_an_admin_paying_their_own_flat_tells_the_officers_and_does_not_say_received(handlers, conn, w):
    dc, tx, calls, as_user = handlers
    conn.cursor().execute("UPDATE users SET linked_id=%s WHERE id=%s", (w["apt"], w["admin"]))
    as_user(w["admin"], "admin")
    ok, msg, _ = dc._save_pay_dues(tx, {"entity_id": w["apt"], "amount": "100", "mode": "cash", "particulars": "own flat"}, SOC)
    assert ok and "verification" in msg
    assert len(calls) == 1 and calls[0][1] == {"officer": True} and calls[0][0][0] == SOC
    assert not any(c[0] == "RECEIVED" for c in calls)


def test_an_admin_paying_another_flat_tells_the_payer_it_was_received(handlers, conn, w):
    dc, tx, calls, as_user = handlers
    as_user(w["admin"], "admin")
    ok, msg, _ = dc._save_pay_dues(tx, {"entity_id": w["apt"], "amount": "100", "mode": "cash", "particulars": "paid"}, SOC)
    assert ok, msg
    assert any(c[0] == "RECEIVED" for c in calls) and not any(isinstance(c[0], tuple) for c in calls)


def test_the_helper_names_the_flat_and_looks_a_bill_group_up(monkeypatch, conn, w):
    from app.dash_apps.callbacks import drilldown_callbacks as dc
    monkeypatch.setattr(dc, "db", TxDB(conn))
    got = []
    monkeypatch.setattr(dc.PushService, "notify_owner_payment_reported", lambda *a, **k: got.append((a, k)))
    dc._notify_payment_awaiting(SOC, w["apt"], 500, "upi", "R1", w["owner"])
    assert got[-1][0][1] == f"Flat {w['flat']}" and got[-1][1] == {"officer_only": False, "exclude_user_id": w["owner"]}
    cur = conn.cursor()
    cur.execute("SELECT id FROM receivables WHERE society_id=%s AND entity_id=%s AND role='apartment' LIMIT 1", (SOC, w["apt"]))
    rid = cur.fetchone()["id"]
    cur.execute("UPDATE receivables SET bill_group_id=gen_random_uuid() WHERE id=%s RETURNING bill_group_id", (rid,)) if False else None
    cur.execute("UPDATE receivables SET bill_group_id = md5(random()::text)::uuid WHERE id=%s RETURNING bill_group_id", (rid,))
    bg = cur.fetchone()["bill_group_id"]
    dc._notify_payment_awaiting(SOC, None, 500, "upi", None, w["owner"], bill_group_id=str(bg))
    assert got[-1][0][1] == f"Flat {w['flat']}"


def test_a_failing_notification_never_fails_the_payment(monkeypatch, conn, w):
    from app.dash_apps.callbacks import drilldown_callbacks as dc
    monkeypatch.setattr(dc, "db", TxDB(conn))
    monkeypatch.setattr(dc.PushService, "notify_owner_payment_reported", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("push down")))
    monkeypatch.setattr(dc, "_report_push_problem", lambda *a, **k: None)
    dc._notify_payment_awaiting(SOC, w["apt"], 500, "upi", "R1", w["owner"])        # must not raise
