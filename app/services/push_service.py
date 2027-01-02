import json
import logging
import os
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar

from dotenv import load_dotenv
from pywebpush import WebPushException, webpush

from app.services.redis_broker import notify_kpi_update
from database.db_manager import db
from database.money import money

logger = logging.getLogger(__name__)

load_dotenv()

VAPID_PRIVATE_KEY = os.getenv('VAPID_PRIVATE') or os.getenv('VAPID_PRIVATE_KEY')
VAPID_PUBLIC_KEY = os.getenv('VAPID_PUBLIC') or os.getenv('VAPID_PUBLIC_KEY')
VAPID_CLAIM_EMAIL = os.getenv('VAPID_EMAIL') or os.getenv('VAPID_CLAIM_EMAIL', 'master@estatehub.com')
FCM_SERVER_KEY = os.getenv('FCM_SERVER_KEY', '')

# (connect, read) seconds for the push-service HTTP call. Without this a dead
# endpoint can pin a gunicorn thread until the worker timeout.
WEBPUSH_TIMEOUT = (
    float(os.getenv('WEBPUSH_CONNECT_TIMEOUT', '3')),
    float(os.getenv('WEBPUSH_READ_TIMEOUT', '8')),
)


def _send_fcm(fcm_token, title, body, data=None):
    """Send a mobile push notification via Firebase Cloud Messaging.
    Gracefully no-ops if firebase_admin is not installed or FCM_SERVER_KEY is missing."""
    if not fcm_token or not FCM_SERVER_KEY:
        return False, "FCM not configured"
    try:
        from firebase_admin import messaging
        message = messaging.Message(
            notification=messaging.Notification(title=title, body=body),
            data=data or {},
            token=fcm_token,
        )
        response = messaging.send(message)
        logger.info(f"FCM sent to [REDACTED]: {response}")
        return True, response
    except Exception as e:  # noqa: BLE001
        logger.error(f"FCM send error: {e}")
        return False, str(e)


def save_push_subscription(user_id, subscription_info):
    """Save a push subscription to the multi-row push_subscriptions table."""
    try:
        sub = subscription_info if isinstance(subscription_info, dict) else json.loads(subscription_info)
        endpoint = sub.get("endpoint", "")
        keys = sub.get("keys", {})
        p256dh = keys.get("p256dh", "")
        auth = keys.get("auth", "")
        user_agent = ""
        if hasattr(subscription_info, "get"):
            user_agent = subscription_info.get("user_agent", "")
        if not endpoint:
            return False
        # One browser, one recipient: whoever subscribes here now takes it over from the previous account.
        db._execute("DELETE FROM push_subscriptions WHERE endpoint = %s AND user_id <> %s", (endpoint, user_id))
        db._execute(
            """INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth, user_agent)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (user_id, endpoint) DO UPDATE
                 SET p256dh = EXCLUDED.p256dh,
                     auth = EXCLUDED.auth,
                     user_agent = EXCLUDED.user_agent,
                     last_used_at = NOW()""",
            (user_id, endpoint, p256dh, auth, user_agent),
        )
        logger.info(f"Push subscription saved for user {user_id}")
        return True
    except Exception as e:  # noqa: BLE001
        logger.error(f"Push save error: {e}")
        return False


def get_push_subscriptions(user_id):
    """Return all active push subscriptions for a user as dicts."""
    try:
        rows = db._execute(
            "SELECT id, endpoint, p256dh, auth FROM push_subscriptions WHERE user_id = %s",
            (user_id,),
            fetch_all=True,
        )
        return rows or []
    except Exception as e:  # noqa: BLE001
        logger.error(f"Push get error: {e}")
        return []


def remove_push_subscription(user_id, endpoint):
    """Remove a specific subscription (by endpoint) for a user."""
    try:
        db._execute(
            "DELETE FROM push_subscriptions WHERE user_id = %s AND endpoint = %s",
            (user_id, endpoint),
        )
        return True
    except Exception as e:  # noqa: BLE001
        logger.error(f"Push remove error: {e}")
        return False


def _create_notification(user_id, title, body, society_id=None, url=None):
    """Persist a notification row so the in-app inbox can surface it."""
    try:
        if society_id is None:
            row = db._execute(
                "SELECT society_id FROM users WHERE id = %s",
                (user_id,), fetch_one=True
            )
            society_id = row["society_id"] if row else None
        db._execute(
            """INSERT INTO notifications (user_id, society_id, title, body, url, notification_type, read, created_at)
               VALUES (%s, %s, %s, %s, %s, 'push', FALSE, NOW())""",
            (user_id, society_id, title, body, url or '/dashboard/')
        )
    except Exception as e:  # noqa: BLE001
        logger.error(f"create_notification error: {e}")


def send_push_notification(user_id, title, body, icon=None, url=None, society_id=None):
    """Send push notification to user across all their active subscriptions.

    The in-app notification (which drives the dashboard toast/inbox via
    polling or SSE) is always persisted first, independent of whether the
    actual browser push succeeds.
    """
    _create_notification(user_id, title, body, society_id=society_id, url=url)

    if not VAPID_PRIVATE_KEY or not VAPID_PUBLIC_KEY:
        logger.warning("Push notifications disabled: VAPID keys not configured. In-app notification still recorded.")
        return False, "VAPID keys not configured"

    subs = get_push_subscriptions(user_id)
    if not subs:
        logger.warning(f"No subscriptions found for user {user_id}. In-app notification still recorded.")
        return False, "No subscriptions found"

    success_count = 0
    last_error = None
    for sub in subs:
        try:
            subscription_info = {
                "endpoint": sub["endpoint"],
                "keys": {
                    "p256dh": sub["p256dh"],
                    "auth": sub["auth"],
                },
            }
            notification_data = {
                'title': title,
                'body': body,
                'icon': icon or '/static/assets/EH_logo.png',
                'url': url or '/dashboard/',
            }
            webpush(
                subscription_info=subscription_info,
                data=json.dumps(notification_data),
                vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims={'sub': f'mailto:{VAPID_CLAIM_EMAIL}'},
                timeout=WEBPUSH_TIMEOUT,
            )
            success_count += 1
            db._execute(
                "UPDATE push_subscriptions SET last_used_at = NOW() WHERE id = %s",
                (sub["id"],),
            )
        except WebPushException as e:
            logger.error(f"WebPush error for user {user_id} sub {sub['id']}: {e}")
            resp = getattr(e, 'response', None)
            # requests.Response has no .read(); calling it raised AttributeError
            # out of this handler, so expired subscriptions were never purged
            # and the remaining subscriptions for the user were skipped.
            status = getattr(resp, 'status_code', None)
            if resp is not None:
                logger.error(f"Push service responded {status}: {(getattr(resp, 'text', '') or '')[:200]}")
            last_error = str(e)
            if status in (404, 410):
                db._execute("DELETE FROM push_subscriptions WHERE id = %s", (sub["id"],))
        except Exception as e:  # noqa: BLE001
            logger.error(f"Push notification error for user {user_id} sub {sub['id']}: {e}")
            last_error = str(e)

    if success_count == 0 and last_error:
        return False, last_error
    return True, f"Sent to {success_count}/{len(subs)} subscriptions"

def send_payment_reminder(user_id, amount, due_date):
    """Send payment reminder notification"""
    title = "💰 Payment Reminder"
    body = f"Your payment of ₹{amount} is due by {due_date}"
    return send_push_notification(user_id, title, body)

def send_gate_access_notification(user_id, status, location="Main Gate"):
    """Send gate access notification"""
    title = "🚪 Gate Access Alert"
    body = f"Access {status} at {location}"
    return send_push_notification(user_id, title, body)

def send_maintenance_update(user_id, apartment, status):
    """Send maintenance update notification"""
    title = "🔧 Maintenance Update"
    body = f"Maintenance request for {apartment} is {status}"
    return send_push_notification(user_id, title, body)

# ── Bulk / targeted notification helpers (NEW) ──────────────────────────────

def get_notification_targets(society_id, roles=None, exclude_user_id=None):
    """
    Return user_ids in a society matching one or more roles.

    Deliberately NOT filtered to push_subscription IS NOT NULL: these ids
    feed the in-app notification inbox/toast (via send_push_notification's
    _create_notification call) as well as actual browser push. Excluding
    non-subscribed users here would silently drop the in-app notification
    for anyone who hasn't opted into browser push, even though the dashboard
    toast has nothing to do with push delivery.
    """
    try:
        from database.db_manager import db
        query = "SELECT id FROM users WHERE society_id = :sid AND COALESCE(active, TRUE)"
        params = {"sid": society_id}
        if roles:
            query += " AND role = ANY(:roles)"
            params["roles"] = list(roles)
        if exclude_user_id:
            query += " AND id != :exclude_id"
            params["exclude_id"] = exclude_user_id
        rows = db._execute(query, params, fetch_all=True) or []
        return [r["id"] for r in rows]
    except Exception as e:  # noqa: BLE001
        logger.error(f"get_notification_targets error: {e}")
        _report_problem("Could not look up who to notify.", society_id=society_id)
        return []


# ── Problem reporting: surface push failures to the person who caused them ──
#
# Two delivery paths, neither needs Redis/SSE:
#   * collect_push_problems(): a request handler that can show its own toast
#     right away wraps its work in this; problems found on that thread are
#     collected into a list it can display.
#   * otherwise (background threads, unwrapped handlers) the problem is stored
#     as a 'push_error' row in the acting user's notifications; the shell's
#     notification poll turns it into a warning toast.
_sync_problems: ContextVar = ContextVar("push_sync_problems", default=None)
PUSH_PROBLEM_TYPE = "push_error"


@contextmanager
def collect_push_problems():
    """Collect push problems reported on this thread while the block runs."""
    problems = []
    token = _sync_problems.set(problems)
    try:
        yield problems
    finally:
        _sync_problems.reset(token)


def _current_actor_id():
    try:
        from app.security.audit_context import get_current_user_id
        return get_current_user_id()
    except Exception:  # noqa: BLE001
        return None


def _report_problem(message, society_id=None, actor_id=None):
    """Tell the acting user a notification step failed. Never raises."""
    logger.error(f"push problem: {message}")
    collector = _sync_problems.get()
    if collector is not None:
        if message not in collector:
            collector.append(message)
        return
    uid = actor_id or _current_actor_id()
    if not uid:
        return  # scheduler / no signed-in actor: log only
    try:
        db._execute(
            """INSERT INTO notifications (user_id, society_id, title, body, url, notification_type, read, created_at)
               SELECT u.id, COALESCE(%s, u.society_id), %s, %s, '/dashboard/', %s, FALSE, NOW()
               FROM users u WHERE u.id = %s""",
            (society_id, "⚠️ Notification problem", message, PUSH_PROBLEM_TYPE, uid),
        )
    except Exception as e:  # noqa: BLE001
        logger.error(f"could not store push problem for user {uid}: {e}")


def report_push_problem(message, society_id=None):
    """Public hook for callers that catch a notification exception themselves."""
    _report_problem(message, society_id=society_id)


# ── Bulk delivery (set-based: constant number of queries regardless of N) ───
#
# Cost model for N recipients:
#   before: 2N queries (INSERT + SELECT per user) + 1 UPDATE per subscription
#   after : 1 INSERT ... SELECT, 1 SELECT, then at most 1 UPDATE + 1 DELETE,
#           and the slow part (webpush HTTP calls) runs off the request thread.

# _dispatch_pool runs whole deliveries in the background; _push_pool fans the
# individual webpush() HTTP calls out in parallel. They are separate pools so a
# delivery job waiting on its webpush tasks can never starve itself.
_dispatch_pool = ThreadPoolExecutor(
    max_workers=int(os.getenv('PUSH_DISPATCH_WORKERS', '2')), thread_name_prefix='push-dispatch')
_push_pool = ThreadPoolExecutor(
    max_workers=int(os.getenv('PUSH_WORKERS', '8')), thread_name_prefix='webpush')

_PushResult = namedtuple('_PushResult', 'sub_id user_id ok status error')


def _create_notifications_bulk(user_ids, title, body, society_id=None, url=None):
    """Persist one in-app notification row per user in a single statement.

    society_id falls back to each user's own users.society_id when not given,
    mirroring what _create_notification does for a single user.
    """
    db._execute(
        """INSERT INTO notifications (user_id, society_id, title, body, url, notification_type, read, created_at)
           SELECT u.id, COALESCE(%s, u.society_id), %s, %s, %s, 'push', FALSE, NOW()
           FROM users u
           WHERE u.id = ANY(%s)""",
        (society_id, title, body, url or '/dashboard/', list(user_ids)),
    )


def _webpush_one(sub, payload):
    """Deliver to one subscription. Never raises; returns a _PushResult."""
    try:
        webpush(
            subscription_info={
                "endpoint": sub["endpoint"],
                "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]},
            },
            data=payload,
            vapid_private_key=VAPID_PRIVATE_KEY,
            vapid_claims={'sub': f'mailto:{VAPID_CLAIM_EMAIL}'},
            timeout=WEBPUSH_TIMEOUT,
        )
        return _PushResult(sub["id"], sub["user_id"], True, None, None)
    except WebPushException as e:
        resp = getattr(e, 'response', None)
        status = getattr(resp, 'status_code', None)
        logger.error(f"WebPush error for user {sub['user_id']} sub {sub['id']}: {e}")
        if resp is not None:
            logger.error(f"Push service responded {status}: {(getattr(resp, 'text', '') or '')[:200]}")
        return _PushResult(sub["id"], sub["user_id"], False, status, str(e))
    except Exception as e:  # noqa: BLE001
        logger.error(f"Push notification error for user {sub['user_id']} sub {sub['id']}: {e}")
        return _PushResult(sub["id"], sub["user_id"], False, None, str(e))


def _deliver_push(user_ids, title, body, url=None, icon=None, society_id=None, actor_id=None):
    """Browser-push half of a bulk send. Returns (users_reached, users_not_reached)."""
    user_ids = list(user_ids)
    subs = db._execute(
        "SELECT id, user_id, endpoint, p256dh, auth FROM push_subscriptions WHERE user_id = ANY(%s)",
        (user_ids,), fetch_all=True,
    ) or []
    if not subs:
        logger.info(f"Bulk push: none of {len(user_ids)} target users has a push subscription.")
        return 0, len(user_ids)

    payload = json.dumps({
        'title': title,
        'body': body,
        'icon': icon or '/static/assets/EH_logo.png',
        'url': url or '/dashboard/',
    })
    results = list(_push_pool.map(lambda sub: _webpush_one(sub, payload), subs))

    # 404/410 = subscription expired (purged below, routine). Anything else is a real failure.
    failures = [r for r in results if not r.ok and r.status not in (404, 410)]
    if failures:
        _report_problem(
            f"Push delivery failed on {len(failures)} of {len(results)} device(s). "
            "In-app notifications were still saved.",
            society_id=society_id, actor_id=actor_id,
        )

    ok_ids = [r.sub_id for r in results if r.ok]
    dead_ids = [r.sub_id for r in results if not r.ok and r.status in (404, 410)]
    try:
        if ok_ids:
            db._execute("UPDATE push_subscriptions SET last_used_at = NOW() WHERE id = ANY(%s)", (ok_ids,))
        if dead_ids:
            db._execute("DELETE FROM push_subscriptions WHERE id = ANY(%s)", (dead_ids,))
    except Exception as e:  # noqa: BLE001
        logger.error(f"Bulk push bookkeeping error: {e}")

    reached = {r.user_id for r in results if r.ok}
    return len(reached), len(user_ids) - len(reached)


def _deliver_push_safe(*args, **kwargs):
    try:
        return _deliver_push(*args, **kwargs)
    except Exception:  # noqa: BLE001
        logger.exception("background bulk push failed")
        _report_problem(
            "Push delivery failed unexpectedly. In-app notifications were still saved.",
            society_id=kwargs.get("society_id"), actor_id=kwargs.get("actor_id"),
        )
        return 0, 0


def send_bulk_push(user_ids, title, body, url=None, society_id=None, background=True):
    """Send the same notification to a list of user_ids. Never raises.

    The in-app notification rows are written synchronously in ONE statement, so
    the dashboard inbox/toast is up to date as soon as this returns. Browser
    push (VAPID) is delivered in a background thread pool when background=True
    (default); the returned (sent, failed) then means (queued, 0) rather than a
    delivery result. Pass background=False to wait and get real delivery counts.
    """
    ids = list(dict.fromkeys(u for u in (user_ids or []) if u))
    if not ids:
        return 0, 0
    actor_id = _current_actor_id()  # captured now: background threads have no request

    try:
        _create_notifications_bulk(ids, title, body, society_id=society_id, url=url)
    except Exception as e:  # noqa: BLE001
        logger.error(f"send_bulk_push: in-app insert failed for {len(ids)} users: {e}")
        _report_problem(
            f"In-app notifications could not be saved for {len(ids)} user(s).",
            society_id=society_id, actor_id=actor_id,
        )

    if not VAPID_PRIVATE_KEY or not VAPID_PUBLIC_KEY:
        logger.warning("Push notifications disabled: VAPID keys not configured. In-app notifications still recorded.")
        return 0, len(ids)

    if background:
        _dispatch_pool.submit(
            _deliver_push_safe, ids, title, body, url=url, society_id=society_id, actor_id=actor_id)
        return len(ids), 0
    return _deliver_push_safe(ids, title, body, url=url, society_id=society_id, actor_id=actor_id)


_LINKED_ROLE = {"VND": "vendor", "SEC": "security"}
# concerns_assigns roles whose entity_id already IS users.id (admin, supervisor and staff logins have no table of their own)
_USER_ENTITY_ROLES = ("ADM", "SPV", "STF")


def _resolve_linked_users(society_id, pairs):
    """Translate (role_name, linked_id) pairs to users.id with ONE query.

    `pairs` holds role names as stored in users.role ('vendor' | 'security').
    Returns {(role_name, str(linked_id)): users.id}; unresolved pairs are absent.
    """
    pairs = {(r, e) for r, e in pairs if r and e is not None}
    if not pairs:
        return {}
    try:
        rows = db._execute(
            "SELECT id, role, linked_id FROM users "
            "WHERE society_id = %s AND (linked_id, role) IN %s",
            (society_id, tuple((e, r) for r, e in pairs)),
            fetch_all=True,
        ) or []
    except Exception as e:  # noqa: BLE001
        logger.error(f"_resolve_linked_users error: {e}")
        return {}
    return {(r["role"], str(r["linked_id"])): r["id"] for r in rows}


def notify_poll_created(society_id, poll_title):
    """Notify all apartment owners in the society when a new poll is created."""
    notify_kpi_update(society_id, "polls")
    targets = get_notification_targets(society_id, roles=["apartment"])
    if not targets:
        return 0, 0
    body = f"New poll: {poll_title}"
    return send_bulk_push(targets, "📊 New Poll", body, url="/dashboard/polls", society_id=society_id)


def notify_poll_results_declared(society_id, poll_title):
    """Notify all apartment owners in the society when poll results are declared."""
    notify_kpi_update(society_id, "polls")
    targets = get_notification_targets(society_id, roles=["apartment"])
    if not targets:
        return 0, 0
    body = f"Results are in for: {poll_title}"
    return send_bulk_push(targets, "📊 Poll Results Declared", body, url="/dashboard/polls", society_id=society_id)


def notify_poll_closed(society_id, poll_title):
    """Notify apartment owners when voting closes for a poll."""
    notify_kpi_update(society_id, "polls")
    targets = get_notification_targets(society_id, roles=["apartment"])
    if not targets:
        return 0, 0
    body = f"Voting has closed for: {poll_title}"
    return send_bulk_push(targets, "📊 Poll Closed", body, url="/dashboard/polls", society_id=society_id)


def notify_event_created(society_id, event_title, open_to="all", event_date=None):
    """
    Push a new-event alert to everyone matching open_to.
    open_to: 'all' | 'resident_only' | 'resident_and_staff'
    """
    notify_kpi_update(society_id, "events")
    role_map = {
        "resident_only": ["apartment"],
        "resident_and_staff": ["apartment", "staff", "supervisor", "accountant", "auditor", "ca", "adviser", "security"],
        "all": ["apartment", "vendor", "security", "staff", "supervisor", "accountant", "auditor", "ca", "adviser"],
    }
    roles = role_map.get(open_to, ["apartment"])
    targets = get_notification_targets(society_id, roles=roles)
    targets = get_notification_targets(society_id, roles=roles)
    if not targets:
        return 0, 0
    body = f"New event: {event_title}"
    if event_date:
        body += f" on {event_date}"
    return send_bulk_push(targets, "📅 New Event", body, url="/dashboard/events", society_id=society_id)


def notify_emergency(society_id, raised_by):
    """Alert everyone inside the society: residents, admin, team and guards. Vendors are outsiders and visitors are
    not members, so neither gets it. Returns (recipients, saved); saved is False if nothing reached the inbox."""
    from app.security.service_guard import audit_event
    from app.utils import now_ist

    rows = db._execute(
        "SELECT id FROM users WHERE society_id=%s AND COALESCE(active, TRUE) AND role <> 'vendor' "
        "AND COALESCE(user_type, 'owner') <> 'visitor' AND id IS DISTINCT FROM %s",
        (society_id, raised_by), fetch_all=True,
    ) or []
    ids = [r["id"] for r in rows]
    if not ids:
        return 0, False
    with collect_push_problems() as problems:
        send_bulk_push(ids, "🚨 SECURITY EMERGENCY",
                       f"Emergency alert raised at {now_ist():%H:%M on %d/%m/%Y}. Stay alert and contact security.",
                       url="/dashboard/", society_id=society_id)
    saved = not any(p.startswith("In-app notifications could not be saved") for p in problems)
    try:
        audit_event("security.emergency_alert", "society", society_id,
                    after={"raised_by": raised_by, "recipients": len(ids), "saved": saved})
    except Exception as e:  # noqa: BLE001
        logger.error(f"emergency alert audit failed: {e}")   # never hold up the alert for the audit row
    return len(ids), saved


def notify_concern_created(society_id, apartment_id, concern_type):
    """Notify all admins in the society, plus the apartment owner (if the
    concern wasn't raised by the owner themself, e.g. admin raised it on
    their behalf), when a new concern is raised."""
    notify_kpi_update(society_id, "concerns")
    from database.db_manager import db
    targets = list(get_notification_targets(society_id, roles=["admin"]))
    if apartment_id:
        apt = db._execute(
            "SELECT flat_number FROM apartments WHERE id=%s AND society_id=%s",
            (apartment_id, society_id), fetch_one=True,
        )
        flat_label = f"Flat {apt['flat_number']}" if apt else "A concern"
        owner = db._execute(
            "SELECT id AS user_id FROM users WHERE linked_id=%s AND role='apartment' AND society_id=%s",
            (apartment_id, society_id), fetch_one=True,
        )
        if owner and owner.get("user_id") and owner["user_id"] not in targets:
            targets.append(owner["user_id"])
    else:
        flat_label = "A concern"
    if not targets:
        return 0, 0
    body = f"{flat_label}: {concern_type.replace('_',' ').title()}"
    return send_bulk_push(targets, "🔔 New Concern Raised", body, url="/dashboard/concerns", society_id=society_id)


def notify_concern_assigned(society_id, concern_id, concern_type, assignments):
    """
    Notify each newly-assigned admin/vendor/security entity that a concern
    has been assigned to them.

    `assignments` is a list of (role, entity_id) tuples using the
    concerns_assigns role codes: 'ADM' | 'VND' | 'SEC' | 'SPV' | 'STF'. For 'ADM', 'SPV'
    and 'STF', entity_id is already users.id. For 'VND'/'SEC', entity_id is vendors.id /
    security_staff.id and must be translated to the linked users.id
    (one batched lookup for all of them).
    """
    notify_kpi_update(society_id, "concerns")
    label = concern_type.replace('_', ' ').title() if concern_type else "Concern"
    body = f"A concern ({label}) has been assigned to you"
    assignments = list(assignments or [])
    resolved = _resolve_linked_users(
        society_id,
        [(_LINKED_ROLE[role], eid) for role, eid in assignments if role in _LINKED_ROLE],
    )
    user_ids, unresolved = [], 0
    for role, entity_id in assignments:
        if role in _USER_ENTITY_ROLES:
            user_id = entity_id  # concerns_assigns.entity_id IS users.id for admins
        elif role in _LINKED_ROLE:
            user_id = resolved.get((_LINKED_ROLE[role], str(entity_id)))
        else:
            user_id = None
        if user_id:
            user_ids.append(user_id)
        else:
            unresolved += 1
    sent, failed = send_bulk_push(
        user_ids, "🧰 Concern Assigned", body,
        url="/dashboard/concerns", society_id=society_id,
    )
    return sent, failed + unresolved


def notify_concern_status_change(user_id, concern_type, new_status):
    """Notify the resident who raised a concern when its status changes."""
    if not user_id:
        return False, "No user_id"
    status_label = new_status.replace("_", " ").title()
    title = "✅ Concern Resolved" if new_status == "resolved" else "🔧 Concern Update"
    body = f"Your concern ({concern_type.replace('_',' ').title()}) is now: {status_label}"
    return send_push_notification(user_id, title, body, url="/dashboard/owner-concerns")


def _concern_notify_targets(society_id, apartment_id):
    """Common target set for concern lifecycle events: all admins + the
    apartment owner (if apartment_id is known)."""
    from database.db_manager import db
    targets = list(get_notification_targets(society_id, roles=["admin"]))
    if apartment_id:
        owner = db._execute(
            "SELECT id AS user_id FROM users WHERE linked_id=%s AND role='apartment' AND society_id=%s",
            (apartment_id, society_id), fetch_one=True,
        )
        if owner and owner.get("user_id") and owner["user_id"] not in targets:
            targets.append(owner["user_id"])
    return targets


def notify_concern_bid_saved(society_id, apartment_id, concern_type, vendor_label=None):
    """Vendor saved/updated a bid — notify admin + the concern's creator apartment."""
    notify_kpi_update(society_id, "concerns")
    targets = _concern_notify_targets(society_id, apartment_id)
    if not targets:
        return 0, 0
    label = concern_type.replace('_', ' ').title() if concern_type else "Concern"
    who = f" by {vendor_label}" if vendor_label else ""
    body = f"A bid was submitted{who} for: {label}"
    return send_bulk_push(targets, "💰 Concern Bid Submitted", body, url="/dashboard/concerns", society_id=society_id)


def notify_concern_resolved_by_vendor(society_id, apartment_id, concern_type):
    """Vendor marked their assignment resolved — notify admin + creator apartment."""
    notify_kpi_update(society_id, "concerns")
    targets = _concern_notify_targets(society_id, apartment_id)
    if not targets:
        return 0, 0
    label = concern_type.replace('_', ' ').title() if concern_type else "Concern"
    body = f"A vendor marked the concern as resolved: {label}"
    return send_bulk_push(targets, "✅ Concern Resolved By Vendor", body, url="/dashboard/concerns", society_id=society_id)


def notify_concern_declined(society_id, apartment_id, concern_type, vendor_label=None):
    """Vendor/security declined an invitation — notify admin + creator
    apartment so they know to re-invite someone else (§2.11)."""
    notify_kpi_update(society_id, "concerns")
    targets = _concern_notify_targets(society_id, apartment_id)
    if not targets:
        return 0, 0
    label = concern_type.replace('_', ' ').title() if concern_type else "Concern"
    who = f" by {vendor_label}" if vendor_label else ""
    body = f"An invitation was declined{who} for: {label}. You can re-invite another candidate."
    return send_bulk_push(targets, "🚫 Concern Invitation Declined", body, url="/dashboard/concerns", society_id=society_id)


def notify_concern_accepted(society_id, apartment_id, concern_type, admin_label=None):
    """Admin accepted an assigned concern — notify admin + creator apartment."""
    notify_kpi_update(society_id, "concerns")
    targets = _concern_notify_targets(society_id, apartment_id)
    if not targets:
        return 0, 0
    label = concern_type.replace('_', ' ').title() if concern_type else "Concern"
    who = f" by {admin_label}" if admin_label else ""
    body = f"The assignment was accepted{who} for: {label}"
    return send_bulk_push(targets, "👍 Admin Accepted Concern", body, url="/dashboard/concerns", society_id=society_id)


def notify_concern_declined_by_admin(society_id, apartment_id, concern_type, admin_label=None):
    """Admin declined an assigned concern — notify admin + creator apartment
    so they know to re-assign someone else."""
    notify_kpi_update(society_id, "concerns")
    targets = _concern_notify_targets(society_id, apartment_id)
    if not targets:
        return 0, 0
    label = concern_type.replace('_', ' ').title() if concern_type else "Concern"
    who = f" by {admin_label}" if admin_label else ""
    body = f"The assignment was declined{who} for: {label}. You can assign another candidate."
    return send_bulk_push(targets, "🚫 Admin Declined Concern", body, url="/dashboard/concerns", society_id=society_id)


def notify_concern_resolved_by_admin(society_id, apartment_id, concern_type):
    """Admin marked their assignment resolved — notify admin + creator apartment."""
    notify_kpi_update(society_id, "concerns")
    targets = _concern_notify_targets(society_id, apartment_id)
    if not targets:
        return 0, 0
    label = concern_type.replace('_', ' ').title() if concern_type else "Concern"
    body = f"An admin marked the concern as resolved: {label}"
    return send_bulk_push(targets, "✅ Admin Resolved Concern", body, url="/dashboard/concerns", society_id=society_id)


def notify_concern_resolved_by_security(society_id, apartment_id, concern_type):
    """Security marked their assignment resolved — notify admin + creator apartment."""
    notify_kpi_update(society_id, "concerns")
    targets = _concern_notify_targets(society_id, apartment_id)
    if not targets:
        return 0, 0
    label = concern_type.replace('_', ' ').title() if concern_type else "Concern"
    body = f"Security marked the concern as resolved: {label}"
    return send_bulk_push(targets, "✅ Security Resolved Concern", body, url="/dashboard/concerns", society_id=society_id)


def notify_concern_resolved_by_team(society_id, apartment_id, concern_type, team_label="Staff"):
    """A supervisor or staff member marked their own assignment resolved — notify admin + creator apartment."""
    notify_kpi_update(society_id, "concerns")
    targets = _concern_notify_targets(society_id, apartment_id)
    if not targets:
        return 0, 0
    label = concern_type.replace('_', ' ').title() if concern_type else "Concern"
    body = f"{team_label} marked the concern as resolved: {label}"
    return send_bulk_push(targets, f"✅ {team_label} Resolved Concern", body, url="/dashboard/concerns", society_id=society_id)


def notify_concern_closed(society_id, apartment_id, concern_type, assignments=None):
    """Admin/Owner closed a concern — notify admin, the creator apartment,
    and every assignee. `assignments` is the list of rows returned by
    loaders.get_concern_assignments() (each with role/entity_id)."""
    notify_kpi_update(society_id, "concerns")
    targets = _concern_notify_targets(society_id, apartment_id)
    assignments = list(assignments or [])
    resolved = _resolve_linked_users(
        society_id,
        [(_LINKED_ROLE[a.get("role")], a.get("entity_id"))
         for a in assignments if a.get("role") in _LINKED_ROLE],
    )
    seen = set(targets)
    for a in assignments:
        role, entity_id = a.get("role"), a.get("entity_id")
        if role in _USER_ENTITY_ROLES:
            user_id = entity_id
        elif role in _LINKED_ROLE:
            user_id = resolved.get((_LINKED_ROLE[role], str(entity_id)))
        else:
            user_id = None
        if user_id and user_id not in seen:
            seen.add(user_id)
            targets.append(user_id)
    if not targets:
        return 0, 0
    label = concern_type.replace('_', ' ').title() if concern_type else "Concern"
    body = f"Concern closed: {label}"
    return send_bulk_push(targets, "🔒 Concern Closed", body, url="/dashboard/concerns", society_id=society_id)


def notify_concern_invited(society_id, concern_id, concern_type, assignments):
    """Admin/Owner invited vendors/security to bid — notify the invited entities."""
    notify_kpi_update(society_id, "concerns")
    assignments = list(assignments or [])
    resolved = _resolve_linked_users(
        society_id,
        [(_LINKED_ROLE[role], eid) for role, eid in assignments if role in _LINKED_ROLE],
    )
    targets = [
        resolved[(_LINKED_ROLE[role], str(eid))]
        for role, eid in assignments
        if role in _LINKED_ROLE and (_LINKED_ROLE[role], str(eid)) in resolved
    ]
    if not targets:
        return 0, 0
    label = concern_type.replace('_', ' ').title() if concern_type else "Concern"
    body = f"You've been invited to bid on: {label}"
    return send_bulk_push(targets, "📨 Concern Invitation", body, url="/dashboard/concerns", society_id=society_id)


def notify_concern_invite_bid_saved(society_id, apartment_id, concern_type, vendor_label=None):
    """Vendor submitted a bid on an invite — notify admin + the concern's creator apartment."""
    notify_kpi_update(society_id, "concerns")
    targets = _concern_notify_targets(society_id, apartment_id)
    if not targets:
        return 0, 0
    label = concern_type.replace('_', ' ').title() if concern_type else "Concern"
    who = f" by {vendor_label}" if vendor_label else ""
    body = f"A bid was submitted{who} for: {label}"
    return send_bulk_push(targets, "💰 Concern Bid Submitted", body, url="/dashboard/concerns", society_id=society_id)


def notify_payment_received(user_id, amount, particulars=None):
    """Confirm to the payer that their payment was recorded."""
    if not user_id:
        return False, "No user_id"
    from database.db_manager import db
    row = db._execute("SELECT society_id FROM users WHERE id = %s", (user_id,), fetch_one=True)
    if row:
        notify_kpi_update(row["society_id"], "financials", exclude_user_id=user_id)
    title = "💰 Payment Received"
    body = f"₹{money(amount):,.2f} received" + (f" — {particulars}" if particulars else "")
    return send_push_notification(user_id, title, body, url="/dashboard/owner-cashbook")


def notify_admin_payment_recorded(society_id, amount, particulars=None, exclude_user_id=None):
    """Let admins know a payment was recorded (e.g. by security at the gate)."""
    notify_kpi_update(society_id, "financials")
    targets = get_notification_targets(society_id, roles=["admin", "accountant"], exclude_user_id=exclude_user_id)
    if not targets:
        return 0, 0
    body = f"₹{money(amount):,.2f} recorded" + (f" — {particulars}" if particulars else "")
    return send_bulk_push(targets, "💰 Payment Recorded", body, url="/dashboard", society_id=society_id)


def get_verifier_targets(society_id, officer_only=False, exclude_user_id=None):
    """Who can verify a payment: admins and accountants, or - for a receipt on an office-bearer's own flat - the
    treasurer, secretary and joint secretary currently in office."""
    try:
        from database.db_manager import db
        if officer_only:
            rows = db._execute(
                "SELECT DISTINCT o.user_id AS id FROM committee_offices o JOIN users u ON u.id = o.user_id AND u.active "
                "WHERE o.society_id = :sid AND o.status = 'active' AND o.term_start <= (NOW() AT TIME ZONE 'Asia/Kolkata')::date "
                "AND (o.term_end IS NULL OR o.term_end >= (NOW() AT TIME ZONE 'Asia/Kolkata')::date) "
                "AND o.office_code IN ('treasurer', 'secretary', 'joint_secretary') AND o.user_id IS NOT NULL",
                {"sid": society_id}, fetch_all=True) or []
            ids = [r["id"] for r in rows]
        else:
            ids = get_notification_targets(society_id, roles=["admin", "accountant"])
        return [i for i in ids if i and i != exclude_user_id]
    except Exception as e:  # noqa: BLE001
        logger.error(f"get_verifier_targets error: {e}")
        _report_problem("Could not look up who should verify this payment.", society_id=society_id)
        return []


def notify_cash_handover(society_id, guard_name, shift_label, declared, expected, exclude_user_id=None):
    """A guard has declared the cash in hand for a shift: tell the admins, flagging a mismatch."""
    notify_kpi_update(society_id, "dashboard")
    targets = get_notification_targets(society_id, roles=["admin"], exclude_user_id=exclude_user_id)
    if not targets:
        return 0, 0
    same = money(declared) == money(expected)
    body = (f"{guard_name or 'A guard'} handed over ₹{money(declared):,.2f} for {shift_label}"
            + ("." if same else f" (expected ₹{money(expected):,.2f}) — please check."))
    return send_bulk_push(targets, "💵 Cash hand-over" if same else "⚠️ Cash hand-over differs", body,
                          url="/dashboard", society_id=society_id)


def notify_owner_payment_reported(society_id, flat, amount, mode=None, reference=None, officer_only=False,
                                  exclude_user_id=None):
    """Tell the people who can verify that an owner has reported a payment, so it does not wait unseen.

    Nothing has been received yet: this is a request to verify, not a receipt. For an office-bearer's own flat only
    the treasurer / secretary / joint secretary are told (an ordinary admin could not verify it)."""
    notify_kpi_update(society_id, "dashboard")
    targets = get_verifier_targets(society_id, officer_only=officer_only, exclude_user_id=exclude_user_id)
    if not targets:
        return 0, 0
    how = f" by {str(mode).upper()}" if mode else ""
    ref = f" (ref {reference})" if reference else ""
    body = f"{flat or 'An owner'} reported ₹{money(amount):,.2f}{how}{ref}. Open To Do Tasks to verify it."
    return send_bulk_push(targets, "💰 Payment to verify", body, url="/dashboard", society_id=society_id)


def notify_dues_overdue(user_id, amount):
    """
    Alert a resident that their dues have crossed into overdue status.
    Call this from whatever job/cron generates monthly receivables —
    no such scheduler exists in the current codebase; this is the hook
    to call once one is added (e.g. APScheduler job or Render cron task).
    """
    if not user_id:
        return False, "No user_id"
    title = "⚠️ Dues Overdue"
    body = f"₹{money(amount):,.2f} is now overdue. Please clear it to avoid a failed gate pass."
    return send_push_notification(user_id, title, body, url="/dashboard/owner-receivables")


def notify_bill_issued(user_id, months, total, first_due=None, period_label=None):
    """Tell a resident their new maintenance bill is ready (sent by the nightly billing cron, scripts/run_job.py billing).

    `months` is how many billing months were just raised for their flat, `total` what is still unpaid on them,
    `first_due` the earliest due date and `period_label` the month for a single-month bill ('Dec 2026')."""
    if not user_id:
        return False, "No user_id"
    due = f" Due by {first_due:%d %b %Y}." if hasattr(first_due, "strftime") else ""
    if months == 1:
        title = "🧾 New Maintenance Bill"
        body = f"Your bill{' for ' + period_label if period_label else ''} is ready: ₹{money(total):,.2f}.{due}"
    else:
        title = "🧾 New Maintenance Bills"
        body = f"{months} new bills are ready, ₹{money(total):,.2f} in all.{due}"
    return send_push_notification(user_id, title, body.strip(), url="/dashboard/owner-receivables")


def notify_channel_created(society_id, channel_name, channel_type, apartment_id=None):
    """Notify relevant users when a new alert channel is created.
    School Bus: notify all apartment owners.
    Taxi/Visitor: notify the linked apartment owner only.
    """
    notify_kpi_update(society_id, "channels")
    if channel_type == "school_bus":
        targets = get_notification_targets(society_id, roles=["apartment"])
        if not targets:
            return 0, 0
        body = f"New school bus channel: {channel_name}"
        return send_bulk_push(targets, "🚌 New Bus Channel", body, url="/dashboard/channels", society_id=society_id)
    elif channel_type in ("taxi", "visitor") and apartment_id:
        row = db._execute(
            "SELECT u.id FROM users u JOIN apartments a ON a.id=u.linked_id WHERE a.id=%s AND u.role='apartment'",
            (apartment_id,), fetch_one=True
        )
        if row:
            uid = row["id"]
            title = "🚕 New Taxi Channel" if channel_type == "taxi" else "👤 New Visitor Channel"
            body = f"{channel_name} is now active for your flat."
            return send_push_notification(uid, title, body, url="/dashboard/channels", society_id=society_id)
    return 0, 0