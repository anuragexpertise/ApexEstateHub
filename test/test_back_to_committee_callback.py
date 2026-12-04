"""Phase 2 Item 7: "Complete missing details" button references onb-back-to-committee.

The callback exists and is wired (contrary to the plan's claim that it is deleted):
- Button id: app/dash_apps/pages/setup_wizard.py:959
- Callback Input: app/dash_apps/callbacks/onboarding_callbacks.py:312
- Callback function: app/dash_apps/callbacks/onboarding_callbacks.py:316
- Uses op.hub_body (exists at app/dash_apps/pages/onboarding_page.py:939)
- Registered: app/dash_apps/callbacks/__init__.py:43 ("onboarding_callbacks")
"""

import inspect

import pytest

oc = pytest.importorskip("app.dash_apps.callbacks.onboarding_callbacks")
op = pytest.importorskip("app.dash_apps.pages.onboarding_page")


def test_back_to_committee_callback_exists():
    """The onb_back_to_committee callback is defined inside register_onboarding_callbacks."""
    import inspect
    src = inspect.getsource(oc.register_onboarding_callbacks)
    assert "def onb_back_to_committee" in src
    assert 'Input("onb-back-to-committee", "n_clicks")' in src


def test_hub_body_supports_committee_view():
    """op.hub_body accepts the view kwarg used by the callback (view='committee')."""
    sig = inspect.signature(op.hub_body)
    assert "view" in sig.parameters


def test_button_id_matches_callback_input():
    """The button id in setup_wizard.py matches the callback Input in onboarding_callbacks.py."""
    import app.dash_apps.pages.setup_wizard as sw
    import app.dash_apps.callbacks.onboarding_callbacks as cb

    # Read the source to confirm the ids match
    sw_src = open(sw.__file__).read()
    cb_src = open(cb.__file__).read()
    assert 'id="onb-back-to-committee"' in sw_src
    assert 'Input("onb-back-to-committee", "n_clicks")' in cb_src
