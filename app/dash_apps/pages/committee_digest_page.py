# app/dash_apps/pages/committee_digest_page.py
"""
Committee Digest — one-screen view of what needs the Managing Committee's
attention (overdue dues, open concerns, pending journals, upcoming events).

Intended for President / Secretary / Treasurer (and their deputies). Renders
at /dashboard/committee-digest.
"""

from __future__ import annotations

import dash_bootstrap_components as dbc
from dash import html

from app.utils import format_date_ist, today_ist
from app.utils.i18n import t
from database.db_manager import db


def _card(title, value, subtitle, color, href, lang):
    return dbc.Card([
        dbc.CardBody([
            html.Div([
                html.H5(value, className="mb-1", style={
                    "fontSize": "2rem", "fontWeight": "800", "color": color, "margin": 0}),
                html.Div(title, style={"fontSize": "0.95rem", "fontWeight": "600",
                                       "color": "#15304f", "textTransform": "uppercase",
                                       "letterSpacing": "0.3px", "marginBottom": "6px"}),
                html.Div(subtitle, style={"fontSize": "0.8rem", "color": "#5f728a", "marginBottom": "10px"}),
                dbc.Button("View", id={"type": "digest-view", "to": href},
                           color="primary", outline=True, size="sm",
                           style={"fontSize": "0.8rem"}),
            ], style={"display": "flex", "flexDirection": "column", "justifyContent": "space-between", "height": "100%"}),
        ]),
    ], className="h-100", style={"border": "1px solid rgba(120,148,181,0.14)", "borderRadius": "14px",
                                 "background": "linear-gradient(180deg, rgba(255,255,255,0.9), rgba(248,251,255,0.85))"})


def _empty_state(lang):
    return dbc.Alert([
        html.I(className="fas fa-check-circle me-2", style={"color": "#17976e"}),
        html.Span(t("digest.nothing", lang)),
    ], color="success", className="mt-3", style={"fontSize": "0.95rem"})


def render_committee_digest(society_id: int, lang: str = "en") -> html.Div:
    today = today_ist()

    # ── Overdue dues ────────────────────────────────────────────────────────
    overdue_rows = db._execute("""
        SELECT COALESCE(SUM(amount - paid_amount), 0) AS total, COUNT(*) AS n
        FROM receivables
        WHERE society_id = %s
          AND status IN ('pending', 'partial')
          AND due_date < %s
          AND NOT fn_receivable_disputed_asof(id, %s)
    """, (society_id, today, today), fetch_one=True) or {}
    overdue_total = overdue_rows.get("total") or 0
    overdue_count = overdue_rows.get("n") or 0

    # ── Open concerns ───────────────────────────────────────────────────────
    open_concerns = db._execute("""
        SELECT COUNT(*) AS n FROM concerns
        WHERE society_id = %s AND status IN ('open', 'assigned')
    """, (society_id,), fetch_one=True) or {}
    concern_count = open_concerns.get("n") or 0

    # ── Pending journals ────────────────────────────────────────────────────
    pending_journals = db._execute("""
        SELECT COUNT(*) AS n FROM correcting_journals
        WHERE society_id = %s AND status = 'pending'
    """, (society_id,), fetch_one=True) or {}
    journal_count = pending_journals.get("n") or 0

    # ── Upcoming events ─────────────────────────────────────────────────────
    events = db._execute("""
        SELECT title, event_date FROM events
        WHERE society_id = %s AND event_date >= %s
        ORDER BY event_date ASC, id ASC
        LIMIT 5
    """, (society_id, today), fetch_all=True) or []

    cards = dbc.Row([
        dbc.Col(_card(t("digest.overdue_dues", lang),
                      f"₹{overdue_total:,.2f}" if overdue_total else "₹0",
                      f"{overdue_count} bill(s) past due" if overdue_count else "All clear",
                      "#de5c52" if overdue_count else "#17976e", "/dashboard/receivables", lang), xs=12, md=3, className="mb-3"),
        dbc.Col(_card(t("digest.open_concerns", lang), str(concern_count),
                      "resident issue(s) awaiting attention" if concern_count else "No open concerns",
                      "#e59620" if concern_count else "#17976e", "/dashboard/concerns", lang), xs=12, md=3, className="mb-3"),
        dbc.Col(_card(t("digest.pending_journals", lang), str(journal_count),
                      "correcting journal(s) awaiting approval" if journal_count else "No pending journals",
                      "#b98a07" if journal_count else "#17976e", "/dashboard/correcting-journals", lang), xs=12, md=3, className="mb-3"),
        dbc.Col(_card(t("digest.upcoming_events", lang), str(len(events)),
                      "event(s) coming up" if events else "No upcoming events",
                      "#1d74d8" if events else "#17976e", "/dashboard/events", lang), xs=12, md=3, className="mb-3"),
    ])

    event_items = []
    for ev in (events or []):
        event_items.append(dbc.ListGroupItem([
            html.Strong(ev["title"], style={"fontSize": "0.95rem"}),
            html.Div(format_date_ist(ev["event_date"]), style={"fontSize": "0.85rem", "color": "#5f728a"}),
        ]))

    return html.Div([
        html.H2(t("digest.title", lang), className="mb-2",
                style={"fontWeight": "700", "color": "#15304f"}),
        html.P(t("digest.subtitle", lang), className="text-muted mb-4",
               style={"fontSize": "0.95rem"}),
        cards,
        html.Hr(className="my-4"),
        html.H6("Upcoming Events", className="mb-2",
                style={"fontWeight": "700", "color": "#15304f"}),
        dbc.ListGroup(event_items if event_items else [_empty_state(lang)]),
    ], className="portal-page")
