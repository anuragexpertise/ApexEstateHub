from app.services import people_review as pr
from app.utils.ux_toasts import normalize_toast


def test_dash_no_update_marker_shows_no_toast():
    assert normalize_toast({"_dash_no_update": "_dash_no_update"}) is None


def test_reactivate_rejects_unknown_kind():
    ok, _ = pr.reactivate(1, 1, "apartment", 1)
    assert not ok
