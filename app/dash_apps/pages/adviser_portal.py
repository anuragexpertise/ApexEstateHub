# app/dash_apps/pages/adviser_portal.py
"""The adviser's own screen (Auditor, CA, Advocate): the appointment, what the role may read, and the masked ledger export."""
from __future__ import annotations

import dash_bootstrap_components as dbc
from dash import dcc, html

from app.security import adviser_access as aa
from app.utils import today_ist
from database.db_manager import db

_MUTED = {"fontSize": "12px", "color": "#667"}
_CARD = {"padding": "12px 14px", "margin": "8px 0", "background": "#f6f8fb", "border": "1px solid #e1e7ef", "borderRadius": "8px"}

RESOLUTIONS_SHOWN = 50
_DECISION_CHARS = 110


def _closed_message(row: dict | None, today) -> str:
    """Why this login has no access today, in the words that are true for this appointment.

    The adviser_access.in_force() test fails for four different reasons; saying "not signed yet" for all of them sent an adviser
    whose term had not started, or whose term had ended, to the wrong office.
    """
    if not row:
        return "No appointment is linked to this login. Ask the society to appoint you."
    ended = row["term_end"] < today
    if row.get("revoked_at") or not row.get("active"):
        if ended or row.get("revoked_reason") == "Term ended":
            return f"Your term ended on {row['term_end']:%d %b %Y}. Ask the society to renew you."
        return "Your appointment was revoked. Ask the society to appoint you again."
    if ended:
        return f"Your term ended on {row['term_end']:%d %b %Y}. Ask the society to renew you."
    if row["term_start"] > today:
        return f"Your term starts on {row['term_start']:%d %b %Y}. Access opens on that day."
    return ("Your appointment has not been signed by the President, Secretary and Treasurer yet, or a signature is no longer valid. "
            "Ask the society.")


def _clip(text: str | None, limit: int = _DECISION_CHARS) -> str:
    """Cut long decision text for the table, and show the cut with an ellipsis so a reader never mistakes it for the whole decision."""
    t = text or ""
    return t if len(t) <= limit else t[:limit].rstrip() + "\u2026"


def adviser_portal_page(user_id: int | None, society_id: int | None):
    cur = aa.in_force(user_id) if user_id else None
    if not cur:
        row = aa.appointment(user_id) if user_id else None
        return html.Div([html.H5("Adviser access"), dbc.Alert(_closed_message(row, today_ist()), color="warning")], style={"padding": "16px"})
    appt = db._execute("SELECT * FROM adviser_appointments WHERE id=%s", (cur["appointment_id"],), fetch_one=True)
    left = (appt["term_end"] - today_ist()).days
    caps = aa.CAPABILITIES[cur["kind"]]
    sid = cur["society_id"]
    res = db._execute("""SELECT r.id, r.body, r.status, r.legacy, r.legacy_outcome, m.held_on, m.type FROM resolutions r JOIN meetings m ON m.id=r.meeting_id
                          WHERE m.society_id=%s ORDER BY m.held_on DESC, r.id DESC LIMIT %s""", (sid, RESOLUTIONS_SHOWN), fetch_all=True) or []
    ag = db._execute("SELECT id FROM society_agreements WHERE society_id=%s", (sid,), fetch_one=True)
    body = [
        html.H5(f"{cur['kind'].title()} access"),
        html.Div([html.Strong(appt["name"]), html.Span(f"  {appt['firm'] or ''}", style=_MUTED),
                  html.Div(f"Term {appt['term_start']:%d %b %Y} to {appt['term_end']:%d %b %Y}: {left} day(s) left. {appt['scope'] or ''}", style=_MUTED)], style=_CARD),
        html.H6("Resolutions"),
        dbc.Table([html.Thead(html.Tr([html.Th(h) for h in ("Date", "Meeting", "Decision", "Status")])),
                   html.Tbody([html.Tr([html.Td(f"{r['held_on']:%d %b %Y}"), html.Td(r["type"]), html.Td(_clip(r["body"])),
                                        html.Td("legacy evidence" if r["legacy"] else r["status"])]) for r in res])],
                  size="sm", style={"fontSize": "12px"}) if res else html.Div("No resolutions recorded.", style=_MUTED),
        html.Div(f"Showing the latest {RESOLUTIONS_SHOWN} resolutions. Ask the society for earlier ones.", style=_MUTED) if len(res) >= RESOLUTIONS_SHOWN else None,
        html.H6("Agreement", className="mt-3"),
        html.A("Verify the signed Agreement", href=f"/verify/agreement/{ag['id']}", target="_blank") if ag else html.Div("None.", style=_MUTED),
        html.H6("The books", className="mt-3"),
    ]
    if "export" in caps:
        body += [html.Div("Ledger as CSV. Owner and member names are hidden and the file carries your name as a watermark. Every download is logged.", style=_MUTED),
                 dbc.Button("Download ledger", id="adv-export-btn", color="primary", size="sm", n_clicks=0, className="mt-1"),
                 dcc.Download(id="adv-export-dl"), html.Div(id="adv-export-msg", className="mt-2")]
    else:
        body += [dbc.Alert(f"An {cur['kind'].title()} reads resolutions and legal records only. The ledger is closed to this role.", color="secondary", className="py-2"),
                 dcc.Download(id="adv-export-dl"), html.Div(id="adv-export-msg"), dbc.Button(id="adv-export-btn", n_clicks=0, style={"display": "none"})]
    return html.Div(body, style={"padding": "16px", "maxWidth": "980px"})
