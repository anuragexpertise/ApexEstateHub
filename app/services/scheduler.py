import logging

from database.db_manager import db

try:
    from app.services.retention_engine import sweep_all_societies
except Exception:  # noqa: BLE001
    def sweep_all_societies():
        return {}
import threading
import time

import app.services.push_service as PushService
from app.services.redis_broker import _REDIS_URL, redis_sync
from app.utils import as_ist, now_ist

logger = logging.getLogger(__name__)

poll_event_signal = threading.Event()


def _is_missing_schema(exc: BaseException) -> bool:
    """True for 'relation/function does not exist' (UndefinedTable / UndefinedFunction): the database is reachable but the
    schema has not been installed, which is an install problem to report once, not a traceback every sweep."""
    return getattr(exc, "pgcode", None) in ("42P01", "42883") or type(exc).__name__ in ("UndefinedTable", "UndefinedFunction")

def _is_db_unavailable(exc: BaseException) -> bool:
    """No connection could be had. The job runs again on its next cycle, so one warning line is enough."""
    return type(exc).__name__ in ("DatabaseUnavailable", "OperationalError")


def _log_job_failure(message: str, exc: BaseException) -> None:
    if _is_db_unavailable(exc):
        logger.warning("%s: database unavailable, will retry (%s)", message, str(exc).strip())
    else:
        logger.error(message, exc_info=exc)


def _get_next_poll_event_time():
    query = '''
    SELECT MIN(event_time) AS next_run FROM (
        SELECT ends_at AS event_time FROM polls WHERE status = 'active' AND ends_at > NOW()
        UNION
        SELECT ends_at - INTERVAL '15 minutes' AS event_time FROM polls WHERE status = 'active' AND reminder_sent_at IS NULL AND (ends_at - INTERVAL '15 minutes') > NOW()
    ) sub;
    '''
    try:
        res = db._execute(query, fetch_one=True)
        return res.get('next_run') if res else None
    except Exception as e:  # noqa: BLE001
        if _is_missing_schema(e):
            logger.warning("Poll scheduler idle: database schema is not installed (run `python3 database/migrate.py`).")
        else:
            logger.error(f"Error fetching next poll event time: {e}")
        return None

# The longest a poll can stay undeclared after ends_at if its own wake-up is missed (restart, sleep, lock held).
POLL_SWEEP_SECONDS = 300


def poll_scheduler_loop():
    logger.info("Event-driven poll scheduler loop started.")
    while True:
        poll_event_signal.clear()
        # Run first: the next-event query only looks forward, so polls that ended while the app was down
        # would otherwise stay 'active' until some other poll came due.
        expire_polls_job()
        next_run = _get_next_poll_event_time()
        wait_seconds = POLL_SWEEP_SECONDS
        if next_run:
            wait_seconds = min(max((as_ist(next_run) - now_ist()).total_seconds(), 1), POLL_SWEEP_SECONDS)
        poll_event_signal.wait(timeout=wait_seconds)


def retention_sweep_loop():
    logger.info("Retention sweep loop started.")
    while True:
        try:
            results = sweep_all_societies()
            for key, result in results.items():
                logger.info(
                    "Retention sweep %s.%s: %d rows too old, %d eligible for purge",
                    key[0], key[1], len(result.too_old), result.total_eligible,
                )
        except Exception:
            logger.exception("retention sweep job failed")
        time.sleep(86400)  # run once per day

def poll_redis_listener_loop():
    if not redis_sync or not _REDIS_URL:
        return
    while True:
        try:
            r = redis_sync.Redis.from_url(_REDIS_URL, socket_timeout=5, socket_connect_timeout=5)
            pubsub = r.pubsub()
            pubsub.subscribe("poll_schedule_update")
            logger.info("Poll scheduler Redis listener subscribed.")
            for message in pubsub.listen():
                if message["type"] == "message":
                    poll_event_signal.set()
            pubsub.close()
            r.close()
        except Exception:  # noqa: BLE001
            time.sleep(2)

def expire_polls_job():
    if not redis_sync or not _REDIS_URL:
        _run_poll_expiry()
        return

    try:
        r = redis_sync.Redis.from_url(_REDIS_URL, socket_timeout=2)
        acquired = r.set("lock:expire_polls_job", "locked", nx=True, ex=50)
        r.close()
        
        if acquired:
            _run_poll_expiry()
    except Exception as e:  # noqa: BLE001
        logger.debug(f"Redis lock error in expire_polls_job: {e}")

def _run_poll_expiry():
    try:
        societies = db._execute("SELECT id FROM societies", fetch_all=True) or []
        for society in societies:
            society_id = society["id"]
            expired = db._execute(
                "SELECT id, society_id, title FROM fn_declare_expired_polls(%s)",
                (society_id,), fetch_all=True,
            ) or []
            for poll in expired:
                try:
                    from app.dash_apps.callbacks.card_catalogue_callbacks import (
                        invalidate_kpi_cache,
                    )
                    invalidate_kpi_cache("polls")
                    PushService.notify_poll_results_declared(
                        society_id, poll.get("title") or "Untitled poll"
                    )
                except Exception:
                    logger.exception(
                        "poll expiry notification failed (poll_id=%s, society_id=%s)",
                        poll.get("id"), society_id,
                    )
    except Exception as exc:  # noqa: BLE001
        _log_job_failure("poll expiry job failed", exc)

    try:
        societies = db._execute("SELECT id FROM societies", fetch_all=True) or []
        for society in societies:
            society_id = society["id"]
            soon_rows = db._execute(
                "SELECT * FROM fn_get_polls_ending_soon(%s, 15)",
                (society_id,), fetch_all=True,
            ) or []
            if soon_rows:
                targets = PushService.get_notification_targets(society_id, roles=["apartment"])
                if targets:
                    for soon in soon_rows:
                        # Claim the reminder atomically BEFORE sending. Every gunicorn
                        # worker runs this loop (and the Redis lock is optional), so
                        # without the claim each worker sends its own copy.
                        claimed = db._execute(
                            "UPDATE polls SET reminder_sent_at = NOW() "
                            "WHERE id = %s AND reminder_sent_at IS NULL RETURNING id",
                            (soon["id"],), fetch_one=True,
                        )
                        if not claimed:
                            continue
                        PushService.send_bulk_push(
                            targets, "⏰ Poll Ending Soon",
                            f"Poll '{soon['title']}' ends at {soon['ends_at']}",
                            url="/dashboard/polls", society_id=society_id,
                        )
    except Exception as exc:  # noqa: BLE001
        _log_job_failure("poll reminder job failed", exc)

STALE_SWEEP_INTERVAL_SECONDS = 6 * 3600


def sweep_stale_reversals_job():
    """Flag reversal requests nobody has checked for STALE_DAYS (fn_mc_flag_stale_reversals is idempotent: it returns only
    the newly flagged ones) and tell the Core officers, who may now check them whoever the table names."""
    try:
        from app.services import maker_checker_service as mcs
        try:
            mcs.flag_sod_conflicts()            # one person ran a vendor's whole enrol -> approve -> pay chain
        except Exception as exc:  # noqa: BLE001
            if _is_missing_schema(exc) or _is_db_unavailable(exc):
                raise                       # the second sweep would fail the same way
            logger.exception("segregation-of-duties sweep failed")
        flagged = mcs.flag_stale_reversals()
    except Exception as exc:  # noqa: BLE001
        if _is_missing_schema(exc):
            logger.warning("stale reversal sweep skipped: database schema is not installed (run `python3 database/migrate.py`).")
        else:
            _log_job_failure("stale reversal sweep failed", exc)
        return []
    by_society: dict = {}
    for r in flagged:
        by_society.setdefault(r["flagged_society"], []).append(r)
    for society_id, rows in by_society.items():
        try:
            core = db._execute(
                "SELECT DISTINCT user_id AS id FROM committee_offices WHERE society_id = %s AND status = 'active' "
                "AND office_code IN ('president','secretary','treasurer') "
                "AND term_start <= (NOW() AT TIME ZONE 'Asia/Kolkata')::date "
                "AND (term_end IS NULL OR term_end >= (NOW() AT TIME ZONE 'Asia/Kolkata')::date)", (society_id,), fetch_all=True) or []
            targets = [c["id"] for c in core if c.get("id")]
            if targets:
                PushService.send_bulk_push(
                    targets, "Reversal waiting over a week",
                    f"{len(rows)} reversal request(s) have waited too long. Any Core officer may now check them in To Do.",
                    url="/dashboard", society_id=society_id)
        except Exception:
            logger.exception("stale reversal notification failed (society_id=%s)", society_id)
    return flagged


def stale_reversal_loop():
    logger.info("Stale reversal sweep started.")
    while True:
        sweep_stale_reversals_job()
        time.sleep(STALE_SWEEP_INTERVAL_SECONDS)


def init_scheduler():
    t1 = threading.Thread(target=poll_scheduler_loop, daemon=True, name="poll-scheduler")
    t1.start()

    t2 = threading.Thread(target=retention_sweep_loop, daemon=True, name="retention-sweep")
    t2.start()

    t3 = threading.Thread(target=poll_redis_listener_loop, daemon=True, name="poll-redis-listener")
    t3.start()
    t4 = threading.Thread(target=stale_reversal_loop, daemon=True, name="stale-reversal-sweep")
    t4.start()
    logger.info("Event-driven poll scheduler initialized.")
