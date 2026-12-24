"""Owner Visitor Pass: the list shows the owner's passes with a usable QR button."""
from datetime import date
from unittest.mock import patch

from app.dash_apps.callbacks import visitor_pass_callbacks as vp


def test_list_uses_own_flat_and_returns_table_columns():
    row = {"id": 7, "name": "Ravi", "status": "approved", "qr_payload": "1-VST-7",
           "visit_date": date(2026, 12, 24)}
    with patch.object(vp.db, "_execute", return_value=[row]) as ex:
        page = str(vp._render_visitor_pass_page(1, 3, "all").to_plotly_json())
    sql, params = ex.call_args.args
    assert params == (1, 3)
    assert "qr_payload" in sql and "source='owner'" in sql
    assert "Ravi" in page and "'visitor_id': 7" in page


def test_tiles_filter_by_date_and_status():
    today = vp.today_ist().isoformat()
    rows = [{"visit_date": today, "status": "entered"},
            {"visit_date": today, "status": "denied"},
            {"visit_date": "2999-01-01", "status": "approved"}]
    assert {k: len(vp._filtered(rows, k)) for k in vp._TILES} == {
        "today": 1, "upcoming": 1, "inside": 1, "all": 3}
