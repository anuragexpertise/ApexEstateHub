"""
App-level tests for the To Do Tasks list and the two forms behind it, against a live database:
the real loaders, entity metadata and renderers, with the signed-in user faked; the save handlers run inside a
transaction that is rolled back.

    ESTATEHUB_LIVE_TESTS=1 PGHOST=127.0.0.1 PGPORT=... PGDATABASE=... PGUSER=... PGPASSWORD=... pytest test/test_todo_tasks_app_live.py
"""
import json
import os

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

psycopg2 = pytest.importorskip("psycopg2")
pytest.importorskip("psycopg2.extras")

pytestmark = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)

SOC = 1


def _connect():
    return psycopg2.connect(
        host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
        user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"),
        cursor_factory=psycopg2.extras.RealDictCursor)


class TxDB:
    """The slice of the app's db object the save handlers use, on one rolled-back transaction."""

    def __init__(self, conn):
        self.conn = conn

    def _execute(self, sql, params=(), fetch_one=False, fetch_all=False, **_kw):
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
def conn():
    c = _connect()
    cur = c.cursor()
    cur.execute("SELECT to_regproc('fn_todo_tasks') IS NOT NULL AS ok")
    if not cur.fetchone()["ok"]:
        c.close()
        pytest.skip("To Do Tasks is not installed in this database (reset from estatehub.sql)")
    yield c
    c.rollback()
    c.close()


def one(conn, sql, params=()):
    cur = conn.cursor()
    cur.execute(sql, params)
    r = cur.fetchone()
    return r[next(iter(r))] if r else None


@pytest.fixture()
def people(conn):
    cur = conn.cursor()

    def uid(role, extra=""):
        cur.execute(f"SELECT id FROM users WHERE society_id=%s AND role=%s AND active {extra} ORDER BY id LIMIT 1", (SOC, role))
        r = cur.fetchone()
        return r["id"] if r else None

    cur.execute("SELECT o.user_id FROM committee_offices o WHERE o.society_id=%s AND o.office_code='treasurer' AND o.status='active'", (SOC,))
    treasurer = cur.fetchone()["user_id"]
    cur.execute("""SELECT u.id FROM users u WHERE u.society_id=%s AND u.role='apartment' AND u.active AND u.user_type='owner'
                      AND u.linked_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM committee_offices o WHERE o.user_id=u.id)
                      ORDER BY u.id LIMIT 1""", (SOC,))
    owner = cur.fetchone()["id"]
    return {"admin": uid("admin"), "guard": uid("security"), "treasurer": treasurer, "owner": owner}


@pytest.fixture()
def as_user(monkeypatch):
    """Fake the signed-in user for the loaders (they read the server session) and for the handlers."""
    from app.security import audit_context as ac
    from app.dash_apps.callbacks import drilldown_callbacks as dc

    def _set(user_id, role):
        for mod in (ac, dc):
            monkeypatch.setattr(mod, "get_current_user_id", lambda: user_id, raising=False)
            monkeypatch.setattr(mod, "get_current_user_role", lambda: role, raising=False)
            monkeypatch.setattr(mod, "get_current_society_id", lambda: SOC, raising=False)
        return dc
    return _set


def tree_text(component):
    return json.dumps(component, default=lambda o: o.to_plotly_json() if hasattr(o, "to_plotly_json") else str(o))


# ── wiring ────────────────────────────────────────────────────────────────────────────────────────
def test_the_entity_is_registered_and_the_kpi_leads_to_the_list():
    from app.dash_apps.drilldown import registry as reg
    from app.dash_apps.drilldown.schema_introspect import build_entity_meta
    assert reg.to_singular("todo_tasks") == "todo_task" and reg.PK_MAP["todo_tasks"] == "task_key"
    assert reg.DRILLDOWN_MAP["kpi_todo_tasks"]["target"] == "list_todo_tasks"
    assert reg.DRILLDOWN_MAP["list_todo_tasks"]["target"] == "profile_todo_task"
    assert set(reg.DRILLDOWN_MAP["profile_todo_task"]["actions"]) >= {"todo_reject", "todo_submit_handover"}
    assert "edit" not in reg.DRILLDOWN_MAP["profile_todo_task"]["actions"]      # nothing generic to edit
    meta = build_entity_meta()["todo_tasks"]
    assert meta["list_title"] == "To Do Tasks" and meta["list_columns"] and meta["profile_fields"]
    assert {a["action_id"] for a in meta["profile_actions"]} >= {"todo_verify", "todo_reject", "todo_accept_handover",
                                                                 "todo_submit_handover", "todo_pay_dues", "todo_open"}


def test_the_kpi_card_is_defined_and_placed_on_the_dashboards():
    from app.dash_apps.pages.card_catalogue import DEFAULT_LAYOUTS, KPI_CARDS
    assert KPI_CARDS["kpi_todo_tasks"]["title"] == "To Do Tasks"
    for role in ("admin", "owner", "security", "accountant", "supervisor"):
        assert DEFAULT_LAYOUTS[role]["dashboard"][0] == "kpi_todo_tasks"
    # read from source: importing the callback module drags in the whole app, which other tests in a full run stub out
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app/dash_apps/callbacks/customize_kpi_callbacks.py").read_text(encoding="utf-8")
    portals = set(re.findall(r'\("kpi_todo_tasks",\s*"([a-z]+)",\s*"dashboard"', src))
    assert portals == {"admin", "apartment", "security", "accountant", "supervisor"}


# ── the list and the task ─────────────────────────────────────────────────────────────────────────
def test_an_admin_sees_pending_payments_oldest_priority_first(conn, people, as_user):
    as_user(people["admin"], "admin")
    from app.dash_apps.drilldown import loaders
    rows, total = loaders.load_list("todo_tasks", {"society_id": SOC}, page=1, page_size=50)
    assert total == len(rows) >= 1
    assert all(r["priority_label"] in ("High", "Normal", "Low") and r["age_label"] is not None for r in rows)
    assert [r["priority"] for r in rows] == sorted(r["priority"] for r in rows)
    assert any(r["task_key"].startswith("receipt:") for r in rows)


def test_search_and_paging(conn, people, as_user):
    as_user(people["admin"], "admin")
    from app.dash_apps.drilldown import loaders
    rows, total = loaders.load_list("todo_tasks", {"society_id": SOC}, page=1, page_size=1)
    assert len(rows) == 1 and total >= 1
    none, n = loaders.load_list("todo_tasks", {"society_id": SOC}, page=1, search="zzz-no-such-task-zzz")
    assert none == [] and n == 0


def test_the_list_is_the_signed_in_users_own_not_whoever_the_browser_claims(conn, people, as_user):
    from app.dash_apps.drilldown import loaders
    as_user(people["owner"], "apartment")
    mine, _ = loaders.load_list("todo_tasks", {"society_id": SOC, "user_id": people["admin"]}, page=1, page_size=50)
    assert not any(r["task_key"].startswith("receipt:") for r in mine)      # an owner verifies nothing


def test_a_task_loads_by_key_only_for_the_user_it_belongs_to(conn, people, as_user):
    from app.dash_apps.drilldown import loaders
    as_user(people["admin"], "admin")
    rows, _ = loaders.load_list("todo_tasks", {"society_id": SOC}, page=1, page_size=50)
    key = next(r["task_key"] for r in rows if r["task_key"].startswith("receipt:"))
    got = loaders.load_profile("todo_task", key, SOC)
    assert got and got["task_key"] == key and got["can_reject"] == "yes"
    as_user(people["owner"], "apartment")
    assert loaders.load_profile("todo_task", key, SOC) is None


def _profile_buttons(meta, record, role):
    from app.dash_apps.drilldown import renderers
    card = renderers.render_profile_card("profile_todo_task", "Task", "fa-list-check", "todo_task", record,
                                         meta["profile_fields"], meta["profile_actions"], "#e59620",
                                         {"role": role, "society_id": SOC}, {"society_id": SOC})
    return tree_text(card)


def test_each_task_shows_only_the_buttons_that_fit_it_and_the_role(conn, people, as_user):
    from app.dash_apps.drilldown import loaders
    from app.dash_apps.drilldown.schema_introspect import build_entity_meta
    meta = build_entity_meta()["todo_tasks"]
    as_user(people["admin"], "admin")
    rows, _ = loaders.load_list("todo_tasks", {"society_id": SOC}, page=1, page_size=50)
    verify = next(r for r in rows if r["action_key"] == "verify")
    text = _profile_buttons(meta, verify, "admin")
    assert "todo_verify" in text and "todo_reject" in text                      # the buttons are matched by action id,
    assert "todo_submit_handover" not in text and "todo_accept_handover" not in text   # not by label (a title can say the same)
    # a hand-over task: the guard gets "Hand over cash", never Verify / Reject
    handover = {"task_key": "handover_day:2026-01-01", "action_key": "submit_handover", "title": "Hand over cash",
                "detail": "1 cash receipt(s)", "amount": None, "can_reject": "", "open_target": "",
                "priority_label": "High", "age_label": "2 days"}
    g = _profile_buttons(meta, handover, "security")
    assert "todo_submit_handover" in g and "todo_verify" not in g and "todo_reject" not in g
    assert "todo_submit_handover" not in _profile_buttons(meta, handover, "admin")      # an admin cannot hand over cash
    # an admin accepting a guard's hand-over
    accept = dict(handover, task_key="handover:7", action_key="accept_handover", title="Accept cash hand-over")
    a = _profile_buttons(meta, accept, "admin")
    assert "todo_accept_handover" in a and "todo_verify" not in a
    assert "todo_accept_handover" not in _profile_buttons(meta, accept, "security")


# ── the forms ─────────────────────────────────────────────────────────────────────────────────────
def test_the_handover_form_does_not_reveal_the_expected_total():
    from app.dash_apps.drilldown import renderers
    text = tree_text(renderers.render_cash_handover_card({"shift_date": "2026-12-01", "detail": "3 cash receipt(s) raised by you",
                                                          "amount": 12345, "expected_cash": 12345}))
    assert "12345" not in text and "cash_handover" in text and "declared_cash" in text and "2026-12-01" in text


def test_the_reject_form_offers_a_penalty_only_for_an_owners_payment():
    from app.dash_apps.drilldown import renderers
    owner = tree_text(renderers.render_todo_reject_card({"task_key": "receipt:1", "title": "Verify owner payment"}))
    other = tree_text(renderers.render_todo_reject_card({"task_key": "receipt:2", "title": "Verify receipt"}))
    assert "penalty_amount" in owner and "penalty_amount" not in other
    assert "reason" in owner and "reason" in other


# ── the handlers ──────────────────────────────────────────────────────────────────────────────────
def test_the_guard_hands_over_cash_and_a_mismatch_is_reported(conn, people, as_user):
    dc = as_user(people["guard"], "security")
    db = TxDB(conn)
    cur = conn.cursor()
    cur.execute("SELECT id FROM apartments WHERE society_id=%s ORDER BY id LIMIT 1", (SOC,))
    apt = cur.fetchone()["id"]
    cur.execute("SELECT id FROM accounts WHERE society_id=%s AND drcr_account='Cr' AND is_active ORDER BY id LIMIT 1", (SOC,))
    acc = cur.fetchone()["id"]
    cur.execute("SELECT fn_save_receipt(%s,%s,'gate fee',500,%s,'apartment','cash',CURRENT_DATE,%s)", (SOC, acc, apt, people["guard"]))
    today = one(conn, "SELECT CURRENT_DATE::text AS d")        # the database's today, not Python's
    assert one(conn, "SELECT COUNT(*) AS n FROM fn_todo_tasks(%s,%s) WHERE task_key='handover_day:'||%s", (SOC, people["guard"], today)) == 1

    ok, msg, _ = dc._save_cash_handover(db, {"shift_date": today, "declared_cash": "450", "note": "short"}, SOC)
    assert ok and "does not match" in msg and "[[back:2]]" in msg
    assert one(conn, "SELECT COUNT(*) AS n FROM fn_todo_tasks(%s,%s) WHERE task_key='handover_day:'||%s", (SOC, people["guard"], today)) == 0
    ok, msg, _ = dc._save_cash_handover(db, {"shift_date": today, "declared_cash": "450"}, SOC)
    assert not ok                                           # one hand-over per shift


def test_a_handover_needs_a_date_an_amount_and_a_guard(conn, people, as_user):
    db = TxDB(conn)
    today = one(conn, "SELECT CURRENT_DATE::text AS d")
    dc = as_user(people["guard"], "security")
    assert dc._save_cash_handover(db, {"shift_date": "", "declared_cash": "10"}, SOC)[0] is False
    ok, msg, _ = dc._save_cash_handover(db, {"shift_date": today, "declared_cash": "abc"}, SOC)
    assert not ok and "Invalid amount" in msg
    ok, msg, _ = dc._save_cash_handover(db, {"shift_date": today, "declared_cash": "-5"}, SOC)
    assert not ok and "negative" in msg
    dc = as_user(people["owner"], "apartment")
    ok, msg, _ = dc._save_cash_handover(db, {"shift_date": today, "declared_cash": "0"}, SOC)
    assert not ok and "security guard" in msg


def test_rejecting_a_task_needs_a_reason_and_a_task_that_is_really_yours(conn, people, as_user):
    from app.dash_apps.drilldown import loaders
    dc = as_user(people["admin"], "admin")
    db = TxDB(conn)
    rows, _ = loaders.load_list("todo_tasks", {"society_id": SOC}, page=1, page_size=50)
    key = next(r["task_key"] for r in rows if r["task_key"].startswith("receipt:"))
    assert dc._save_todo_reject(db, {"task_key": key, "reason": ""}, SOC)[1] == "Give a reason for rejecting this payment"
    assert "no longer waiting" in dc._save_todo_reject(db, {"task_key": "receipt:999999", "reason": "x"}, SOC)[1]
    assert "cannot be rejected" in dc._save_todo_reject(db, {"task_key": "handover:1", "reason": "x"}, SOC)[1]
    ok, msg, _ = dc._save_todo_reject(db, {"task_key": key, "reason": "wrong amount", "penalty_amount": "abc"}, SOC)
    assert not ok and msg.startswith("Penalty:")
    ok, msg, _ = dc._save_todo_reject(db, {"task_key": key, "reason": "wrong amount"}, SOC)
    assert ok and "[[back:2]]" in msg
    rid = int(key.split(":")[1])
    assert one(conn, "SELECT status FROM receipts WHERE id=%s", (rid,)) == "rejected"
    assert one(conn, "SELECT COUNT(*) AS n FROM fn_todo_tasks(%s,%s) WHERE task_key=%s", (SOC, people["admin"], key)) == 0


def test_someone_who_cannot_verify_cannot_reject_by_guessing_a_key(conn, people, as_user):
    from app.dash_apps.drilldown import loaders
    as_user(people["admin"], "admin")
    rows, _ = loaders.load_list("todo_tasks", {"society_id": SOC}, page=1, page_size=50)
    key = next(r["task_key"] for r in rows if r["task_key"].startswith("receipt:"))
    dc = as_user(people["owner"], "apartment")
    ok, msg, _ = dc._save_todo_reject(TxDB(conn), {"task_key": key, "reason": "no"}, SOC)
    assert not ok and "no longer waiting" in msg
    rid = int(key.split(":")[1])
    assert one(conn, "SELECT status FROM receipts WHERE id=%s", (rid,)) == "pending"
