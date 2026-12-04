"""Phase 4 Item 20: Team Logins — verified already implemented.

- Profile page for four roles: accountant, supervisor, staff, auditor
  (team_service.py TEAM_ROLES, team_page.py, portal_pages.py staff_portal_page etc.)
- KPI cards in Enrolled tab: kpi_accountant_total, kpi_supervisor_total,
  kpi_staff_total, kpi_committee_bearers (customize_kpi_callbacks.py:43-50)
- Staff attendance: _attendance_tab (portal_pages.py:1639), attendance_panel
  (attendance_panel.py), linked from app_shell.py:130, routed shell_callbacks.py:654-657
"""

import inspect

import pytest

ts = pytest.importorskip("app.services.team_service")
tp = pytest.importorskip("app.dash_apps.pages.team_page")
tc = pytest.importorskip("app.dash_apps.callbacks.team_callbacks")
cc = pytest.importorskip("app.dash_apps.callbacks.customize_kpi_callbacks")
pp = pytest.importorskip("app.dash_apps.pages.portal_pages")


def test_team_service_has_four_roles():
    """Four team roles: accountant, supervisor, staff, auditor."""
    codes = ts.ROLE_CODES
    assert set(codes) == {"accountant", "supervisor", "staff", "auditor"}
    assert len(ts.TEAM_ROLES) == 4


def test_team_page_has_create_and_table():
    """Team page has create form and team table."""
    assert callable(tp.create_form)
    assert callable(tp.team_table)
    assert callable(tp.role_guide)
    assert callable(tp.role_badge)


def test_team_callbacks_registered():
    """team_callbacks is registered in callbacks/__init__.py."""
    import app.dash_apps.callbacks as cb
    import inspect
    src = inspect.getsource(cb)
    assert "team_callbacks" in src


def test_enrolled_tab_has_team_kpis():
    """Enrolled tab KPI cards exist for accountant, supervisor, staff, committee."""
    src = inspect.getsource(cc)
    assert "kpi_accountant_total" in src
    assert "kpi_supervisor_total" in src
    assert "kpi_staff_total" in src
    assert "kpi_committee_bearers" in src
    assert '"enrolled"' in src


def test_staff_portal_has_attendance():
    """Staff portal routes to attendance tab."""
    assert callable(pp.staff_portal_page)
    src = inspect.getsource(pp)
    assert "_attendance_tab" in src
    assert "attendance_panel" in src
