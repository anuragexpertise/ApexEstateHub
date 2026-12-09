"""S4 acceptance: seat-all shows a progress modal while the background job runs."""

import dash
import pytest
from dash import html


def test_seat_all_layout_has_modal_and_progress():
    """The seat-all panel renders a modal with progress bar, store and poll interval."""
    import dash_bootstrap_components as dbc
    from app.dash_apps.pages import onboarding_page as op

    panel = op._seat_all_panel({})
    text = str(panel)
    assert "onb-seat-modal" in text
    assert "onb-seat-bar" in text
    assert "onb-seat-msg" in text
    assert "onb-seat-jobid" in text
    assert "onb-seat-poll" in text
    assert "onb-seat-close" in text


def test_seat_all_callbacks_register():
    """The seat-all start and poll callbacks register on a real Dash app."""
    dash = pytest.importorskip("dash")
    dbc = pytest.importorskip("dash_bootstrap_components")
    from app.dash_apps.callbacks.onboarding_callbacks import register_onboarding_callbacks
    from app.dash_apps.pages import onboarding_page as op
    app = dash.Dash(__name__, suppress_callback_exceptions=True, external_stylesheets=[dbc.themes.BOOTSTRAP])
    app.layout = html.Div(op._seat_all_panel({}))
    register_onboarding_callbacks(app)
    ids = [str(c) for c in app.callback_map.keys()]
    assert any("seat-jobid" in c for c in ids), f"seat-jobid output not found in {ids}"
    assert any("seat-modal" in c for c in ids), f"seat-modal output not found in {ids}"
    assert any("seat-poll" in c for c in ids), f"seat-poll output not found in {ids}"


def test_seat_poll_is_single_flight_and_rearms():
    """The poll listens to seat-tick (not the Interval) and a continuing poll answers disabled=False to re-arm the Interval."""
    dash = pytest.importorskip("dash")
    dbc = pytest.importorskip("dash_bootstrap_components")
    from app.dash_apps.callbacks.onboarding_callbacks import register_onboarding_callbacks
    from app.dash_apps.pages import onboarding_page as op
    app = dash.Dash(__name__, suppress_callback_exceptions=True, external_stylesheets=[dbc.themes.BOOTSTRAP])
    app.layout = html.Div(op._seat_all_panel({}))
    register_onboarding_callbacks(app)
    spec = {k: v for k, v in app.callback_map.items()}
    poll = next(v for k, v in spec.items() if "seat-bar.value" in k)
    ins = [f"{i['id']}.{i['property']}" for i in poll["inputs"]]
    assert ins == ["onb-seat-tick.data"], ins
    ticks = [k for k in spec if "onb-seat-tick.data" in k and "seat-bar" not in k]
    assert ticks, "the clientside tick callback must exist"
    assert any("onb-seat-rearm" in str(v["inputs"]) for v in spec.values())


def test_seating_reports_a_step_per_office(monkeypatch):
    """seat_founding_committee tells the job what it is doing, so the bar moves instead of sitting at 'Working...'."""
    import inspect
    from app.services import onboarding_service as ob
    src = inspect.getsource(ob.seat_founding_committee)
    assert "progress=None" in src and "_step(1," in src and "_step(2 + CORE_OFFICES.index(office)" in src


def test_signature_job_poll_is_single_flight():
    """job_view's poll listens to jobtick (not the Interval), with a tick, a bar-cancel and a rearm callback, and the page carries the helpers."""
    dash = pytest.importorskip("dash")
    dbc = pytest.importorskip("dash_bootstrap_components")
    from app.dash_apps.callbacks.onboarding_callbacks import register_onboarding_callbacks
    from app.dash_apps.pages import onboarding_page as op
    app = dash.Dash(__name__, suppress_callback_exceptions=True, external_stylesheets=[dbc.themes.BOOTSTRAP])
    app.layout = html.Div(op.job_view(2, "x"))
    register_onboarding_callbacks(app)
    poll = next(v for k, v in app.callback_map.items() if "jobbar" in k and "children" in k)
    assert [i["property"] for i in poll["inputs"]] == ["data"] and "onb-jobtick" in str(poll["inputs"][0]["id"])
    flat = str(app.callback_map)
    assert "onb-jobrearm" in flat and "onb-jobpoll" in flat
    ids = str(app.layout)
    assert "onb-jobtick" in ids and "onb-jobrearm" in ids
