"""An owner's browser-held nav store must not widen what the owner sees, and Bills Paid must not be empty."""
from unittest.mock import patch

from app.dash_apps.callbacks import drilldown_callbacks as dc
from app.dash_apps.pages.card_catalogue import DEFAULT_LAYOUTS, KPI_CARDS
from app.dash_apps.drilldown.registry import DRILLDOWN_MAP


def _as(role, linked):
    return (patch.object(dc, "get_current_user_role", lambda: role),
            patch.object(dc, "get_current_linked_id", lambda: linked),
            patch.object(dc, "get_current_user_id", lambda: 1))


def test_owner_filters_ignore_a_forged_entity():
    a, b, c = _as("apartment", 7)
    with a, b, c:
        f = dc._apply_portal_filters({"society_id": 1, "entity_id": 8, "entity_role": "apartment", "apartment_id": 8}, {})
    assert f["apartment_id"] == 7 and "entity_id" not in f and "entity_role" not in f


def test_owner_opens_only_own_records():
    a, b, c = _as("apartment", 7)
    with a, b, c:
        assert dc._owner_may_see_profile("apartment", 7, {})
        assert not dc._owner_may_see_profile("apartment", 8, {})
        for kind in ("receivable", "receipt"):
            assert dc._owner_may_see_profile(kind, 1, {"role": "apartment", "entity_id": 7})
            assert not dc._owner_may_see_profile(kind, 1, {"role": "apartment", "entity_id": 8})
            assert not dc._owner_may_see_profile(kind, 1, {"role": "vendor", "entity_id": 7})


def test_staff_are_not_narrowed():
    a, b, c = _as("admin", None)
    with a, b, c:
        assert dc._owner_may_see_profile("receivable", 1, {"role": "apartment", "entity_id": 8})


def test_bills_paid_tab_has_an_own_scoped_card():
    assert DEFAULT_LAYOUTS["owner"]["owner_receipts"] == ["kpi_my_receipts"]
    assert KPI_CARDS["kpi_my_receipts"]["params"] == 2
    assert DRILLDOWN_MAP["kpi_my_receipts"]["target"] == "list_receipts"
