"""A To Do row click opens the screen that completes the task (no live database: loaders are faked)."""
import pytest

dc = pytest.importorskip("app.dash_apps.callbacks.drilldown_callbacks")

STORE = {"stack": [{"card_id": "dashboard_admin"}, {"card_id": "list_todo_tasks"}], "prefill": {}}


def _task(key, **kw):
    return {"task_key": key, "title": "T", "detail": "D", "amount": 100, "ref_id": key.split(":", 1)[1], **kw}


@pytest.fixture()
def fake(monkeypatch):
    rows = {}

    def load_profile(entity, pk, sid):
        if entity == "todo_task":
            return rows.get(str(pk))
        return {"flat_number": "A-101", "pending_dues": 2500}
    monkeypatch.setattr(dc.loaders, "load_profile", load_profile)
    return rows


@pytest.mark.parametrize("key,card", [
    ("receipt:7", "profile_receipt"), ("dues:3", "form_pay_dues_new"),
    ("handover_day:2026-12-17", "form_cash_handover_new"), ("reversal:5", "form_check_decide"),
    ("check:9", "form_check_decide"), ("concern:4", "profile_concern"), ("setup:upi", "profile_society"),
])
def test_task_opens_its_working_screen(fake, key, card):
    fake[key] = _task(key)
    out = dc._route_todo_task(STORE, key, 1)
    assert out["stack"][-1]["card_id"] == card
    assert len(out["stack"]) == 3          # dashboard > list > working screen: no profile hop


@pytest.mark.parametrize("key", ["billgroup:abc", "handover:2"])
def test_money_posting_tasks_keep_the_task_profile(fake, key):
    fake[key] = _task(key)
    assert dc._route_todo_task(STORE, key, 1) is None


def test_task_not_listed_for_user_is_not_routed(fake):
    assert dc._route_todo_task(STORE, "receipt:99", 1) is None


def _ids(node, out):
    cid = getattr(node, "id", None)
    if isinstance(cid, dict):
        out.append(cid)
    kids = getattr(node, "children", None)
    for k in (kids if isinstance(kids, (list, tuple)) else [kids]):
        if k is not None and not isinstance(k, (str, int, float)):
            _ids(k, out)
    return out


@pytest.mark.parametrize("role", ["admin", "apartment", "security"])
def test_todo_rows_are_keyed_by_task_key_not_zero(role):
    """Regression: rows were keyed by row['id'] (absent for tasks) -> pk '0' -> every click found no record."""
    from app.dash_apps.drilldown import renderers
    rows = [{"task_key": "receipt:12", "title": "Verify receipt", "detail": "A-101", "amount": 500,
             "priority_label": "High", "age_label": "3 h"},
            {"task_key": "dues:3", "title": "Pay overdue maintenance", "detail": "2 bills", "amount": 2500,
             "priority_label": "Normal", "age_label": "2 days"}]
    cols = [{"label": "Task", "field": "title"}, {"label": "Detail", "field": "detail"}]
    card = renderers.render_list_card("list_todo_tasks", "To Do Tasks", "fa-list-check", cols, rows, "todo_tasks",
                                      total_rows=2, auth_data={"role": role})
    ids = _ids(card, [])
    row_pks = {i["pk"] for i in ids if i.get("type") == "list-row"}
    assert row_pks == {"receipt:12", "dues:3"}
