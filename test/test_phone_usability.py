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
