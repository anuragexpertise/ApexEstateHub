"""Events / Concerns KPI cards against the lists they open, and the event-ticket gate scan. No database."""
import pytest

from app.dash_apps.drilldown import loaders
from app.dash_apps.drilldown.registry import DRILLDOWN_MAP
from app.dash_apps.pages.card_catalogue import KPI_CARDS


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
