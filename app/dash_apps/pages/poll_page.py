from datetime import date, datetime

import dash_bootstrap_components as dbc
from dash import dcc, html


def _to_datetime_local(val) -> str:
    """Format a DB timestamp (datetime/date/str) as the value a
    type='datetime-local' input expects: 'YYYY-MM-DDTHH:MM'."""
    if not val:
        return ""
    if isinstance(val, (datetime, date)):
        return val.strftime("%Y-%m-%dT%H:%M") if isinstance(val, datetime) else val.strftime("%Y-%m-%dT00:00")
    if isinstance(val, str):
        s = val.strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
            try:
                return datetime.strptime(s, fmt).strftime("%Y-%m-%dT%H:%M")  # noqa: DTZ007
            except ValueError:
                continue
        return s
    return ""

"""
Poll create/edit form
======================
Polls now go through the same generic KPI -> List -> Profile drilldown
as Concerns/Events (see portal_pages.py's "polls"/"admin_polls" tab and
DRILLDOWN_MAP in registry.py). This module only still supplies the
hand-built form used for New Poll / Edit Poll — both bypass the
schema-driven form builder (drilldown_callbacks.py intercepts
card_id in ("form_poll_new", "form_poll_edit")) because a poll's
variable choice count (2-5) needs a dynamic picker the generic
column-per-field form doesn't support.

The old bespoke list/detail/results view functions that used to live
here (_polls_list, _poll_detail, _poll_results, render_poll_page) were
removed 2026-08 — they targeted DOM containers (polls-list-container,
poll-detail-store, poll-results-container) that stopped being rendered
once portal_pages.py's "polls" tab switched to the generic drill panel,
so they were dead code kept alive only by poll_callbacks.py's now-also
-removed orphaned callbacks.
"""


# How a poll's votes are counted. Only a General Body Meeting poll (GBM ALL / GBM No Due) is weighted, and under
# UP_AOA_2010 it is weighted by each flat's undivided interest (bye-law 8) or, if the society chooses, by flat area.
# A Working Committee (WC) poll is always one vote per flat. The stored values are unchanged.
VOTE_BASIS_LABELS = {
    "undivided_interest": "Undivided interest % (UP_AOA_2010 bye-law 8)",
    "area": "Flat area (frozen when the poll is created)",
    "apartment": "One vote per flat",
    "custom": "Weights entered per flat (older polls)",
}
GBM_VOTE_BASES = ("undivided_interest", "area")


def vote_basis_choices(open_to, current=None):
    """(options, value, locked) for the 'Votes counted by' toggle of a poll of kind `open_to`.

    WC: one vote per flat, locked. GBM ALL / GBM No Due: undivided interest (default) or area. A stored value outside
    the toggle (an older one-vote-per-flat or custom-weight GBM poll) is shown as it is, so it can still be read."""
    if open_to == "committee":
        return [{"label": VOTE_BASIS_LABELS["apartment"], "value": "apartment"}], "apartment", True
    options = [{"label": VOTE_BASIS_LABELS[v], "value": v} for v in GBM_VOTE_BASES]
    if current and current not in GBM_VOTE_BASES and current in VOTE_BASIS_LABELS:
        return [{"label": VOTE_BASIS_LABELS[current], "value": current}], current, True
    return options, (current if current in GBM_VOTE_BASES else "undivided_interest"), False


def poll_form(sid=None, user_id=None, role=None, prefill: dict | None = None):
    """Shared Create/Edit Poll form.

    prefill=None             -> "Create New Poll"
    prefill={"id": ..., ...} -> "Edit Poll", fields pre-populated,
                                 hidden poll id carried for the save
                                 callback to know it's an update.
    """
    prefill = prefill or {}
    is_edit = bool(prefill.get("id"))
    choice_count = prefill.get("choice_count") or 2
    _vb_options, _vb_value, _vb_locked = vote_basis_choices(prefill.get("open_to") or "no_dues", prefill.get("vote_basis"))
    if prefill or _vb_locked:                      # an existing poll's basis is fixed; a WC poll has no choice
        _vb_options = [dict(o, disabled=True) for o in _vb_options]

    return html.Div([
        html.H4("Edit Poll" if is_edit else "Create New Poll",
                className="mb-0", style={"fontWeight": "800", "color": "#15304f", "fontSize": "18px"}),
        dbc.Alert(
            [html.I(className="fas fa-info-circle me-2"),
             "Admin-only: choices can't be changed once someone has voted"
             if is_edit else
             "Admin-only: create a new poll for your society"],
            color="info" if not is_edit else "warning",
            style={"fontSize": "12px", "fontWeight": "600", "padding": "8px 12px",
                   "borderRadius": "8px", "marginBottom": "8px"},
        ),
        html.Hr(style={"margin": "16px 0", "opacity": "0.12"}),
        dbc.Form([
            dcc.Input(id="poll-edit-id", type="hidden", value=str(prefill.get("id") or "")),
            dbc.Row([
                dbc.Col([
                    dbc.Label("Poll Title", html_for="poll-title-input"),
                    dbc.Input(id="poll-title-input", type="text", placeholder="Enter poll title",
                              maxLength=200, value=prefill.get("title") or ""),
                ], width=12, className="mb-3"),
            ]),
            dbc.Row([
                dbc.Col([
                    dbc.Label("Description (optional)", html_for="poll-desc-input"),
                    dbc.Textarea(id="poll-desc-input", placeholder="Optional description…", rows=3,
                                 value=prefill.get("description") or ""),
                ], width=12, className="mb-3"),
            ]),
            dbc.Row([
                dbc.Col([
                    dbc.Label("Poll Ends At (optional)", html_for="poll-ends-at"),
                    dbc.Input(id="poll-ends-at", type="datetime-local", placeholder="DD/MM/YYYY HH:MM",
                              value=_to_datetime_local(prefill.get("ends_at"))),
                ], width=4, className="mb-3"),
                dbc.Col([
                    dbc.Label("Open To", html_for="poll-open-to"),
                    dcc.Dropdown(
                        id="poll-open-to",
                        options=[
                            {"label": "GBM No Due: owners of flats with no dues (1 vote per flat)", "value": "no_dues"},
                            {"label": "GBM ALL: all owners (1 vote per flat)", "value": "all_members"},
                            {"label": "WC: Working Committee, members in office only (1 vote per flat)", "value": "committee"},
                        ],
                        value=prefill.get("open_to") or "no_dues",
                        clearable=False,
                    ),
                ], width=4, className="mb-3"),
                dbc.Col([
                    dbc.Label("Votes counted by", html_for="poll-vote-basis"),
                    dbc.RadioItems(
                        id="poll-vote-basis",
                        options=_vb_options, value=_vb_value, inline=False,
                        # fixed once the poll exists: changing it would change how cast votes count
                        inputClassName="me-1", style={"fontSize": "13px"},
                    ),
                    dbc.FormText("Every flat has exactly one vote, shared by all its family members; this only sets how much "
                                 "that vote weighs, and only for a GBM poll. A WC poll is always one vote per flat. "
                                 "An online poll is not a General Body resolution (bye-law 10: votes are cast in person)."),
                ], width=4, className="mb-3"),
            ]),
            dbc.Row([
                dbc.Col([
                    dbc.Label("Number of Choices", html_for="poll-choice-count"),
                    dcc.Dropdown(
                        id="poll-choice-count",
                        options=[
                            {"label": "2 Choices", "value": 2},
                            {"label": "3 Choices", "value": 3},
                            {"label": "4 Choices", "value": 4},
                            {"label": "5 Choices", "value": 5},
                        ],
                        value=choice_count,
                        clearable=False,
                    ),
                ], width=4, className="mb-3"),
            ]),
            dbc.Row([
                dbc.Col([
                    dbc.Label("Choice 1", html_for="poll-choice-1"),
                    dbc.Input(id="poll-choice-1", type="text", placeholder="Option 1", maxLength=100,
                              value=prefill.get("choice_1") or ""),
                ], width=4, className="mb-3"),
                dbc.Col([
                    dbc.Label("Choice 2", html_for="poll-choice-2"),
                    dbc.Input(id="poll-choice-2", type="text", placeholder="Option 2", maxLength=100,
                              value=prefill.get("choice_2") or ""),
                ], width=4, className="mb-3"),
            ]),
            dbc.Row([
                dbc.Col([
                    dbc.Label("Choice 3 (optional)", html_for="poll-choice-3"),
                    dbc.Input(id="poll-choice-3", type="text", placeholder="Option 3 (optional)", maxLength=100,
                              value=prefill.get("choice_3") or ""),
                ], width=4, className="mb-3"),
                dbc.Col([
                    dbc.Label("Choice 4 (optional)", html_for="poll-choice-4"),
                    dbc.Input(id="poll-choice-4", type="text", placeholder="Option 4 (optional)", maxLength=100,
                              value=prefill.get("choice_4") or ""),
                ], width=4, className="mb-3"),
                dbc.Col([
                    dbc.Label("Choice 5 (optional)", html_for="poll-choice-5"),
                    dbc.Input(id="poll-choice-5", type="text", placeholder="Option 5 (optional)", maxLength=100,
                              value=prefill.get("choice_5") or ""),
                ], width=4, className="mb-3"),
            ], id="poll-extra-choices"),
            dbc.Row([
                dbc.Col([
                    dbc.Button([html.I(className="fas fa-save me-2"), "Save Changes"] if is_edit
                               else [html.I(className="fas fa-plus me-2"), "Create Poll"],
                               id="poll-create-btn", color="primary", className="me-2"),
                    dbc.Button("Clear", id="poll-clear-btn", color="secondary", outline=True),
                ], width=12),
            ]),
            html.Div(id="poll-create-result", className="mt-3"),
        ], className="p-4"),
    ])


# Backwards-compatible alias — drilldown_callbacks.py's form_poll_new
# branch still imports this name.
def _create_poll_form(sid=None, user_id=None, role=None, prefill: dict | None = None):
    return poll_form(sid, user_id, role, prefill)
