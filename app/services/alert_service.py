# app/services/alert_service.py

import logging

from app.services.push_service import send_push_notification
from database.db_manager import db

logger = logging.getLogger(__name__)


def _publish_alert_event(society_id: int, user_id: int | None, event_type: str, data: dict):
    try:
        from app.services.redis_broker import broker
        payload = {
            "type": event_type,
            "society_id": society_id,
            "user_id": user_id,
            "data": data,
        }
        broker.publish(payload)
    except Exception as exc:  # noqa: BLE001
        logger.debug("SSE publish skipped: %s", exc)


def create_alert_channel(
    society_id: int,
    channel_type: str,
    name: str,
    identifier: str | None = None,
    apartment_id: int | None = None,
    is_recurring: bool = True,
):
    """
    Create a new alert channel (School Bus, Taxi, or Visitor).
    `is_recurring` determines if channel persists across days.

    Taxi/Visitor channels MUST carry an apartment_id: trigger_channel_alert()
    resolves the push-notify target and respond_to_alert() resolves who is
    authorized to approve/deny via apartments.id -> users.linked_id. Without
    it, the resulting alert is orphaned — no push, invisible on the owner's
    Channels page, and rejected by the ownership check even if found.
    Enforced here (not just in the calling UI) so any future caller can't
    silently recreate that bug.
    """
    try:
        channel_type_clean = channel_type.lower().strip()
        if channel_type_clean not in ("school_bus", "taxi", "visitor"):
            return None, f"Invalid channel type: {channel_type}"

        if channel_type_clean in ("taxi", "visitor"):
            if not apartment_id:
                return None, f"{channel_type_clean.title()} channels require a target apartment_id"
            apt_row = db._execute(
                "SELECT id FROM apartments WHERE id = %s AND society_id = %s",
                (apartment_id, society_id), fetch_one=True,
            )
            if not apt_row:
                return None, "Selected apartment does not belong to this society"

        row = db._execute("""
            INSERT INTO alert_channels (society_id, channel_type, name, identifier, apartment_id, is_recurring, active)
            VALUES (%s, %s, %s, %s, %s, %s, TRUE)
            RETURNING id
        """, (society_id, channel_type_clean, name, identifier, apartment_id, is_recurring), fetch_one=True)

        channel_id = row["id"]

        # Auto-subscribe creator apartment if provided
        if apartment_id:
            subscribe_channel(channel_id, apartment_id, society_id)

        return channel_id, "Channel created successfully"
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error creating alert channel: {e}")
        return None, str(e)


def _channel_membership_error(channel_id: int, apartment_id: int, society_id=None):
    """Return (error, channel_row). `error` is None when `apartment_id` may be
    (un)subscribed to `channel_id`, else a user-safe reason.

    Tenant invariant (RWA3 §3.3 rule 2): the channel and the apartment must
    live in the SAME society, and - when the caller supplies the principal's
    society - in THAT society. A foreign-tenant channel and a nonexistent one
    are indistinguishable to the caller, so channel ids cannot be probed.
    Previously a resident could subscribe their flat to another society's
    channel by id alone, which put the flat on that society's alert roster.
    """
    ch = db._execute(
        "SELECT society_id, active FROM alert_channels WHERE id = %s",
        (channel_id,), fetch_one=True)
    apt = db._execute(
        "SELECT society_id FROM apartments WHERE id = %s",
        (apartment_id,), fetch_one=True)
    if not ch or not apt:
        return "Channel not found", None
    if ch["society_id"] != apt["society_id"]:
        return "Channel not found", None
    if society_id is not None and ch["society_id"] != society_id:
        return "Channel not found", None
    return None, ch


def subscribe_channel(channel_id: int, apartment_id: int, society_id: int | None = None):
    """Subscribe an apartment to an alert channel (same-society only).

    Pass `society_id` from the SERVER principal at every user-facing call
    site; it is checked against both the channel and the apartment. Inactive
    channels cannot gain new subscribers. Idempotent: re-subscribing succeeds.
    """
    try:
        bad, ch = _channel_membership_error(channel_id, apartment_id, society_id)
        if bad:
            return False, bad
        if not ch.get("active", True):
            return False, "This channel is no longer active"
        db._execute("""
            INSERT INTO alert_subscriptions (channel_id, apartment_id)
            VALUES (%s, %s)
            ON CONFLICT (channel_id, apartment_id) DO NOTHING
        """, (channel_id, apartment_id))
        return True, "Subscribed successfully"
    except Exception as e:  # noqa: BLE001
        logger.error(f"subscribe_channel error: {e}")
        return False, "Unable to update the subscription"


def unsubscribe_channel(channel_id: int, apartment_id: int, society_id: int | None = None):
    """Unsubscribe an apartment from an alert channel (same-society only)."""
    try:
        bad, _ch = _channel_membership_error(channel_id, apartment_id, society_id)
        if bad:
            return False, bad
        db._execute("""
            DELETE FROM alert_subscriptions
             WHERE channel_id = %s AND apartment_id = %s
        """, (channel_id, apartment_id))
        return True, "Unsubscribed successfully"
    except Exception as e:  # noqa: BLE001
        logger.error(f"unsubscribe_channel error: {e}")
        return False, "Unable to update the subscription"


def list_channels(society_id: int, apartment_id: int | None = None, is_admin: bool = False):
    """
    List alert channels.
    If is_admin=False: Only active channels are shown to apartment owners.
    If is_admin=True: Active and inactive channels are returned.
    """
    try:
        where_clause = "ac.society_id = %s"
        if not is_admin:
            where_clause += " AND ac.active = TRUE"

        apt_id_param = apartment_id or 0

        rows = db._execute(f"""
            SELECT ac.*,
                   a.flat_number as creator_flat,
                   (CASE WHEN sub.id IS NOT NULL THEN TRUE ELSE FALSE END) as is_subscribed,
                   (SELECT COUNT(*) FROM alert_subscriptions s WHERE s.channel_id = ac.id) as subscriber_count,
                   (CASE WHEN ac.active = FALSE THEN TRUE ELSE FALSE END) as is_inactive
              FROM alert_channels ac
              LEFT JOIN apartments a ON a.id = ac.apartment_id
              LEFT JOIN alert_subscriptions sub ON sub.channel_id = ac.id AND sub.apartment_id = %s
             WHERE {where_clause}
             ORDER BY ac.active DESC, ac.created_at DESC
        """, (apt_id_param, society_id), fetch_all=True)
        return rows or []
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error listing alert channels: {e}")
        return []


def trigger_channel_alert(channel_id: int, triggered_by_user_id: int, society_id: int | None = None):
    """
    Trigger a School Bus, Taxi, or Visitor alert.

    Flow per channel_type:
      school_bus:
        - Push notification sent to ALL subscribed owners.
        - State immediately set to 'resolved' (auto-PASS). No owner confirmation needed.
      taxi:
        - Push notification sent to the channel owner.
        - State set to 'pending' (Yellow).
        - Second press while pending escalates to 'calling' (phone dialer).
        - ONLY the owner can approve/deny. Security CANNOT PASS.
      visitor:
        - Push notification sent to the visitor's apartment owner.
        - State set to 'pending' (Yellow).
        - Second press while pending escalates to 'calling'.
        - ONLY the owner can approve/deny. Security CANNOT PASS.

    `society_id`, when provided, scopes the channel lookup to the caller's
    own society — closes a cross-tenant IDOR where a channel_id belonging
    to another society could otherwise be triggered by ID alone.
    """
    try:
        params = [channel_id]
        society_clause = ""
        if society_id is not None:
            society_clause = " AND ac.society_id = %s"
            params.append(society_id)

        channel = db._execute(f"""
            SELECT ac.*, a.flat_number, u.id as owner_user_id, a.mobile as owner_phone
              FROM alert_channels ac
              LEFT JOIN apartments a ON a.id = ac.apartment_id
              LEFT JOIN users u ON u.linked_id = a.id AND u.role = 'apartment' AND COALESCE(u.user_type, 'owner') <> 'visitor'
             WHERE ac.id = %s{society_clause}
             ORDER BY (COALESCE(u.user_type, 'owner') = 'owner') DESC NULLS LAST
        """, tuple(params), fetch_one=True)

        if not channel:
            return False, "Alert channel not found", None

        society_id = channel["society_id"]
        channel_type = channel["channel_type"]
        name = channel["name"]
        identifier = channel["identifier"] or ""

        # Check existing active alert event for this channel
        existing = db._execute("""
            SELECT * FROM alert_events
             WHERE channel_id = %s AND (expires_at IS NULL OR expires_at > NOW())
             ORDER BY triggered_at DESC LIMIT 1
        """, (channel_id,), fetch_one=True)

        # 2nd Press on Yellow (Pending) -> Escalate to Phone Call.
        # Concurrency-safe: a conditional UPDATE (state='pending' → 'calling')
        # with a rowcount check, so two simultaneous presses on a shared gate
        # device can't both fire a duplicate call or double-log the event.
        if existing and existing["state"] == "pending":
            # 2nd Press on Yellow (Pending) -> Escalate to Phone Call.
            # Concurrency-safe: RETURNING yields a matched row iff THIS update
            # won the race (the db._execute driver layer exposes no cur.rowcount,
            # so a non-RETURNING UPDATE returns None and can't be tested).
            won = db._execute(
                "UPDATE alert_events SET state = 'calling' "
                " WHERE id = %s AND state = 'pending' RETURNING id",
                (existing["id"],), fetch_one=True,
            )
            if won:
                _publish_alert_event(society_id, channel.get("owner_user_id"), "channel_alert", {
                    "action": "call",
                    "state": "calling",
                    "alert_event_id": existing["id"],
                    "channel_id": channel_id,
                    "channel_type": channel_type,
                    "name": name,
                })
                return True, "Calling owner for verbal confirmation", {
                    "action": "call",
                    "phone": channel.get("owner_phone"),
                    "state": "calling",
                    "alert_event_id": existing["id"],
                }
            # Lost the race — re-fetch to see who won.
            cur = db._execute(
                "SELECT * FROM alert_events WHERE id = %s",
                (existing["id"],), fetch_one=True,
            )
            if cur and cur["state"] == "calling":
                return True, "Already escalated — call in progress", {
                    "action": "noop",
                    "state": "calling",
                    "alert_event_id": existing["id"],
                }

        # A third press while already 'calling' is a no-op (avoids duplicate
        # calls). Resolved school-bus events are still re-triggerable via the
        # "Re-notify" KPI; everything else already-active just returns.
        if existing and existing["state"] in ("calling",):
            return True, "Already escalated — call in progress", {
                "action": "noop",
                "state": existing["state"],
                "alert_event_id": existing["id"],
            }

        # --- School Bus: push to all subscribers + auto-resolve ---
        if channel_type == "school_bus":
            sub_users = db._execute("""
                SELECT DISTINCT u.id
                  FROM alert_subscriptions sub
                  JOIN users u ON u.linked_id = sub.apartment_id AND u.role = 'apartment'
                 WHERE sub.channel_id = %s
            """, (channel_id,), fetch_all=True)
            title = f"🚌 School Bus Arrived: {name}"
            body = f"School Bus {name} ({identifier}) is at the gate."
            for u in (sub_users or []):
                ok, msg = send_push_notification(u["id"], title, body, society_id=society_id)
                if not ok:
                    logger.warning(f"School Bus push failed for user {u['id']}: {msg}")

            event_row = db._execute("""
                INSERT INTO alert_events (society_id, channel_id, state, triggered_by, triggered_at, expires_at)
                VALUES (%s, %s, 'resolved', %s, NOW(), NOW() + INTERVAL '30 minutes')
                RETURNING id
            """, (society_id, channel_id, triggered_by_user_id), fetch_one=True)

            _publish_alert_event(society_id, None, "channel_alert", {
                "action": "resolved",
                "state": "resolved",
                "event_id": event_row["id"],
                "channel_id": channel_id,
                "channel_type": channel_type,
                "name": name,
            })

            return True, "School Bus notified: subscribers alerted (auto-PASS)", {
                "state": "resolved",
                "event_id": event_row["id"],
            }

        # --- Taxi / Visitor: push to owner + pending ---
        if channel.get("owner_user_id"):
            title = f"🚖 {name} at Gate" if channel_type == "taxi" else f"👤 Visitor: {name}"
            body = (
                f"{name} ({identifier}) for Flat {channel.get('flat_number', '')} is at the gate. "
                "Tap to Approve or Deny."
            )
            ok, msg = send_push_notification(channel["owner_user_id"], title, body, society_id=society_id)
            if not ok:
                logger.warning(f"Channel push failed for user {channel['owner_user_id']}: {msg}")

        # Expiry is computed by the database, on the same clock the `expires_at > NOW()` checks use. The Python clock can
        # sit in another timezone than the session, which made a fresh alert look hours old on arrival.
        event_row = db._execute("""
            INSERT INTO alert_events (society_id, channel_id, state, triggered_by, triggered_at, expires_at)
            VALUES (%s, %s, 'pending', %s, NOW(), NOW() + INTERVAL '30 minutes')
            RETURNING id
        """, (society_id, channel_id, triggered_by_user_id), fetch_one=True)

        _publish_alert_event(society_id, channel.get("owner_user_id"), "channel_alert", {
            "action": "pending",
            "state": "pending",
            "event_id": event_row["id"],
            "channel_id": channel_id,
            "channel_type": channel_type,
            "name": name,
        })

        return True, "Entry IN initiated: Pending owner approval (Yellow)", {
            "state": "pending",
            "event_id": event_row["id"],
        }
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error triggering channel alert: {e}")
        return False, str(e), None


def respond_to_alert(alert_event_id: int, owner_user_id: int, action: str):
    """
    Owner responds to a Taxi or Visitor alert:
      action = 'approve' -> State set to 'resolved' (Green / PASS)
      action = 'deny'    -> State set to 'denied' (Red / Denied)

    SECURITY: Security staff CANNOT call this function to PASS or DENY.
    This function is restricted to apartment-owner users only.
    """
    try:
        if action not in ("approve", "deny"):
            return False, f"Invalid action: {action}"

        new_state = "resolved" if action == "approve" else "denied"

        event = db._execute("""
            SELECT ae.*, ac.is_recurring, ac.id as channel_id
              FROM alert_events ae
              LEFT JOIN alert_channels ac ON ac.id = ae.channel_id
             WHERE ae.id = %s
        """, (alert_event_id,), fetch_one=True)

        if not event:
            return False, "Alert event not found"

        # Verify caller is the owner of this alert's apartment.
        #
        # Channel-based alerts (taxi / school bus) resolve ownership via
        # alert_channels.apartment_id. Visitor-only alerts — the common
        # case, since every trigger_visitor_alert() call site omits
        # channel_id — have channel_id IS NULL, so the old channel-only
        # lookup returned no row, `channel` was falsy, and the ownership
        # check silently no-op'd: any apartment owner could approve/deny
        # any other apartment's visitor alert. Fall back to resolving
        # ownership via visitors.apartment_id when channel_id is absent.
        #
        # The flat has several `apartment` logins (owner, family, tenant, visitor) that all share linked_id, so the
        # caller is checked directly: an apartment login of THIS society linked to THIS flat. (Joining users and
        # comparing with one fetched row picked an arbitrary login of the flat and could refuse its real owner.)
        # No resolvable flat means no one can prove ownership, so the response is refused rather than let through.
        if event.get("channel_id"):
            record = db._execute(
                "SELECT apartment_id FROM alert_channels WHERE id = %s",
                (event["channel_id"],), fetch_one=True)
        elif event.get("visitor_id"):
            record = db._execute(
                "SELECT apartment_id FROM visitors WHERE id = %s",
                (event["visitor_id"],), fetch_one=True)
        else:
            record = None

        flat_id = (record or {}).get("apartment_id")
        if not flat_id:
            return False, "This alert is not linked to a flat, so it cannot be answered here"
        caller = db._execute("""
            SELECT 1 AS ok FROM users
             WHERE id = %s AND role = 'apartment' AND linked_id = %s AND society_id = %s
               AND COALESCE(user_type, 'owner') <> 'visitor'
        """, (owner_user_id, flat_id, event["society_id"]), fetch_one=True)
        if not caller:
            return False, "Only the apartment owner can respond to this alert"

        # An answer is final, and an alert that has run out of time can no longer let anyone in. The UPDATE itself
        # carries both conditions so two quick taps cannot both win; the audit row records who moved it and from what.
        won = db._execute("""
            UPDATE alert_events
               SET state = %s
             WHERE id = %s
               AND state IN ('idle', 'pending', 'arrived', 'calling')
               AND (expires_at IS NULL OR expires_at > NOW())
            RETURNING id
        """, (new_state, alert_event_id), fetch_one=True)
        if not won:
            now_state = event.get("state")
            if now_state in ("resolved", "denied", "expired"):
                return False, f"This alert was already answered ({now_state.upper()}) and cannot be changed."
            return False, "This alert has expired. Ask the gate to raise it again."
        db._execute("""
            INSERT INTO channel_event_transitions (event_id, society_id, from_state, to_state, actor_id, permission_used, comment)
            VALUES (%s, %s, %s, %s, %s, 'channel.respond', %s)
        """, (alert_event_id, event["society_id"], event.get("state"), new_state, owner_user_id, f"owner chose to {action}"))

        _publish_alert_event(event["society_id"], owner_user_id, "alert_response", {
            "action": action,
            "state": new_state,
            "alert_event_id": alert_event_id,
            "channel_id": event.get("channel_id"),
            "visitor_id": event.get("visitor_id"),
        })

        # For visitor-linked alerts, also update the visitor's status so the
        # database stays consistent. Without this, the alert shows resolved
        # but visitors.status remains 'pending'.
        if event.get("visitor_id"):
            visitor_status = "entered" if action == "approve" else "denied"
            db._execute("""
                UPDATE visitors
                   SET status = %s,
                       approved_by = %s,
                       entered_at = CASE WHEN %s = 'approve' THEN NOW() ELSE entered_at END
                 WHERE id = %s
            """, (visitor_status, owner_user_id, action, event["visitor_id"]))

        if event.get("channel_id") and event.get("is_recurring") is False:
            db._execute("UPDATE alert_channels SET active = FALSE WHERE id = %s", (event["channel_id"],))

        return True, f"Alert response recorded: {new_state.upper()}"
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error responding to alert: {e}")
        return False, str(e)


def create_walk_in_visitor(society_id: int, name: str, mobile: str, purpose: str,
                           apartment_id: int | None = None, vehicle_number: str | None = None,
                           photo: str | None = None, security_user_id: int | None = None):
    """
    Create a walk-in visitor record from the security portal.
    Security fills visitor details, then triggers notification to owner.
    """
    try:
        row = db._execute("""
            INSERT INTO visitors (society_id, apartment_id, name, mobile, purpose,
                                  vehicle_number, visit_date, status, security_user_id, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, CURRENT_DATE, 'pending', %s, NOW())
            RETURNING id
        """, (society_id, apartment_id, name, mobile, purpose, vehicle_number, security_user_id),
           fetch_one=True)

        visitor_id = row["id"]
        try:                                                    # DPDP: log that the gate notice applied to this visit
            from app.services import dpdp_service
            dpdp_service.record_visitor_notice(society_id, visitor_id, security_user_id)
        except Exception:
            logger.exception("visitor notice logging failed")
        return visitor_id, "Walk-in visitor created"
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error creating walk-in visitor: {e}")
        return None, str(e)


def trigger_visitor_alert(visitor_id: int, triggered_by_user_id: int, channel_id: int | None = None, society_id: int | None = None):
    """
    Trigger a visitor alert (for both presumed and walk-in visitors).
    Sends push to owner, sets state to 'pending'.
    Second press escalates to 'calling'.

    `society_id`, when provided, scopes the visitor lookup to the caller's
    own society — closes a cross-tenant IDOR where a visitor_id belonging
    to another society could otherwise be alerted by ID alone.
    """
    try:
        params = [visitor_id]
        society_clause = ""
        if society_id is not None:
            society_clause = " AND v.society_id = %s"
            params.append(society_id)

        visitor = db._execute(f"""
            SELECT v.*, a.flat_number, u.id as owner_user_id, a.mobile as owner_phone
              FROM visitors v
              LEFT JOIN apartments a ON a.id = v.apartment_id
              LEFT JOIN users u ON u.linked_id = a.id AND u.role = 'apartment' AND COALESCE(u.user_type, 'owner') <> 'visitor'
             WHERE v.id = %s{society_clause}
             ORDER BY (COALESCE(u.user_type, 'owner') = 'owner') DESC NULLS LAST
        """, tuple(params), fetch_one=True)

        if not visitor:
            return False, "Visitor not found", None

        society_id = visitor["society_id"]
        name = visitor["name"]

        # Check existing active alert event for this visitor
        existing = db._execute("""
            SELECT * FROM alert_events
             WHERE visitor_id = %s AND (expires_at IS NULL OR expires_at > NOW())
             ORDER BY triggered_at DESC LIMIT 1
        """, (visitor_id,), fetch_one=True)

        # 2nd Press on Yellow (Pending) -> Escalate to Phone Call.
        # Concurrency-safe: conditional UPDATE with rowcount check so two
        # simultaneous scans/presses can't both fire a duplicate call.
        if existing and existing["state"] == "pending":
            # 2nd Press on Yellow (Pending) -> Escalate to Phone Call.
            # Concurrency-safe via RETURNING (driver exposes no cur.rowcount).
            won = db._execute(
                "UPDATE alert_events SET state = 'calling' "
                " WHERE id = %s AND state = 'pending' RETURNING id",
                (existing["id"],), fetch_one=True,
            )
            if won:
                _publish_alert_event(society_id, visitor.get("owner_user_id"), "visitor_alert", {
                    "action": "call",
                    "state": "calling",
                    "alert_event_id": existing["id"],
                    "visitor_id": visitor_id,
                    "visitor_name": name,
                    "flat_number": visitor.get("flat_number", ""),
                })
                return True, "Calling owner for verbal confirmation", {
                    "action": "call",
                    "phone": visitor.get("owner_phone"),
                    "state": "calling",
                    "alert_event_id": existing["id"],
                }
            cur = db._execute(
                "SELECT * FROM alert_events WHERE id = %s",
                (existing["id"],), fetch_one=True,
            )
            if cur and cur["state"] == "calling":
                return True, "Already escalated — call in progress", {
                    "action": "noop",
                    "state": "calling",
                    "alert_event_id": existing["id"],
                }

        # A third press while already 'calling' is a no-op.
        if existing and existing["state"] == "calling":
            return True, "Already escalated — call in progress", {
                "action": "noop",
                "state": "calling",
                "alert_event_id": existing["id"],
            }

        # First press: pending
        event_row = db._execute("""
            INSERT INTO alert_events (society_id, channel_id, visitor_id, state, triggered_by, triggered_at, expires_at)
            VALUES (%s, %s, %s, 'pending', %s, NOW(), NOW() + INTERVAL '30 minutes')
            RETURNING id
        """, (society_id, channel_id, visitor_id, triggered_by_user_id), fetch_one=True)

        if visitor.get("owner_user_id"):
            title = f"👤 Visitor Arrived: {name}"
            body = f"Visitor {name} is at the gate for Flat {visitor.get('flat_number', '')}. Tap to Approve or Deny."
            ok, msg = send_push_notification(visitor["owner_user_id"], title, body, society_id=society_id)
            if not ok:
                logger.warning(f"Visitor push failed for user {visitor['owner_user_id']}: {msg}")

        _publish_alert_event(society_id, visitor.get("owner_user_id"), "visitor_alert", {
            "action": "pending",
            "state": "pending",
            "event_id": event_row["id"],
            "visitor_id": visitor_id,
            "visitor_name": name,
            "flat_number": visitor.get("flat_number", ""),
        })

        return True, "Visitor alert sent: Pending owner approval (Yellow)", {
            "state": "pending",
            "event_id": event_row["id"],
        }
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error triggering visitor alert: {e}")
        return False, str(e), None


def respond_to_visitor_alert(visitor_id: int, owner_user_id: int, action: str):
    """
    Owner responds to a visitor alert:
      action = 'approve' -> visitor.status = 'entered', alert state = 'resolved'
      action = 'deny'    -> visitor.status = 'denied', alert state = 'denied'

    SECURITY: Security staff CANNOT call this function.
    """
    try:
        if action not in ("approve", "deny"):
            return False, f"Invalid action: {action}"

        new_state = "resolved" if action == "approve" else "denied"
        visitor_status = "entered" if action == "approve" else "denied"

        visitor = db._execute("""
            SELECT v.*, a.id as apartment_id
              FROM visitors v
              LEFT JOIN apartments a ON a.id = v.apartment_id
             WHERE v.id = %s
        """, (visitor_id,), fetch_one=True)

        if not visitor:
            return False, "Visitor not found"

        # Verify caller is the owner of this visitor's apartment
        owner_check = db._execute("""
            SELECT u.id as owner_user_id
              FROM users u
             WHERE u.linked_id = %s AND u.role = 'apartment'
        """, (visitor["apartment_id"],), fetch_one=True)

        if owner_check and owner_check.get("owner_user_id") != owner_user_id:
            return False, "Only the apartment owner can respond to this visitor alert"

        # Admit ONLY if the visitor is still awaiting confirmation. Conditional
        # update with RETURNING so two co-owners (e.g. spouse + owner) both
        # tapping the push get: first-click-wins admit, second click gets a
        # friendly "already admitted" signal instead of a silent double-write.
        # (db._execute exposes no cur.rowcount, so RETURNING is the win detector.)
        allowed_now = ("pending", "approved")
        won = db._execute(
            "UPDATE visitors SET status = %s, approved_by = %s, entered_at = NOW() "
            " WHERE id = %s AND status = ANY(%s) RETURNING id",
            (visitor_status, owner_user_id, visitor_id, list(allowed_now)),
            fetch_one=True,
        )

        if not won:
            # Another owner / the gate already moved the visitor on. A deny after the visitor is in must not claim success.
            cur = db._execute("SELECT status FROM visitors WHERE id = %s",
                              (visitor_id,), fetch_one=True)
            if action == "approve" and cur and cur["status"] == "entered":
                return True, "Visitor already admitted by another owner"
            return False, "Visitor no longer pending confirmation"

        # Update the alert event state (first click wins — only transitions an
        # in-flight pending/calling event so a lost admission race can't leave a
        # stale 'pending' alert for an already-entered visitor).
        db._execute(
            "UPDATE alert_events SET state = %s "
            " WHERE visitor_id = %s AND (expires_at IS NULL OR expires_at > NOW()) "
            "   AND state IN ('pending','calling')",
            (new_state, visitor_id),
        )

        _publish_alert_event(visitor["society_id"], owner_user_id, "visitor_response", {
            "action": action,
            "state": new_state,
            "visitor_id": visitor_id,
            "visitor_status": visitor_status,
        })

        return True, f"Visitor alert response recorded: {new_state.upper()}"
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error responding to visitor alert: {e}")
        return False, str(e)


def get_active_alerts(society_id: int):
    """
    Fetch all active alerts for gate security and dashboard KPI cards.
    """
    try:
        channel_alerts = db._execute("""
            SELECT ae.id as alert_event_id, ae.state, ae.triggered_at,
                   ac.id as channel_id, ac.channel_type, ac.name, ac.identifier, ac.is_recurring, ac.active as channel_active,
                   a.flat_number, a.mobile as owner_phone, a.owner_name as owner_name
              FROM alert_events ae
              JOIN alert_channels ac ON ac.id = ae.channel_id
              LEFT JOIN apartments a ON a.id = ac.apartment_id
             WHERE ae.society_id = %s AND (ae.expires_at IS NULL OR ae.expires_at > NOW())
             ORDER BY ae.triggered_at DESC
        """, (society_id,), fetch_all=True)

        formatted = []
        for ca in (channel_alerts or []):
            ctype = ca["channel_type"]
            state = ca["state"]
            color = "yellow"
            if state in ("approved", "entered", "resolved", "arrived"):
                color = "green"
            elif state == "denied":
                color = "red"
            elif state == "calling":
                color = "orange"
            elif state == "pending":
                color = "yellow"

            formatted.append({
                "type": ctype,
                "id": ca["channel_id"],
                "alert_event_id": ca["alert_event_id"],
                "title": f"{'🚌' if ctype == 'school_bus' else '🚖'} {ca['name']}",
                "identifier": ca["identifier"] or "",
                "flat_number": ca.get("flat_number") or "",
                "owner_phone": ca.get("owner_phone") or "",
                "owner_name": ca.get("owner_name") or "",
                "is_recurring": ca.get("is_recurring"),
                "channel_active": ca.get("channel_active"),
                "state": state,
                "color": color,
                "triggered_at": str(ca["triggered_at"]),
            })

        # Visitors
        visitor_alerts = db._execute("""
            SELECT v.id as visitor_id, v.name as visitor_name, v.purpose, v.status as visitor_status,
                   a.flat_number, a.mobile as owner_phone, a.owner_name as owner_name,
                   ae.id as alert_event_id, ae.state, ae.triggered_at
              FROM visitors v
              LEFT JOIN alert_events ae ON ae.visitor_id = v.id AND (ae.expires_at IS NULL OR ae.expires_at > NOW())
              LEFT JOIN apartments a ON a.id = v.apartment_id
             WHERE v.society_id = %s
               AND CURRENT_DATE BETWEEN v.visit_date AND COALESCE(v.valid_until, v.visit_date)
             ORDER BY v.created_at DESC
        """, (society_id,), fetch_all=True)

        for va in (visitor_alerts or []):
            status = va["visitor_status"]
            state = va.get("state") or status
            color = "yellow"
            if status in ("entered", "approved") or state in ("approved", "resolved"):
                color = "green"
            elif status == "denied" or state == "denied":
                color = "red"
            elif state == "calling":
                color = "orange"
            elif status == "pending" or state == "pending":
                color = "yellow"

            formatted.append({
                "type": "visitor",
                "id": va["visitor_id"],
                "alert_event_id": va.get("alert_event_id"),
                "title": f"👤 Visitor: {va['visitor_name']}",
                "identifier": va.get("purpose") or "",
                "flat_number": va.get("flat_number") or "",
                "owner_phone": va.get("owner_phone") or "",
                "owner_name": va.get("owner_name") or "",
                "state": state,
                "color": color,
                "triggered_at": str(va.get("triggered_at") or ""),
            })

        return formatted
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error fetching active alerts: {e}")
        return []


def get_presumed_visitors(society_id: int):
    """
    Fetch presumed visitors (status='pending') for the current day.
    These are visitors from the visitors table that have not yet been processed.
    """
    try:
        rows = db._execute("""
            SELECT v.id as visitor_id, v.name, v.mobile, v.purpose, v.vehicle_number,
                   v.visit_date, v.visit_time_from, v.visit_time_to, v.status,
                   v.source,
                   a.flat_number, a.mobile as owner_phone, a.owner_name as owner_name
              FROM visitors v
              LEFT JOIN apartments a ON a.id = v.apartment_id
             WHERE v.society_id = %s
               AND v.visit_date = CURRENT_DATE
               AND v.status = 'pending'
               AND NOT EXISTS (
                   SELECT 1 FROM alert_events ae
                    WHERE ae.visitor_id = v.id
                      AND (ae.expires_at IS NULL OR ae.expires_at > NOW())
               )
             ORDER BY v.created_at DESC
        """, (society_id,), fetch_all=True)
        return rows or []
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error fetching presumed visitors: {e}")
        return []


def get_pending_owner_alerts(society_id: int, apartment_id: int):
    """
    Fetch pending alerts for a specific apartment owner.
    Returns channel alerts + visitor alerts that need owner action.
    """
    try:
        alerts = db._execute("""
            SELECT ae.id as alert_event_id, ae.state, ae.triggered_at,
                   ac.id as channel_id, ac.channel_type, ac.name, ac.identifier,
                   a.flat_number
              FROM alert_events ae
              JOIN alert_channels ac ON ac.id = ae.channel_id
              LEFT JOIN apartments a ON a.id = ac.apartment_id
             WHERE ae.society_id = %s
               AND a.id = %s
               AND ae.state IN ('pending', 'calling')
               AND (ae.expires_at IS NULL OR ae.expires_at > NOW())
             ORDER BY ae.triggered_at DESC
        """, (society_id, apartment_id), fetch_all=True)

        visitor_alerts = db._execute("""
            SELECT v.id as visitor_id, v.name as visitor_name, v.purpose,
                   ae.id as alert_event_id, ae.state, ae.triggered_at
              FROM visitors v
              LEFT JOIN alert_events ae ON ae.visitor_id = v.id AND (ae.expires_at IS NULL OR ae.expires_at > NOW())
             WHERE v.society_id = %s
               AND v.apartment_id = %s
               AND v.status = 'pending'
               AND v.visit_date = CURRENT_DATE
             ORDER BY v.created_at DESC
        """, (society_id, apartment_id), fetch_all=True)

        return {
            "channel_alerts": alerts or [],
            "visitor_alerts": visitor_alerts or [],
        }
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error fetching pending owner alerts: {e}")
        return {"channel_alerts": [], "visitor_alerts": []}


def get_channel_subscribers_with_profile(channel_id: int):
    """
    Fetch subscribers for a channel along with their user profile details and arrival status.
    """
    try:
        rows = db._execute("""
            SELECT sub.id as subscription_id,
                   a.id as apartment_id, a.flat_number, a.block,
                   a.id as user_id, a.owner_name as owner_name, a.mobile as phone, u.email,
                   COALESCE(ae.state, 'pending') as arrival_status
              FROM alert_subscriptions sub
              JOIN apartments a ON a.id = sub.apartment_id
              LEFT JOIN users u ON u.id = (
                  SELECT id FROM users
                   WHERE linked_id = a.id AND role = 'apartment' AND society_id = a.society_id
                     AND COALESCE(user_type, 'owner') <> 'visitor'
                   ORDER BY (COALESCE(user_type, 'owner') = 'owner') DESC, id
                   LIMIT 1
              )
              LEFT JOIN alert_events ae ON ae.id = (
                  SELECT id FROM alert_events
                   WHERE channel_id = sub.channel_id
                     AND (expires_at IS NULL OR expires_at > NOW())
                   ORDER BY triggered_at DESC
                   LIMIT 1
              )
             WHERE sub.channel_id = %s
             ORDER BY a.flat_number ASC
        """, (channel_id,), fetch_all=True)

        subscribers = []
        for r in (rows or []):
            st = (r.get("arrival_status") or "pending").lower()
            if st in ("approved", "entered", "resolved", "arrived"):
                border_color = "#22c55e"
                status_label = "APPROVED / ARRIVED"
            elif st == "denied":
                border_color = "#ef4444"
                status_label = "DENIED"
            else:
                border_color = "#eab308"
                status_label = "PENDING"

            subscribers.append({
                "subscription_id": r["subscription_id"],
                "apartment_id": r["apartment_id"],
                "flat_number": r.get("flat_number", "N/A"),
                "block": r.get("block", ""),
                "owner_name": r.get("owner_name") or "Apartment Owner",
                "phone": r.get("phone") or "N/A",
                "email": r.get("email") or "N/A",
                "status": st,
                "status_label": status_label,
                "border_color": border_color,
            })
        return subscribers
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error fetching channel subscribers: {e}")
        return []


def get_channel_subscribers(channel_id: int, society_id: int | None = None):
    """
    Alias wrapper around get_channel_subscribers_with_profile.

    `society_id`, when provided, scopes the channel lookup to the caller's
    own society — closes a cross-tenant IDOR where a channel_id belonging
    to another society could otherwise have its subscriber roster (names,
    phone, email, flat) viewed by ID alone.
    """
    try:
        params = [channel_id]
        society_clause = ""
        if society_id is not None:
            society_clause = " AND society_id = %s"
            params.append(society_id)

        ch = db._execute(
            f"SELECT name FROM alert_channels WHERE id = %s{society_clause}",
            tuple(params), fetch_one=True
        )
        if not ch:
            if society_id is not None:
                exists = db._execute("SELECT id FROM alert_channels WHERE id = %s", (channel_id,), fetch_one=True)
                if exists:
                    logger.warning(f"SECURITY: Unauthorized access attempt to channel {channel_id} scoped by society {society_id}")
            return {"channel_name": "Channel", "subscribers": []}

        subs = get_channel_subscribers_with_profile(channel_id)
        return {"channel_name": ch["name"], "subscribers": subs}
    except Exception as e:  # noqa: BLE001
        logger.error(f"get_channel_subscribers error: {e}")
        return {"channel_name": "Channel", "subscribers": []}
