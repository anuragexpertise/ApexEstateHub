"""'Assigned To Me' for supervisor / staff (concerns_assigns roles SPV / STF) and the supervisor's Needs Triage
queue (concern.triage). No database: SQL is built and inspected, the filter builder is run with stubbed session."""
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


# ── _apply_portal_filters, run with a stubbed session ───────────────────────────────────────────────────────────
def _portal_filters(role, user_id=21, allowed=True):
    src = (ROOT / "app/dash_apps/callbacks/drilldown_callbacks.py").read_text(encoding="utf-8")
    a = src.index("def _apply_portal_filters(")
    b = src.index("# MEMBER LEDGER SPECIFIC CONTROLS")
    asked = []

    def check(action, resource_type, resource_id=None, *, target_society_id=None, **kw):
        asked.append((action, resource_type, target_society_id))
        return types.SimpleNamespace(allowed=allowed)

    import app.security.authorization as az
    import app.security.service_guard as sg
    old = sg.check
    sg.check = check
    try:
        ns = {"get_current_user_role": lambda: role, "get_current_user_id": lambda: user_id,
              "get_current_linked_id": lambda: None, "get_current_society_id": lambda: 1}
        exec(src[a:b], ns)
        return ns["_apply_portal_filters"], asked
    finally:
        sg.check = old


def _run(role, filters, user_id=21, allowed=True):
    import app.security.service_guard as sg
    fn, asked = _portal_filters(role, user_id, allowed)
    old = sg.check
    sg.check = lambda *a, **k: (asked.append(a) or types.SimpleNamespace(allowed=allowed))
    try:
        return fn(filters, {}), asked
    finally:
        sg.check = old


@pytest.mark.parametrize("role,key,other", [("supervisor", "spv_assignee_id", "stf_assignee_id"),
                                            ("staff", "stf_assignee_id", "spv_assignee_id")])
def test_assigned_to_me_scopes_to_the_session_user(role, key, other):
    f, _ = _run(role, {"assigned_status": "assigned"}, user_id=21)
    assert f[key] == 21 and other not in f


@pytest.mark.parametrize("role", ["supervisor", "staff"])
def test_plain_browsing_stays_society_wide(role):
    f, _ = _run(role, {})
    assert "spv_assignee_id" not in f and "stf_assignee_id" not in f


@pytest.mark.parametrize("role", ["supervisor", "staff", "vendor", "security", "apartment"])
def test_browser_cannot_choose_whose_assignments_to_filter_by(role):
    f, _ = _run(role, {"spv_assignee_id": 999, "stf_assignee_id": 999})
    assert f.get("spv_assignee_id") != 999 and f.get("stf_assignee_id") != 999


def test_triage_flag_survives_for_a_caller_holding_the_capability():
    f, asked = _run("supervisor", {"triage": True}, allowed=True)
    assert f["triage"] is True
    action, resource_type = asked[0][0], asked[0][1]
    assert str(getattr(action, "value", action)) == "concern.triage" and resource_type == "concern"


def test_triage_flag_is_dropped_when_the_capability_is_missing():
    f, _ = _run("supervisor", {"triage": True}, allowed=False)
    assert "triage" not in f


@pytest.mark.parametrize("role", ["staff", "vendor", "security", "apartment", "accountant", "auditor"])
def test_triage_flag_is_dropped_for_other_roles_without_even_asking(role):
    f, asked = _run(role, {"triage": True}, allowed=True)
    assert "triage" not in f and not asked


# ── list SQL ────────────────────────────────────────────────────────────────────────────────────────────────────
from app.dash_apps.drilldown import loaders  # noqa: E402


def _sql(filters):
    return loaders._build_list_sql("concerns", {"society_id": 1, **filters})


@pytest.mark.parametrize("key,code", [("spv_assignee_id", "SPV"), ("stf_assignee_id", "STF")])
def test_assigned_list_filters_on_the_users_row_and_status(key, code):
    sql, params = _sql({key: 21, "assigned_status": "resolved"})
    assert f"ca.role='{code}'" in sql and "ca.entity_id=%s" in sql and "ca.status=%s" in sql
    assert 21 in params and "resolved" in params


def test_assigned_list_without_status_still_requires_an_own_row():
    sql, params = _sql({"spv_assignee_id": 21})
    assert "ca.role='SPV'" in sql and 21 in params and "ca.status=%s" not in sql


def test_society_wide_total_ignores_the_assignee_filter():
    sql, params = _sql({"spv_assignee_id": 21, "society_wide": True, "status": "all"})
    assert "SPV" not in sql and 21 not in params


def test_triage_list_is_open_unassigned_concerns_oldest_first():
    sql, _ = _sql({"triage": True})
    assert "c.status='open'" in sql and "NOT EXISTS" in sql
    assert "ca.status IN ('assigned','accepted','resolved')" in sql
    assert "ORDER BY c.created_at ASC" in sql


def test_triage_keeps_a_concern_a_vendor_was_only_invited_to():
    sql, _ = _sql({"triage": True})
    assert "invited" not in sql and "bid_submitted" not in sql      # waiting for a decision = still in the queue


def test_ordinary_list_is_unchanged_newest_first():
    sql, _ = _sql({})
    assert "ORDER BY c.created_at DESC" in sql and "NOT EXISTS" not in sql


def test_live_list_path_uses_the_same_filters(monkeypatch):
    """load_list() drives the rows AND the count; it must apply the same assignee / triage SQL."""
    calls = []

    class DB:
        def _execute(self, sql, params=(), fetch_one=False, fetch_all=False, **k):
            calls.append((sql, list(params)))
            return {"n": 0} if fetch_one else []
    monkeypatch.setattr(loaders, "db", DB())
    loaders.load_list("concerns", {"society_id": 1, "triage": True, "stf_assignee_id": 22, "assigned_status": "assigned"})
    rows_sql, rows_params = calls[0]
    count_sql, count_params = calls[1]
    for sql in (rows_sql, count_sql):
        assert "ca.role='STF'" in sql and "c.status='open'" in sql and "NOT EXISTS" in sql
    assert "ORDER BY c.created_at ASC" in rows_sql
    assert 22 in rows_params and 22 in count_params


# ── KPI cards ───────────────────────────────────────────────────────────────────────────────────────────────────
from app.dash_apps.callbacks import card_catalogue_callbacks as ccc  # noqa: E402
from app.dash_apps.drilldown.registry import DRILLDOWN_MAP  # noqa: E402
from app.dash_apps.pages.card_catalogue import KPI_CARDS, DEFAULT_LAYOUTS  # noqa: E402


def test_triage_card_opens_the_triage_list():
    assert DRILLDOWN_MAP["kpi_concerns_triage"] == {
        "target": "list_concerns", "label": "Needs Triage", "filter": {"triage": True}}


def test_triage_kpi_count_matches_the_list_rule():
    q = " ".join(KPI_CARDS["kpi_concerns_triage"]["query"].split())
    assert "c.status='open'" in q and "ca.status IN ('assigned','accepted','resolved')" in q
    assert KPI_CARDS["kpi_concerns_triage"]["params"] == 1


def test_supervisor_sees_triage_and_my_concerns_cards_and_staff_sees_my_concerns():
    sup, staff = DEFAULT_LAYOUTS["supervisor"], DEFAULT_LAYOUTS["staff"]
    assert sup["concerns"][0] == "kpi_concerns_triage"
    assert {"kpi_concerns_assigned", "kpi_concerns_resolved"} <= set(sup["concerns"])
    assert {"kpi_concerns_assigned", "kpi_concerns_resolved"} <= set(staff["concerns"])
    assert "kpi_concerns_triage" not in staff["concerns"] + staff["dashboard"]      # triage is the supervisor's
    assert "kpi_concerns_triage" in sup["dashboard"] and "kpi_concerns_assigned" in staff["dashboard"]


def test_every_card_in_the_supervisor_and_staff_layouts_exists_and_drills_down():
    for role in ("supervisor", "staff"):
        for tab, cards in DEFAULT_LAYOUTS[role].items():
            for c in cards:
                assert c in KPI_CARDS, (role, tab, c)
                assert c in DRILLDOWN_MAP, (role, tab, c)


@pytest.mark.parametrize("role", ["supervisor", "staff"])
def test_my_concern_counts_are_cached_per_person(role):
    """Personal counts must not share one cache entry across everyone of the role."""
    assert {"kpi_concerns_assigned", "kpi_concerns_resolved"} <= ccc.SCOPED_CARD_IDS[role]
    src = (ROOT / "app/dash_apps/callbacks/card_catalogue_callbacks.py").read_text()
    assert 'else own_user_id if role in ("supervisor", "staff")' in src


def test_my_concern_counts_read_own_spv_or_stf_rows():
    src = (ROOT / "app/dash_apps/callbacks/card_catalogue_callbacks.py").read_text()
    blk = src[src.index('if role in ("supervisor", "staff") and own_user_id:'):][:900]
    assert 'code = "SPV" if role == "supervisor" else "STF"' in blk
    assert "role=%s AND entity_id=%s AND status=%s" in blk and "(sid, code, own_user_id, status)" in blk
