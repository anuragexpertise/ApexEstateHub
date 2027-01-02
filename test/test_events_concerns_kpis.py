"""Events / Concerns KPI cards against the lists they open, and the event-ticket gate scan. No database."""
import pytest

from app.dash_apps.drilldown import loaders
from app.dash_apps.drilldown.registry import DRILLDOWN_MAP
from app.dash_apps.pages.card_catalogue import KPI_CARDS
from test.live_db_gate import LIVE_DB_REASON, live_db_enabled


def _capture(monkeypatch, entity, filters):
    seen = []

    def execute(sql, params=None, **kw):
        seen.append((sql, list(params or [])))
        return [] if kw.get("fetch_all") else {"n": 0}

    monkeypatch.setattr(loaders.db, "_execute", execute)
    loaders.load_list(entity, filters)
    assert seen
    return seen


@pytest.mark.parametrize("scope", [{}, {"concern_creator_id": 7, "apartment_id": 3}])
def test_total_concerns_list_is_unfiltered(monkeypatch, scope):
    filters = {"society_id": 1, **DRILLDOWN_MAP["kpi_concerns_total"]["filter"], **scope}
    for sql, params in _capture(monkeypatch, "concerns", filters):
        assert "c.status" not in sql
        assert "c.created_by=" not in sql and "c.apartment_id=%s" not in sql
        assert sql.count("%s") == len(params)


def test_not_closed_list_stays_scoped_to_the_owner(monkeypatch):
    for sql, params in _capture(monkeypatch, "concerns", {"society_id": 1, "concern_creator_id": 7}):
        assert "c.status != 'closed'" in sql and "c.created_by=%s" in sql and 7 in params


def test_ticket_card_and_list_skip_the_same_cancelled_tickets(monkeypatch):
    card = " ".join(KPI_CARDS["kpi_events_tickets"]["query"].split())
    live = " ".join(loaders.LIVE_TICKET_SQL.split())
    assert live.removeprefix("AND ") in card
    for sql, _ in _capture(monkeypatch, "event_ticket_items", {"society_id": 1}):
        assert loaders.LIVE_TICKET_SQL in sql


def test_gate_refuses_a_ticket_whose_receipt_was_cancelled(monkeypatch):
    from app.services import qr_service

    def execute(sql, params=None, **kw):
        assert "UPDATE" not in sql, "a refused ticket must not be marked used"
        return {"status": "active", "receipt_status": "cancelled"}

    monkeypatch.setattr(qr_service.db, "_execute", execute)
    result = qr_service.validate_event_ticket_qr(1, 1, 2)
    assert result["gate_action"] == "deny" and "cancelled" in result["reason"]


def test_ticket_item_and_booking_are_separate_profiles(monkeypatch):
    from app.dash_apps.drilldown.registry import DRILLDOWN_MAP, to_plural, to_singular

    assert to_singular("event_ticket_items") == "event_ticket_item"
    assert DRILLDOWN_MAP["list_event_ticket_items"]["target"] == "profile_event_ticket_item"
    assert to_plural("event_ticket") == "event_tickets"
    seen = []
    monkeypatch.setattr(loaders.db, "_execute", lambda sql, params=None, **kw: seen.append(sql))
    loaders.load_profile("event_ticket_item", 5, society_id=1, user_id=7)
    assert "FROM event_ticket_items eti" in seen[0] and "eti.user_id" not in seen[0]


@pytest.mark.parametrize("role,expected", [
    ("vendor", {"all"}),
    ("security", {"all", "resident_and_staff"}),
    ("apartment", {"all", "resident_and_staff", "resident_only"}),
    ("admin", {"all", "resident_and_staff", "resident_only"}),
])
def test_event_audience(role, expected):
    assert {o for o in ("all", "resident_and_staff", "resident_only") if loaders.event_visible(o, role)} == expected


# ── real PostgreSQL (rolled back) ─────────────────────────────────────────
@pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
def test_cancel_event_voids_tickets_and_blocks_sale_and_revival():
    import psycopg2
    import psycopg2.extras

    from database.db_config import connection_params

    conn = psycopg2.connect(**connection_params(), cursor_factory=psycopg2.extras.RealDictCursor)
    try:
        cur = conn.cursor()

        def one(sql, *params):
            cur.execute(sql, params)
            return cur.fetchone()

        user = one("SELECT id, society_id FROM users WHERE role='apartment' ORDER BY id LIMIT 1")
        sid, uid = user["society_id"], user["id"]
        event = one("INSERT INTO events(society_id,title,event_date) VALUES (%s,'Holi',CURRENT_DATE+5) RETURNING id", sid)["id"]
        book = "INSERT INTO event_tickets(society_id,event_id,user_id,quantity_adult,status) VALUES (%s,%s,%s,1,'active') RETURNING id"
        ticket = one(book, sid, event, uid)["id"]
        item = one("INSERT INTO event_ticket_items(event_ticket_id,society_id,ticket_type,qr_payload) "
                   "VALUES (%s,%s,'ADULT','T-CANCEL') RETURNING id", ticket, sid)["id"]

        assert one("SELECT * FROM fn_cancel_event(%s,%s,%s)", event, sid + 999, uid)["ok"] is False
        first = one("SELECT * FROM fn_cancel_event(%s,%s,%s)", event, sid, uid)
        assert first["ok"] and first["buyer_ids"] == [uid]
        assert one("SELECT status FROM event_ticket_items WHERE id=%s", item)["status"] == "cancelled"
        assert one("SELECT status FROM event_tickets WHERE id=%s", ticket)["status"] == "cancelled"
        assert one("SELECT COUNT(*) AS n FROM fn_events_list(%s) WHERE id=%s", sid, event)["n"] == 0
        assert one("SELECT * FROM fn_cancel_event(%s,%s,%s)", event, sid, uid)["ok"] is False
        with pytest.raises(psycopg2.Error, match="cancelled"):
            cur.execute(book, (sid, event, uid))
    finally:
        conn.rollback()
        conn.close()


def test_buyer_picker_resolves_for_the_sell_ticket_form():
    from app.dash_apps.callbacks.drillin_callbacks import _physical_table
    from app.dash_apps.drilldown.drillin import get_drillin_config

    for field in ("entity_id", "acc_id"):
        assert get_drillin_config(_physical_table("event_ticket"), field), field


@pytest.mark.parametrize("saved", [True, False])
def test_emergency_alert_skips_vendors_and_reports_an_unsaved_alert(monkeypatch, saved):
    from app.services import push_service as ps

    seen = {}

    def execute(sql, params=None, **kw):
        seen["sql"] = sql
        return [{"id": 2}, {"id": 3}]

    def send(ids, title, body, **kw):
        if not saved:
            ps.report_push_problem("In-app notifications could not be saved for 2 user(s).")
        return 0, 0

    monkeypatch.setattr(ps.db, "_execute", execute)
    monkeypatch.setattr(ps, "send_bulk_push", send)
    monkeypatch.setattr("app.security.service_guard.audit_event", lambda *a, **k: None)
    assert ps.notify_emergency(1, 9) == (2, saved)
    assert "role <> 'vendor'" in seen["sql"] and "'visitor'" in seen["sql"]


@pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
def test_only_an_admin_can_issue_a_vendor_a_ticket():
    import psycopg2
    import psycopg2.extras

    from database.db_config import connection_params

    conn = psycopg2.connect(**connection_params(), cursor_factory=psycopg2.extras.RealDictCursor)
    try:
        cur = conn.cursor()

        def one(sql, *params):
            cur.execute(sql, params)
            return cur.fetchone()

        vendor = one("SELECT id, society_id FROM users WHERE role='vendor' ORDER BY id LIMIT 1")
        sid = vendor["society_id"]
        admin = one("SELECT id FROM users WHERE role='admin' AND society_id=%s LIMIT 1", sid)["id"]
        acc = one("SELECT a.id FROM accounts a LEFT JOIN accounts p ON p.society_id=a.society_id AND p.id=a.parent_account_id "
                  "WHERE a.society_id=%s AND (a.tab_name='EventT' OR p.tab_name='EventT') LIMIT 1", sid)["id"]
        add = "INSERT INTO events(society_id,title,event_date,open_to,account_id,ticket_price) VALUES (%s,'E',CURRENT_DATE+5,%s,%s,0) RETURNING id"
        public = one(add, sid, "all", acc)["id"]
        private = one(add, sid, "resident_only", acc)["id"]
        sell = "SELECT * FROM fn_sell_event_ticket(%s,%s,1,0,'cash',%s)"

        assert one(sell, vendor["id"], public, admin)["status"] == "confirmed"
        for event, creator, reason in ((public, vendor["id"], "Vendors cannot"), (private, admin, "residents")):
            cur.execute("SAVEPOINT s")
            with pytest.raises(psycopg2.Error, match=reason):
                cur.execute(sell, (vendor["id"], event, creator))
            cur.execute("ROLLBACK TO SAVEPOINT s")
    finally:
        conn.rollback()
        conn.close()
