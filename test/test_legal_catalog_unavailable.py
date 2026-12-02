"""No default list for the legal instruments catalogue.

When legal_instrument_catalog is missing, unreadable or empty, instruments_for_regime() must WARN (log) and raise
LegalCatalogUnavailable: the wizard shows an inline error row (plus a toast on live refresh) and Annex A gets a blocking
control, instead of a hand-copied list of Acts. A regime with no rows of its own still gets the CENTRAL rows."""
import logging

import pytest

sr = pytest.importorskip("app.services.statutory_rules")
w = pytest.importorskip("app.dash_apps.pages.setup_wizard")
ob = pytest.importorskip("app.services.onboarding_service")
dbm = pytest.importorskip("database.db_manager")


def _text(c):
    """All string content under a Dash component (or list of them)."""
    if isinstance(c, str):
        return c
    if isinstance(c, (list, tuple)):
        return "".join(_text(x) for x in c)
    return _text(getattr(c, "children", None)) if c is not None else ""


def _central_row(title="Income-tax Act, 1961"):
    return {"instrument_type": "Central Act", "title": title, "enactment_year": 1961, "display_order": 1,
            "applies_when": "always", "status": "active", "verification": "unverified"}


def _fake_db(monkeypatch, *, central=None, regime=None, raises=None):
    def fake(sql, params=None, fetch_one=False, fetch_all=False):
        if raises:
            raise raises
        return list(central or []) if "regime_code='CENTRAL'" in sql else list(regime or [])
    monkeypatch.setattr(dbm.db, "_execute", fake)


def test_seed_fallback_is_gone():
    assert not hasattr(sr, "_seed_fallback_instruments")


def test_query_failure_warns_and_raises(monkeypatch, caplog):
    _fake_db(monkeypatch, raises=RuntimeError('relation "legal_instrument_catalog" does not exist'))
    with caplog.at_level(logging.WARNING, logger=sr.__name__):
        with pytest.raises(sr.LegalCatalogUnavailable) as ei:
            sr.instruments_for_regime("UP_AOA_2010")
    assert "catalogue is not loaded" in str(ei.value)
    assert any("could not be read" in r.getMessage() for r in caplog.records)


def test_empty_catalog_warns_and_raises(monkeypatch, caplog):
    _fake_db(monkeypatch)
    with caplog.at_level(logging.WARNING, logger=sr.__name__):
        with pytest.raises(sr.LegalCatalogUnavailable):
            sr.instruments_for_regime("UP_AOA_2010")
    assert any("is empty" in r.getMessage() for r in caplog.records)


def test_regime_without_own_rows_still_gets_central(monkeypatch):
    _fake_db(monkeypatch, central=[_central_row()])
    rows = sr.instruments_for_regime("GENERIC")
    assert [r["title"] for r in rows] == ["Income-tax Act, 1961"]


def test_hierarchy_rows_show_error_not_defaults(monkeypatch):
    msg = "catalogue missing (test)"

    def boom(regime):
        raise sr.LegalCatalogUnavailable(msg)
    monkeypatch.setattr(sr, "instruments_for_regime", boom)
    rows, info = w.legal_hierarchy_rows(None, "Uttar Pradesh", None, "apartment_owners_association")
    assert info == {"error": msg}
    assert len(rows) == 1                       # one alert row, not the Level / Name / Status table
    assert msg in _text(rows[0])


def test_hierarchy_rows_normal_path_has_no_error(monkeypatch):
    monkeypatch.setattr(sr, "instruments_for_regime", lambda regime: [_central_row()])
    rows, info = w.legal_hierarchy_rows(None, "Uttar Pradesh", None, "apartment_owners_association")
    assert info == {} and len(rows) > 1


def test_annex_a_blocks_when_catalog_missing(monkeypatch):
    msg = "catalogue missing (test)"

    def boom(regime):
        raise sr.LegalCatalogUnavailable(msg)
    monkeypatch.setattr(sr, "instruments_for_regime", boom)
    monkeypatch.setattr(ob, "_row", lambda *a, **k: {"regime_code": "UP_AOA_2010"})
    monkeypatch.setattr(ob, "declaration", lambda sid: {"draft": {}})
    content, controls = ob._annex_a(1, {})
    assert content["hierarchy"] == []
    ctl = controls["legal_catalog_loaded"]
    assert ctl["passed"] is False and ctl["blocking"] is True and ctl["reason"] == msg


def test_annex_a_passes_control_when_catalog_loaded(monkeypatch):
    monkeypatch.setattr(sr, "instruments_for_regime", lambda regime: [_central_row()])
    monkeypatch.setattr(ob, "_row", lambda *a, **k: {"regime_code": "UP_AOA_2010"})
    monkeypatch.setattr(ob, "declaration", lambda sid: {"draft": {}})
    content, controls = ob._annex_a(1, {})
    assert controls["legal_catalog_loaded"]["passed"] is True
    assert len(content["hierarchy"]) == 1
