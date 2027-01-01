"""Admin → Dashboard tab: a KPI card, the list it opens and the Customize editor must agree."""
import pytest

from app.dash_apps.callbacks.customize_kpi_callbacks import get_kpi_ids_for_portal_tab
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


def test_every_default_card_can_be_re_added_in_customize():
    assert set(ADMIN_DASHBOARD) <= set(get_kpi_ids_for_portal_tab("admin", "dashboard"))


@pytest.mark.parametrize("card_id,expected", [
    ("kpi_receipts_pending", ["reconciled_at IS NULL"]),
    ("kpi_attendance_count", ["g.role = %s", "g.time_in < %s", "g.time_out >= %s", "g.time_out < %s"]),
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
@pytest.mark.parametrize("card_id", [c for c in ADMIN_DASHBOARD if c not in NOT_ROW_COUNTS])
def test_card_value_equals_its_list_total(card_id):
    from database.db_manager import db

    cfg = KPI_CARDS[card_id]
    value = db._execute(cfg["query"], (1,) * cfg["params"], fetch_one=True)["v"]
    _rows, total = loaders.load_list(*_drilldown(card_id), page_size=1000)
    assert int(value) == total
