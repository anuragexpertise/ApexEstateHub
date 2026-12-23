#!/usr/bin/env python3
"""
Run one scheduled job and log it in job_runs (see app/services/job_runner.py).

    python scripts/run_job.py billing        # daily:  generate maintenance bills + overdue interest for every active society
    python scripts/run_job.py anchors        # daily:  anchor every society, then verify every signature
    python scripts/run_job.py patrol         # hourly
    python scripts/run_job.py ratification   # daily
    python scripts/run_job.py expiry         # daily:  end adviser terms, expire stale eSign requests
    python scripts/run_job.py compliance     # daily:  obligation / complaint-SLA / breach-intimation warnings to the committee
    python scripts/run_job.py watchdog       # hourly: alerts when a job above has not run on time

The jobs refuse to run as the database owner or a superuser (set JOB_ALLOW_OWNER_LOGIN=1 only on a development machine).
See docs/SCHEDULER.md for the schedule, the login and how to read the run log.

Schedule: a Cloudflare Cron Trigger starts `run_job.py tick` (app/routes/cron_routes.py) at minute 30 UTC (on the IST hour). Patrol and the watchdog run
every time; billing, anchors, ratification, expiry and compliance run once a day, from the 02:00 IST tick. See due_jobs().
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.job_runner import JOBS, run_job  # noqa: E402


DAILY = ("billing", "anchors", "ratification", "expiry", "compliance")   # in this order: bills before anchors
DAILY_HOUR_IST = 2
DAILY_MAX_ATTEMPTS = 3          # a job that keeps failing stops retrying (and alerting) until tomorrow


def due_jobs(hour_ist: int, done: set[str] = frozenset()) -> list[str]:
    """What one hourly `tick` runs. Patrol every hour, the watchdog last, and from 02:00 IST every daily job not yet
    done today, so a missed or failed 02:00 run is caught up by a later tick."""
    daily = [j for j in DAILY if j not in done] if hour_ist >= DAILY_HOUR_IST else []
    return ["patrol", *daily, "watchdog"]


def done_today(now_ist_dt, db=None) -> set[str]:
    """Daily jobs that need no further run since 02:00 IST today: succeeded, or tried DAILY_MAX_ATTEMPTS times."""
    if db is None:
        from database.db_manager import db
    # An age, not a wall-clock time: job_runs.started_at is in the database session's timezone, which may not be IST.
    age = now_ist_dt.hour * 3600 + now_ist_dt.minute * 60 + now_ist_dt.second - DAILY_HOUR_IST * 3600
    rows = db._execute(
        "SELECT job_name FROM job_runs WHERE started_at >= NOW()::timestamp - make_interval(secs => %s) "
        "GROUP BY job_name HAVING bool_or(status = 'ok') OR COUNT(*) >= %s",
        (max(age, 0), DAILY_MAX_ATTEMPTS), fetch_all=True) or []
    return {r["job_name"] for r in rows}


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in {*JOBS, "tick"}:
        print(f"usage: run_job.py {{{'|'.join(sorted(JOBS))}|tick}}", file=sys.stderr)
        return 2
    if os.getenv("JOB_ALLOW_OWNER_LOGIN", "").strip().lower() not in ("1", "true", "yes"):
        from app.services.job_runner import alert_masters, check_restricted_login
        why = check_restricted_login()
        if why:
            msg = f"{sys.argv[1]} not run: {why}"
            print("refused", msg, file=sys.stderr)
            try:
                alert_masters(sys.argv[1], msg)
            except Exception:                                      # noqa: BLE001 - the exit status still flags it
                pass
            return 1
    if sys.argv[1] == "tick":
        from app.utils import now_ist
        now = now_ist()
        try:
            done = done_today(now)
        except Exception as e:                     # noqa: BLE001 - without the log, fall back to the 02:00 run only
            print("could not read job_runs:", e, file=sys.stderr)
            done = set() if now.hour == DAILY_HOUR_IST else set(DAILY)
        names = due_jobs(now.hour, done)
    else:
        names = [sys.argv[1]]
    failed = False
    for name in names:
        try:
            out = run_job(name)                    # one job_runs row each, as before
        except Exception as e:                     # noqa: BLE001 - one job must not stop the others
            out = {"status": "failed", "error": str(e)}
        print(name, out["status"], out.get("detail") or out.get("error"))
        failed = failed or out["status"] != "ok"
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
