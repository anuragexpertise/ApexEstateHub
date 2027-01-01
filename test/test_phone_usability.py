"""Phone usability regressions: visitor tab loads, menu and contrast rules stay wired."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def test_visitor_tab_renders_when_its_container_is_inserted():
    src = _read("app/dash_apps/callbacks/visitor_pass_callbacks.py")
    block = src[src.index('Output("visitor-pass-container", "children")'):src.index("def render_visitor_pass_page")]
    assert "prevent_initial_call=False" in block


def test_hamburger_reads_the_drawer_state():
    src = _read("app/dash_apps/callbacks/shell_callbacks.py")
    assert 'State("app-sidebar",         "className")' in src


def test_contrast_mode_sidebar_is_black_on_white():
    css = _read("app/assets/style.css")
    block = css[css.index("sidebar tabs black on white"):]
    assert "html.high-contrast #app-sidebar *" in block and "color: #000000 !important" in block


def test_qr_callbacks_module_imports():
    """A missing i18n import once stopped the whole QR module (gate scanning) from registering."""
    import importlib

    importlib.import_module("app.dash_apps.callbacks.qr_callbacks")


def test_gate_guard_has_an_offline_fallback():
    assert "_gate_outage_card(lang)" in _read("app/dash_apps/pages/portal_pages.py")
    assert "Do not write Aadhaar" in _read("app/static/gate_register.html")


def test_first_sign_in_shows_only_the_password():
    assert '"first-login"' in _read("app/dash_apps/callbacks/account_callbacks.py")
    assert ".first-login #qs-disable-btn" in _read("app/assets/style.css")


def test_hindi_sign_in_screen():
    from app.utils.i18n import tr

    assert tr("Continue", "hi") != "Continue" and tr("Continue", "en") == "Continue"
    assert tr("not translated", "hi") == "not translated"


def test_guard_page_follows_the_selected_language():
    from flask import Flask

    from app.dash_apps.pages.portal_pages import security_portal_page

    with Flask(__name__).test_request_context(headers={"Cookie": "eh_lang=hi"}):
        page = str(security_portal_page("pass_evaluation"))
    assert "आपातकाल" in page
    assert "No internet?" not in page
