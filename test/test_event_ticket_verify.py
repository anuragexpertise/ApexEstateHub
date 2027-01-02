"""Admin → Events tab: verifying a ticket confirms the money for its whole booking."""
import pytest

from app.dash_apps.drilldown import loaders
from app.dash_apps.drilldown.renderers import _PORTAL_PERMS
from app.services.event_service import book_event_tickets
from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

live = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)


def _one(sql, params=()):
    from database.db_manager import db
    return db._execute(sql, params, fetch_one=True)


@pytest.fixture
def booking():
    from database.db_manager import db

    acc = _one("SELECT a.society_id AS sid, a.id FROM accounts a LEFT JOIN accounts p ON p.society_id=a.society_id "
               "AND p.id=a.parent_account_id WHERE a.tab_name='EventT' OR p.tab_name='EventT' "
               "ORDER BY a.society_id LIMIT 1")
    sid = acc["sid"]
    buyer = _one("SELECT id FROM users WHERE society_id=%s AND role='apartment' ORDER BY id LIMIT 1", (sid,))["id"]
    admin = _one("SELECT id FROM users WHERE society_id=%s AND role='admin' ORDER BY id LIMIT 1", (sid,))["id"]
    event = _one("INSERT INTO events (society_id, title, event_date, account_id, ticket_price) "
                 "VALUES (%s,'verify-test', fn_today_ist()+3, %s, 100) RETURNING id", (sid, acc["id"]))["id"]
    result, msg = book_event_tickets(sid, event, buyer, 2, 0, created_by=buyer)
    assert result, msg
    yield {"sid": sid, "admin": admin, **result}
    # Other suites audit the seeded events, so leave the table as we found it.
    db._execute("DELETE FROM event_ticket_items WHERE event_ticket_id=%s", (result["event_ticket_id"],))
    db._execute("DELETE FROM event_tickets WHERE id=%s", (result["event_ticket_id"],))
    db._execute("DELETE FROM events WHERE id=%s", (event,))


def _state(booking_id):
    return _one("SELECT t.status AS booking, r.status AS receipt, "
                "(SELECT string_agg(DISTINCT i.status, ',') FROM event_ticket_items i WHERE i.event_ticket_id=t.id) "
                "AS items, (SELECT COUNT(i.scanned_at) FROM event_ticket_items i WHERE i.event_ticket_id=t.id) "
                "AS scanned FROM event_tickets t JOIN receipts r ON r.id=t.receipt_id WHERE t.id=%s", (booking_id,))


@live
def test_verifying_one_ticket_confirms_the_booking_receipt(booking):
    ok, msg = loaders.verify_event_ticket_item(booking["items"][0]["item_id"], booking["admin"], booking["sid"])
    assert ok, msg
    assert dict(_state(booking["event_ticket_id"])) == {
        "booking": "active", "receipt": "confirmed", "items": "active", "scanned": 0}


@live
def test_booking_left_active_over_a_pending_receipt_can_still_be_verified(booking):
    from database.db_manager import db

    db._execute("UPDATE event_tickets SET status='active' WHERE id=%s", (booking["event_ticket_id"],))
    ok, msg = loaders.verify_event_ticket(booking["event_ticket_id"], booking["admin"])
    assert ok, msg
    assert _state(booking["event_ticket_id"])["receipt"] == "confirmed"


def test_admin_ticket_lists_are_view_only():
    assert _PORTAL_PERMS[("admin", "event_ticket_items")] == {"view"}
    assert _PORTAL_PERMS[("admin", "event_tickets")] == {"view"}
