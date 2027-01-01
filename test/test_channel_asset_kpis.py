"""Admin → Channels and Assets tabs: each card equals the list it opens; posted assets cannot be hard-deleted."""
import pytest

from app.dash_apps.drilldown import loaders, registry, renderers
from app.dash_apps.pages.card_catalogue import DEFAULT_LAYOUTS, KPI_CARDS
from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

live = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
CARDS = DEFAULT_LAYOUTS["admin"]["channels"][:3] + DEFAULT_LAYOUTS["admin"]["assets"]


def test_disposed_card_opens_only_disposed_assets():
    assert registry.DRILLDOWN_MAP["kpi_assets_disposed"]["filter"] == {"disposed": True}


def test_admin_only_views_visitors():
    assert renderers._PORTAL_PERMS[("admin", "visitors")] == {"view"}


@pytest.fixture
def society():
    from database.db_manager import db

    sid = db._execute("SELECT society_id AS s FROM assets LIMIT 1", (), fetch_one=True)["s"]
    ids = []
    for state in ("calling", None):
        cid = db._execute(
            "INSERT INTO alert_channels (society_id, channel_type, name) VALUES (%s,'school_bus','kpi-test') "
            "RETURNING id", (sid,), fetch_one=True)["id"]
        ids.append(cid)
        if state:
            db._execute("INSERT INTO alert_events (society_id, channel_id, state, expires_at) "
                        "VALUES (%s,%s,%s, NOW() + INTERVAL '5 minutes')", (sid, cid, state))
    # a walk-in visitor alert: no channel, so it must not make the card and the list disagree
    eid = db._execute("INSERT INTO alert_events (society_id, state, expires_at) "
                      "VALUES (%s,'pending', NOW() + INTERVAL '5 minutes') RETURNING id", (sid,), fetch_one=True)["id"]
    yield sid
    db._execute("DELETE FROM alert_events WHERE id=%s", (eid,))
    for cid in ids:
        db._execute("DELETE FROM alert_channels WHERE id=%s", (cid,))


@live
@pytest.mark.parametrize("card_id", [c for c in CARDS if c != "kpi_assets_value"])
def test_card_equals_list_total(card_id, society):
    from database.db_manager import db

    entry = registry.DRILLDOWN_MAP[card_id]
    _, total = loaders.load_list(entry["target"].removeprefix("list_"),
                                 {"society_id": society, **entry.get("filter", {})})
    value = db._execute(KPI_CARDS[card_id]["query"], (society,), fetch_one=True)["v"]
    assert value == total


@live
def test_asset_with_ledger_entries_cannot_be_deleted(society):
    from database.db_manager import db

    pk = db._execute("SELECT source_id AS id FROM transactions WHERE source_table='assets' AND society_id=%s LIMIT 1",
                     (society,), fetch_one=True)["id"]
    for entity in ("assets", "active_assets"):
        ok, _ = loaders.delete_entity(entity, pk, society)
        assert not ok
    assert db._execute("SELECT 1 AS ok FROM assets WHERE id=%s", (pk,), fetch_one=True)
