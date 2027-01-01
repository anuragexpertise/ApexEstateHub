"""Admin → Dashboard tab: a KPI card, the list it opens and the Customize editor must agree."""
import pytest

from app.dash_apps.callbacks.customize_kpi_callbacks import (
    get_kpi_ids_for_portal_tab,
    get_tabs_for_portal,
)
from app.dash_apps.callbacks.drilldown_callbacks import _compute_dynamic_filter
from app.dash_apps.drilldown import loaders, registry
from app.dash_apps.pages.card_catalogue import DEFAULT_LAYOUTS, KPI_CARDS
from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

ADMIN_DASHBOARD = DEFAULT_LAYOUTS["admin"]["dashboard"]
# Per signed-in user (todo, assigned) or a money sum (overdue): not a society-wide row count.
NOT_ROW_COUNTS = {"kpi_todo_tasks", "kpi_concerns_assigned", "kpi_receivables_overdue"}


def _drilldown(card_id):
    entry = next(v for v in vars(registry).values() if isinstance(v, dict) and card_id in v)[card_id]
    static = entry.get("filter", {})
    filters = {"society_id": 1, **static, **_compute_dynamic_filter(card_id, static, 1)}
    return entry["target"].removeprefix("list_"), filters


@pytest.mark.parametrize("tab", [t for t, ids in DEFAULT_LAYOUTS["admin"].items() if ids])
def test_every_default_card_can_be_re_added_in_customize(tab):
    assert set(DEFAULT_LAYOUTS["admin"][tab]) <= set(get_kpi_ids_for_portal_tab("admin", tab))
    assert tab in get_tabs_for_portal("admin")


def test_off_duty_list_inspector_filters_like_the_card():
    sql, params = loaders._build_list_sql(*_drilldown("kpi_security_off_duty"))
    assert "WHERE gate_pass = FALSE AND active = TRUE" in sql
    assert sql.count("%s") == len(params)


@pytest.mark.parametrize("card_id,expected", [
    ("kpi_receipts_pending", ["reconciled_at IS NULL"]),
    ("kpi_attendance_count", ["g.role IN ('SEC','ACC','SPV','STF')", "g.time_in < %s", "g.time_out >= %s", "g.time_out < %s"]),
])
def test_list_inspector_sql_carries_the_card_filters(card_id, expected):
    sql, params = loaders._build_list_sql(*_drilldown(card_id))
    for clause in expected:
        assert clause in sql
    assert sql.count("%s") == len(params)


def test_receipts_sql_with_status_and_dates_binds_every_parameter():
    sql, params = loaders._build_list_sql(
        "receipts", {"society_id": 1, "status": "pending", "date_from": "2026-04-01"})
    assert sql.count("%s") == len(params)


@pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
@pytest.mark.parametrize("card_id", [c for c in ADMIN_DASHBOARD if c not in NOT_ROW_COUNTS]
                         + ["kpi_security_off_duty", "kpi_vendors_passes", "kpi_channels_total"])
def test_card_value_equals_its_list_total(card_id):
    from database.db_manager import db

    cfg = KPI_CARDS[card_id]
    value = db._execute(cfg["query"], (1,) * cfg["params"], fetch_one=True)["v"]
    _rows, total = loaders.load_list(*_drilldown(card_id), page_size=1000)
    assert int(value) == total


def test_assigned_to_me_inspector_is_scoped_to_the_signed_in_admin():
    sql, params = loaders._build_list_sql(
        "concerns", {"society_id": 1, "assigned_status": "assigned", "adm_assignee_id": 7})
    assert "ca.role='ADM' AND ca.entity_id=%s AND ca.status=%s" in sql
    assert sql.count("%s") == len(params)


def test_assigned_to_me_is_never_cached_across_admins(monkeypatch):
    from app.dash_apps.callbacks import card_catalogue_callbacks as cards

    cards._set_cached(cards._cache_key(1, "admin", "kpi_concerns_assigned", 7), "3")
    try:
        for user_id, expected in ((7, "3"), (8, None)):
            monkeypatch.setattr(cards, "get_current_user_id", lambda user_id=user_id: user_id)
            assert cards.resolve_seed_kpi_value(1, "admin", "kpi_concerns_assigned") == expected
    finally:
        cards.invalidate_kpi_cache()


def test_month_filter_uses_the_indian_date(monkeypatch):
    from datetime import date

    from app.dash_apps.callbacks import drilldown_callbacks

    monkeypatch.setattr(drilldown_callbacks, "today_ist", lambda: date(2027, 1, 1))
    filters = _compute_dynamic_filter("kpi_attendance_count", {}, 1)
    assert filters["shift_time_out_from"] == "2027-01-01"


@pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
@pytest.mark.parametrize("entity,filters", [
    ("apartments", {"pending_dues": {"gt": 0.0}}), ("security", {}), ("events", {}), ("gate_logs", {}),
    ("active_assets", {}), ("receivables", {"status": "overdue"}), ("vendors", {}),
])
def test_list_total_follows_the_search_box(entity, filters):
    rows, total = loaders.load_list(entity, {"society_id": 1, **filters}, search="zz-no-such-row")
    assert (rows, total) == ([], 0)


@pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
def test_gate_log_names_office_employees():
    from database.db_manager import db

    user = db._execute("SELECT id, name, email FROM users WHERE society_id=1 AND role='accountant' LIMIT 1",
                       fetch_one=True)
    row = db._execute("INSERT INTO gate_access (society_id, role, entity_id) VALUES (1, 'ACC', %s) RETURNING id",
                      (user["id"],), fetch_one=True)
    try:
        logged = db._execute("SELECT entity_name FROM fn_gate_logs_named(1, NULL, CURRENT_DATE) WHERE id=%s",
                             (row["id"],), fetch_one=True)
        assert logged["entity_name"] == (user["name"] or user["email"])
    finally:
        db._execute("DELETE FROM gate_access WHERE id=%s", (row["id"],))
