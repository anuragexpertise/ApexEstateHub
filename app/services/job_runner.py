"""
Scheduled jobs (Gold-Standard Plan v3, task 1.4). Host-neutral: any scheduler (Render Cron Jobs, cron) runs

    python scripts/run_job.py <job>

Each run writes a `job_runs` row (started, finished, ok/failed, detail, error). A failure raises an alert to every
platform master and the process exits non-zero so the scheduler also flags it. Jobs should use the restricted
application login (database/app_role.py), not the owner.

    anchors      daily   anchor every society's ledger chain and verify every anchor signature
    patrol       hourly  mark missed patrols and assign new ones
    ratification daily   expire overdue ratifications (fn_expire_overdue_ratifications)
    expiry       daily   end adviser appointments past their term; expire stale eSign requests
    billing      daily   generate every active society's maintenance bills and overdue interest, so owners see their dues on the
                         1st whether or not anyone opened a screen (the SQL generator used to run only on a list load)
    compliance   daily   committee warnings: dated obligations (30/7 days, overdue), complaint SLA, 72-hour breach intimation
    watchdog     hourly  alert the masters when any of the above has not run lately (a scheduler that never fires
                         leaves no failed row, so only a check on the log can notice it)

Plan v4, C.8. The schedule itself lives on the host: see docs/SCHEDULER.md.
"""
from __future__ import annotations

import json
import logging
import traceback

log = logging.getLogger(__name__)


def _db(db=None):
    if db is not None:
        return db
    from database.db_manager import db as _default
    return _default


def job_anchors(db=None) -> dict:
    from app.security import ledger_anchor
    results = ledger_anchor.anchor_all(None, "scheduled", db=_db(db))
    failed = [r for r in results if not r["ok"]]
    bad_sigs = ledger_anchor.verify_signatures(None, db=_db(db))
    detail = {"anchored": len(results) - len(failed), "failed": [{"society_id": r["society_id"], "error": r["error"]} for r in failed],
              "signature_problems": bad_sigs}
    if failed or bad_sigs:
        raise JobFailed(f"{len(failed)} society anchors failed, {len(bad_sigs)} signature problems", detail)
    return detail


def job_patrol(db=None) -> dict:
    import scripts.patrol_cron as pc  # noqa: WPS433
    pc.init_db()
    pc.check_missed_tasks()
    pc.assign_random_patrols()
    return {"ran": True}


def job_ratification(db=None) -> dict:
    d = _db(db)
    items = d._execute("SELECT fn_expire_ratification_items() AS n", fetch_one=True)
    row = d._execute("SELECT fn_expire_overdue_ratifications() AS n", fetch_one=True)
    row = {"n": int(row["n"] or 0) + int((items or {}).get("n") or 0)}
    return {"expired": int(row["n"])}


def job_expiry(db=None) -> dict:
    """Daily: end adviser appointments past their term and expire stale eSign requests."""
    from app.security import adviser_access
    from app.services import esign_adapter
    out = adviser_access.expire_due()
    out["esign_expired"] = esign_adapter.expire_stale_requests()
    return out


def job_compliance(db=None) -> dict:
    """Daily: run the three alert sweeps that turn built-but-idle ENIP modules into real warnings (P2.2, P2.3, P3.2)."""
    from app.services import compliance_alerts as ca
    d = _db(db)
    return {"obligations": ca.obligation_alerts(d), "concern_sla": ca.concern_sla_alerts(d),
            "breach": ca.breach_intimations(d)}


def job_billing(db=None) -> dict:
    """Daily: run the bill generator and the interest accrual for every active society. Both are idempotent (ON CONFLICT DO
    NOTHING), so a re-run or an admin screen load in the same day adds nothing twice. One society failing does not stop the rest."""
    d = _db(db)
    rows = d._execute("SELECT id FROM societies WHERE onboarding_state = 'active' ORDER BY id", fetch_all=True) or []
    done, failed = 0, []
    for r in rows:
        sid = r["id"]
        try:
            d._execute("SELECT fn_auto_generate_receivables(%s)", (sid,))
            d._execute("SELECT fn_apply_receivable_interest(%s)", (sid,))
            done += 1
        except Exception as e:                                     # noqa: BLE001 - keep going, report below
            failed.append({"society_id": sid, "error": str(e)[:300]})
    detail = {"societies_billed": done, "failed": failed}
    if failed:
        raise JobFailed(f"billing failed for {len(failed)} of {len(rows)} societies", detail)
    return detail


# Bills that are not new to the owner: brought forward from before EstateHub, or the marker row that records an advance.
_NOT_A_NEW_BILL = ("r.description NOT ILIKE 'Opening dues%%' AND r.description NOT ILIKE 'Arrears brought forward%%' "
                   "AND r.description NOT ILIKE 'Advance Credit%%'")


def _notify_new_bills(d, notify=None) -> dict:
    """Push one "your bill is ready" message per resident for the bills raised since the last time this ran.

    Which bills are new is a watermark, not a flag on the bill: each run stores the database time it looked up to
    ('notified_through') in its job_runs.detail, and the next run starts from the latest one stored. A bill the web app
    raised on an admin screen load during the day is therefore announced too, and none is announced twice. If this step
    fails nothing is stored, so the next run covers the gap. It never raises: billing is the job, the message is the extra."""
    out = {"notified_owners": 0, "notify_failed": 0}
    try:
        if notify is None:
            from app.services.push_service import notify_bill_issued as notify
        through = d._execute("SELECT NOW()::timestamp AS t", fetch_one=True)["t"]
        prev = d._execute("SELECT detail->>'notified_through' AS t FROM job_runs "
                          "WHERE job_name = 'billing' AND detail->>'notified_through' IS NOT NULL ORDER BY id DESC LIMIT 1",
                          fetch_one=True)
        since = (prev or {}).get("t")
        if not since:                       # first ever run: announce the last day's bills, never the whole back-catalogue
            since = d._execute("SELECT (NOW() - INTERVAL '1 day')::timestamp AS t", fetch_one=True)["t"]
        rows = d._execute(
            "SELECT u.id AS user_id, n.months, n.total, n.first_due, n.period_month "
            "FROM (SELECT r.society_id, r.entity_id AS apt_id, COUNT(DISTINCT r.period_month) AS months, "
            "             SUM(r.amount - r.paid_amount) AS total, MIN(r.due_date) AS first_due, MIN(r.period_month) AS period_month "
            "        FROM receivables r "
            "       WHERE r.role = 'apartment' AND r.status IN ('pending', 'partial') AND r.amount > r.paid_amount "
            "         AND r.created_at >= %s AND r.created_at < %s AND " + _NOT_A_NEW_BILL + " "
            "       GROUP BY r.society_id, r.entity_id) n "
            "JOIN users u ON u.role = 'apartment' AND u.linked_id = n.apt_id AND u.society_id = n.society_id AND u.active "
            "ORDER BY u.id",
            (since, through), fetch_all=True) or []
        for r in rows:
            try:
                label = r["period_month"].strftime("%b %Y") if r.get("period_month") else None
                notify(r["user_id"], int(r["months"]), r["total"], r.get("first_due"), label)
                out["notified_owners"] += 1
            except Exception:                                      # noqa: BLE001 - one resident's failure must not stop the rest
                log.exception("bill-ready message to user %s failed", r.get("user_id"))
                out["notify_failed"] += 1
        out["notified_through"] = str(through)
    except Exception as e:                                         # noqa: BLE001 - reported in the run detail, billing stands
        log.exception("bill-ready messages failed")
        out["notify_error"] = str(e)[:300]
    return out


def job_billing_cycle(db=None, notify=None) -> dict:
    """The 02:00 IST billing run: raise the bills, accrue interest, then tell residents about their new bills.
    Notifying happens even when one society failed to bill, so one bad society cannot silence the others."""
    d = _db(db)
    failure = None
    try:
        detail = job_billing(d)
    except JobFailed as e:
        failure, detail = e, dict(e.detail or {})
    detail.update(_notify_new_bills(d, notify))
    if failure:
        raise JobFailed(str(failure), detail)
    return detail


# How long each job may go without a finished, successful run before the watchdog complains. Daily jobs get a little over a
# day (a late scheduler start is not an outage); hourly jobs get a little over two hours.
MAX_AGE_HOURS = {"anchors": 26, "patrol": 2.5, "ratification": 26, "expiry": 26, "compliance": 26, "billing": 26}


def job_watchdog(db=None) -> dict:
    d = _db(db)
    stale = []
    for name, hours in MAX_AGE_HOURS.items():
        row = d._execute("SELECT MAX(finished_at) AS last_ok FROM job_runs WHERE job_name=%s AND status='ok'", (name,), fetch_one=True)
        age = d._execute("SELECT EXTRACT(EPOCH FROM (NOW() - %s::timestamp)) / 3600.0 AS h", ((row or {}).get("last_ok"),), fetch_one=True) \
            if (row or {}).get("last_ok") else None
        if age is None or float(age["h"]) > hours:
            stale.append({"job": name, "last_ok": str((row or {}).get("last_ok")), "max_age_hours": hours})
    if stale:
        raise JobFailed("not run on time: " + ", ".join(x["job"] for x in stale), {"stale": stale})
    return {"checked": sorted(MAX_AGE_HOURS)}


def check_restricted_login(db=None) -> str | None:
    """None when the connection is the restricted application login; otherwise why it is not. The scheduler must not run
    as the owner or a superuser, because that is the login the append-only protections are meant to hold against."""
    row = _db(db)._execute(
        "SELECT r.rolsuper AS su, current_user AS who, "
        "       EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'estatehub_app') AS role_exists, "
        "       CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'estatehub_app') "
        "            THEN pg_has_role(current_user, 'estatehub_app', 'member') ELSE FALSE END AS app_member "
        "FROM pg_roles r WHERE r.rolname = current_user", fetch_one=True)
    if not row:
        return "could not read the database login"
    if row["su"]:
        return f"connected as superuser {row['who']!r}; use the restricted login (database/app_role.py)"
    if not row["role_exists"]:
        return "the estatehub_app role does not exist; run database/app_role.py --apply"
    if not row["app_member"]:
        return f"login {row['who']!r} is not a member of estatehub_app (database/app_role.py)"
    return None


JOBS = {"anchors": job_anchors, "patrol": job_patrol, "ratification": job_ratification, "expiry": job_expiry, "compliance": job_compliance,
        "billing": job_billing_cycle, "watchdog": job_watchdog}


class JobFailed(RuntimeError):
    def __init__(self, msg, detail=None):
        super().__init__(msg)
        self.detail = detail


def alert_masters(job: str, error: str, db=None) -> int:
    """Best effort: push a notification to every platform master. Returns how many were attempted."""
    d = _db(db)
    masters = d._execute("SELECT id FROM users WHERE role = 'master'", fetch_all=True) or []
    try:
        from app.services.push_service import send_push_notification
    except Exception:                                              # noqa: BLE001
        return 0
    n = 0
    for m in masters:
        try:
            send_push_notification(user_id=m["id"], title=f"Scheduled job failed: {job}", body=error[:200])
            n += 1
        except Exception:
            log.exception("could not alert master %s", m["id"])
    return n


def run_job(name: str, db=None, alert=alert_masters) -> dict:
    """Run one job and record it. Returns {'status', 'detail'|'error'}. Never raises for a job failure."""
    if name not in JOBS:
        raise ValueError(f"Unknown job {name!r}; choose from {sorted(JOBS)}")
    d = _db(db)
    run = d._execute("INSERT INTO job_runs (job_name) VALUES (%s) RETURNING id", (name,), fetch_one=True)
    try:
        detail = JOBS[name](d)
        d._execute("UPDATE job_runs SET status='ok', finished_at=NOW(), detail=%s::jsonb WHERE id=%s",
                   (json.dumps(detail, default=str), run["id"]))
        return {"status": "ok", "detail": detail, "run_id": run["id"]}
    except Exception as exc:                                       # noqa: BLE001 - recorded and alerted, not hidden
        detail = getattr(exc, "detail", None)
        msg = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
        d._execute("UPDATE job_runs SET status='failed', finished_at=NOW(), detail=%s::jsonb, error=%s WHERE id=%s",
                   (json.dumps(detail, default=str) if detail is not None else None, msg + "\n" + traceback.format_exc()[-1500:], run["id"]))
        try:
            alert(name, msg, d)
        except Exception:
            log.exception("alerting masters failed")
        return {"status": "failed", "error": msg, "run_id": run["id"]}
