"""Compliance alerts: the scheduled caller for three ENIP modules that were built and tested but never run.

    obligations.py        (P2.3)  dated UP-AOA obligations: warn the committee at 30 / 7 days and when overdue
    concern_sla.py        (P3.2)  complaint response timers: warn when a concern is due soon or overdue
    dpdp_service breach   (P2.2)  a breach past the 72-hour Board intimation SLA gets its notification task

Each function takes the database handle and an `as_of` time so it can be replayed (time-travel) without waiting, and each
is idempotent: a warning is written once per (item, state) because the dedupe key is stored in notifications.url, so the
daily job can run twice, or be retried after a failure, without nagging anyone.

Recipients are the society's active committee office-bearers who have a login (committee_offices.user_id), the same set the
SQL breach function already notifies.
The statutory bases in obligations.py are PROVISIONAL until a CA or advocate confirms them; this module only raises
warnings and does not judge whether a filing was correctly made.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone

from app.services import concern_sla, obligations

log = logging.getLogger(__name__)

_BUCKET_TITLE = {
    obligations.Bucket.OVERDUE: "Obligation overdue",
    obligations.Bucket.DUE_WITHIN_7: "Obligation due within 7 days",
    obligations.Bucket.DUE_WITHIN_30: "Obligation due within 30 days",
}

_NOTIFY_COMMITTEE = """
    INSERT INTO notifications (user_id, society_id, title, body, url, notification_type)
    SELECT c.user_id, %(society_id)s, %(title)s, %(body)s, %(url)s, %(ntype)s
      FROM committee_offices c
     WHERE c.society_id = %(society_id)s
       AND c.status = 'active'
       AND c.user_id IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM notifications n
                        WHERE n.user_id = c.user_id AND n.url = %(url)s AND n.notification_type = %(ntype)s)
"""


def _count_inserted(db, society_id, title, body, url, ntype) -> int:
    """Insert one notification per committee login, once per dedupe key. Returns how many rows were written."""
    rows = db._execute(_NOTIFY_COMMITTEE + " RETURNING 1",
                       {"society_id": society_id, "title": title[:200], "body": body, "url": url[:500], "ntype": ntype},
                       fetch_all=True) or []
    return len(rows)


# ── P2.3 obligations ─────────────────────────────────────────────────────────
def obligation_alerts(db, as_of: date | None = None) -> dict:
    as_of = as_of or date.today()
    rows = db._execute(
        "SELECT id, society_id, rule_code, due_date, reference FROM society_obligations "
        "WHERE completed_at IS NULL ORDER BY society_id, due_date", fetch_all=True) or []
    written = flagged = 0
    for r in rows:
        inst = obligations.ObligationInstance(r["rule_code"], r["due_date"], r.get("reference"))
        for st in obligations.due_soon([inst], as_of):
            flagged += 1
            if st.bucket == obligations.Bucket.OVERDUE:
                when = f"was due {st.due_date:%d %b %Y} ({-st.days_until_due} days ago)"
            else:
                when = f"is due {st.due_date:%d %b %Y} (in {st.days_until_due} days)"
            body = (f"{st.label} {when}. The date and its basis are provisional until your CA or advocate confirms "
                    f"them; mark the obligation complete once it is done.")
            written += _count_inserted(db, r["society_id"], _BUCKET_TITLE[st.bucket], body,
                                       f"obligation:{r['id']}:{st.bucket.value}", "obligation")
    return {"open": len(rows), "flagged": flagged, "notified": written}


# ── P3.2 complaint SLA ───────────────────────────────────────────────────────
def concern_sla_alerts(db, as_of: datetime | None = None) -> dict:
    as_of = as_of or datetime.now(timezone.utc).replace(tzinfo=None)   # concerns.created_at is naive UTC
    rows = db._execute(
        "SELECT id, society_id, concern_type, created_at FROM concerns WHERE status IN ('open','assigned') "
        "ORDER BY society_id, created_at", fetch_all=True) or []
    overdue = due_soon = written = 0
    for r in rows:
        prio = concern_sla.guess_priority(r.get("concern_type"))
        state = concern_sla.sla_state(r["created_at"], as_of, prio)
        if state == concern_sla.SlaState.OK:
            continue
        due = concern_sla.due_at(concern_sla._as_utc(r["created_at"]), prio)
        if state == concern_sla.SlaState.OVERDUE:
            overdue += 1
            title = "Complaint response overdue"
            body = (f"Concern #{r['id']} ({r.get('concern_type') or 'general'}, {prio} priority) passed its "
                    f"{concern_sla.window_hours(prio):g}-hour response window at {due:%d %b %H:%M} UTC. "
                    f"Provisional policy windows; please assign or resolve it.")
        else:
            due_soon += 1
            title = "Complaint response due soon"
            body = (f"Concern #{r['id']} ({r.get('concern_type') or 'general'}, {prio} priority) is due for a "
                    f"response by {due:%d %b %H:%M} UTC. Provisional policy windows.")
        written += _count_inserted(db, r["society_id"], title, body, f"concern-sla:{r['id']}:{state.value}", "concern_sla")
    return {"open_concerns": len(rows), "overdue": overdue, "due_soon": due_soon, "notified": written}


# ── P2.2 breach intimation ───────────────────────────────────────────────────
def breach_intimations(db) -> dict:
    """Generate the Board notification task for every breach past the 72-hour SLA. The SQL function is idempotent (it
    returns 0 for a breach already intimated) and writes the notifications itself."""
    due = db._execute(
        "SELECT s.id AS society_id, d.breach_id FROM societies s "
        "CROSS JOIN LATERAL fn_dpdp_breach_intimation_due(s.id) d ORDER BY s.id, d.breach_id", fetch_all=True) or []
    notified = 0
    for r in due:
        row = db._execute("SELECT fn_dpdp_notify_breach_intimation(%s,%s,NULL) AS n",
                          (r["society_id"], r["breach_id"]), fetch_one=True)
        notified += int((row or {}).get("n") or 0)
    return {"breaches_due": len(due), "notified": notified}
