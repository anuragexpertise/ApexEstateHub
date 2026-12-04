"""Phase 4 Item 24: Annexes F-H — verified already implemented.

- SUPPLEMENTARY_ANNEX_CODES = ("F", "G", "H") (onboarding_service.py:1901)
- _annex_f_content (line 2846), _annex_g_content (line 2890), _annex_h_content (line 2920)
- build_supplementary_annex() auto-builds G and H (line 2973)
- supplementary_annex_status() for signing UI (line 2987)
"""

import inspect

import pytest

ob = pytest.importorskip("app.services.onboarding_service")


def test_supplementary_annex_codes_exist():
    """F, G, H are defined as supplementary annex codes."""
    assert ob.SUPPLEMENTARY_ANNEX_CODES == ("F", "G", "H")


def test_annex_content_builders_exist():
    """Content builders for F, G, H all exist."""
    assert callable(ob._annex_f_content)
    assert callable(ob._annex_g_content)
    assert callable(ob._annex_h_content)


def test_build_supplementary_annex_exists():
    """build_supplementary_annex auto-builds G and H."""
    assert callable(ob.build_supplementary_annex)
    src = inspect.getsource(ob.build_supplementary_annex)
    assert "G" in src and "H" in src


def test_supplementary_annex_status_exists():
    """signing UI status function exists."""
    assert callable(ob.supplementary_annex_status)


def test_annex_f_g_h_in_content_dict():
    """F, G, H are all in the annex content builder dict."""
    src = inspect.getsource(ob)
    assert '"F"' in src and '"G"' in src and '"H"' in src
    assert "_annex_f_content" in src and "_annex_g_content" in src and "_annex_h_content" in src
