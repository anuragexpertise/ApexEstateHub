"""Phase 1 Item 4: Annex A 'unverified instruments' rule as WARNING behind a constant.

Q3 is open: the control defaults to WARNING (not blocking) so sealing is never refused
solely because an instrument is unverified. Flip ANNEX_A_UNVERIFIED_BLOCKING to True to
make it a block. Tests cover both modes.
"""

import pytest

ob = pytest.importorskip("app.services.onboarding_service")
sr = pytest.importorskip("app.services.statutory_rules")


def _central_row(title="Income-tax Act, 1961"):
    return {"instrument_type": "Central Act", "title": title, "enactment_year": 1961,
            "display_order": 1, "applies_when": "always", "status": "active",
            "verification": "unverified"}


def _annex_a_with(monkeypatch, instruments, regime_code="UP_AOA_2010", regime_assigned=True):
    monkeypatch.setattr(sr, "instruments_for_regime", lambda regime: list(instruments))
    monkeypatch.setattr(ob, "_row", lambda *a, **k: {"regime_code": regime_code} if regime_assigned else None)
    monkeypatch.setattr(ob, "declaration", lambda sid: {"draft": {"legal_regime": {}}})
    return ob._annex_a(1, {})


def test_unverified_instruments_warning_mode_does_not_block(monkeypatch):
    """Default: ANNEX_A_UNVERIFIED_BLOCKING=False -> unverified instruments warn but don't block."""
    # Force warning mode explicitly
    monkeypatch.setattr(ob, "ANNEX_A_UNVERIFIED_BLOCKING", False)
    _, controls = _annex_a_with(monkeypatch, [_central_row()])
    ctl = controls["unverified_instruments"]
    assert ctl["passed"] is False          # there IS an unverified instrument
    assert ctl["blocking"] is False        # but it does NOT block


def test_unverified_instruments_blocking_mode_blocks(monkeypatch):
    """Flip the constant: ANNEX_A_UNVERIFIED_BLOCKING=True -> unverified instruments block."""
    monkeypatch.setattr(ob, "ANNEX_A_UNVERIFIED_BLOCKING", True)
    _, controls = _annex_a_with(monkeypatch, [_central_row()])
    ctl = controls["unverified_instruments"]
    assert ctl["passed"] is False
    assert ctl["blocking"] is True         # it blocks


def test_no_unverified_instruments_passes(monkeypatch):
    """When all instruments are verified, control passes in either mode."""
    verified_row = dict(_central_row(), verification="verified")
    for blocking in (False, True):
        monkeypatch.setattr(ob, "ANNEX_A_UNVERIFIED_BLOCKING", blocking)
        _, controls = _annex_a_with(monkeypatch, [verified_row])
        ctl = controls["unverified_instruments"]
        assert ctl["passed"] is True
        assert ctl["blocking"] is False
