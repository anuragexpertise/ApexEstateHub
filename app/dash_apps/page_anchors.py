"""Hidden stand-ins for components that only some pages render.

Several callbacks write to the drill panel or the Customize editor together with components that exist on every page.
Dash raises "A nonexistent object was used in an `Output`" when only part of a callback's outputs is on screen, so each
page gets a hidden stand-in for whatever it does not render itself. They are never added beside a real one: two
components with one id confuse Dash's index.
"""
import dash_bootstrap_components as dbc
from dash import dcc, html

_ANCHORS = {
    "drill-content":        lambda: html.Div(id="drill-content"),
    "drill-breadcrumb":     lambda: html.Div(id="drill-breadcrumb"),
    "kpi-row":              lambda: html.Div(id="kpi-row"),
    "layout-portal-select": lambda: dcc.Dropdown(id="layout-portal-select", options=[], value=None),
    "layout-tab-select":    lambda: dcc.Dropdown(id="layout-tab-select", options=[], value=None),
    "layout-group-filter":  lambda: dcc.Dropdown(id="layout-group-filter", options=[], value=None),
    "dnd-active-zone":      lambda: html.Div(id="dnd-active-zone"),
    "dnd-palette-zone":     lambda: html.Div(id="dnd-palette-zone"),
    "active-count-badge":   lambda: dbc.Badge(id="active-count-badge"),
}


def _ids(node, found):
    if isinstance(node, (list, tuple)):
        for child in node:
            _ids(child, found)
        return found
    component_id = getattr(node, "id", None)
    if isinstance(component_id, str):
        found.add(component_id)
    children = getattr(node, "children", None)
    if children is not None:
        _ids(children, found)
    return found


def with_anchors(page):
    """``page`` plus a hidden stand-in for every anchor it does not already render."""
    present = _ids(page, set())
    missing = [make() for component_id, make in _ANCHORS.items() if component_id not in present]
    return html.Div([page, html.Div(missing, style={"display": "none"})])
