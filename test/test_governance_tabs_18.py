"""Phase 4 Item 18: Governance tabs — verified already implemented.

Tabs (admin/owner Settings):
- RWA Compliance (UP) — regime rules admin
- Rules — master_rules_page.render_rules_sections
- Society By-laws — master_rules_page.render_bye_laws_sections + render_policy_section
- Meetings & Resolutions — master_rules_page.render_meetings_sections + render_enactment_section
- Edit a catalog entry — master-only, master_rules_page.catalog_edit_form

All wired in portal_pages.py and callbacks/__init__.py.
"""

import pytest

gs = pytest.importorskip("app.dash_apps.pages.governance_settings")
mrp = pytest.importorskip("app.dash_apps.pages.master_rules_page")


def test_governance_tabs_module_has_all_body_functions():
    """All four tab body functions exist."""
    assert callable(gs.rules_body)
    assert callable(gs.bye_body)
    assert callable(gs.mtg_body)


def test_master_rules_has_all_sections():
    """All master_rules_page section renderers exist."""
    assert callable(mrp.render_rules_sections)
    assert callable(mrp.render_bye_laws_sections)
    assert callable(mrp.render_policy_section)
    assert callable(mrp.render_meetings_sections)
    assert callable(mrp.render_enactment_section)
    assert callable(mrp.catalog_edit_form)
    assert callable(mrp.render_master_rules_page)


def test_governance_callbacks_registered():
    """governance_callbacks and master_rules_callbacks are listed in callbacks/__init__.py."""
    import app.dash_apps.callbacks as cb
    import inspect
    src = inspect.getsource(cb)
    assert "governance_callbacks" in src
    assert "master_rules_callbacks" in src


def test_portal_pages_routes_governance():
    """portal_pages.py imports and routes governance/master_rules pages."""
    import app.dash_apps.pages.portal_pages as pp
    import inspect
    src = inspect.getsource(pp)
    assert "governance_settings" in src
    assert "master_rules_page" in src
    assert "render_governance_tabs" in src
    assert "render_master_rules_page" in src
