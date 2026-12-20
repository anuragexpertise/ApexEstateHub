"""TAN is optional for societies: a blank TAN must not block the TDS step or the Review page."""
import json

import pytest

osvc = pytest.importorskip("app.services.onboarding_service")
w = pytest.importorskip("app.dash_apps.pages.setup_wizard")


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    monkeypatch.setattr(w.db, "_execute", lambda *a, **k: None)


def _draft(tan):
    return {"legal_regime": {"central_tds": True}, "tds": {"tan": tan, "rows": []}}


@pytest.mark.parametrize("tan", ["", None, "   "])
def test_blank_tan_is_valid_when_tds_applies(tan):
    d = _draft(tan)
    assert osvc.validate_step("tds", d, 1) == []


def test_tan_format_still_checked_when_entered():
    errs = osvc.validate_step("tds", _draft("bad"), 1)
    assert errs == ["TAN must match ABCD12345E."]
    assert osvc.validate_step("tds", _draft("ABCD12345E"), 1) == []


def test_review_does_not_block_on_blank_tan():
    draft = {"society_details": {"state": "UP", "address": "x", "email": "a@b.c", "phone": "1"},
             "legal_regime": {"central_tds": True}, "tds": {"tan": ""},
             "brought_forward": {"rows": []}}
    text = json.dumps(w.render_review(draft, None),
                      default=lambda o: o.to_plotly_json() if hasattr(o, "to_plotly_json") else str(o))
    assert "no TAN is entered" not in text
    assert "TAN (optional)" in text
