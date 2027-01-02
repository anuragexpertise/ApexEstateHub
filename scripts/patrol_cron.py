#!/usr/bin/env python3
"""
Randomized Patrol Routing Engine & Notifications Cron Script.
Runs periodically (e.g. hourly) to assign random patrol locations
to on-duty security guards and send push notifications.
Also checks for expired tasks and generates missed alerts.
"""

import logging
import sys
import os
import secrets

# Ensure app path is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from database.db_manager import db
from app.services.patrol import TASK_MINUTES
from app.services.push_service import send_push_notification
from app.utils import now_ist


log = logging.getLogger(__name__)


def _ist_naive_now():
    """Wall-clock IST without tzinfo: patrol_scans.scanned_at is a naive TIMESTAMP written in IST,
    and a Render host runs in UTC, so datetime.now() would be 5.5 h behind."""
    return now_ist().replace(tzinfo=None)

def init_db():
    # CREATE needs schema rights even with IF NOT EXISTS; the restricted job login has none.
    row = db._execute("SELECT to_regclass('patrol_tasks') AS t", fetch_one=True)
    if row and row["t"]:
        return
    db._execute("""
        CREATE TABLE IF NOT EXISTS patrol_tasks (
            id SERIAL PRIMARY KEY,
            society_id INTEGER REFERENCES societies(id),
            security_user_id INTEGER REFERENCES users(id),
            location_id INTEGER REFERENCES patrol_locations(id),
            assigned_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
            expires_at TIMESTAMP WITHOUT TIME ZONE,
            status VARCHAR(20) DEFAULT 'PENDING'
        )
    """)

def check_missed_tasks():
    """Mark expired pending tasks as MISSED and alert admins.

    One statement, so a task completed meanwhile is never overwritten and an overlapping run cannot alert twice."""
    expired_tasks = db._execute("""
        WITH missed AS (
            UPDATE patrol_tasks SET status = 'MISSED'
             WHERE status = 'PENDING' AND expires_at < NOW()
         RETURNING society_id, security_user_id, location_id
        )
        SELECT m.society_id, u.name AS guard_name, pl.location_name
          FROM missed m
          LEFT JOIN users u ON u.id = m.security_user_id
          LEFT JOIN patrol_locations pl ON pl.id = m.location_id
    """, fetch_all=True) or []

    for task in expired_tasks:
        admin_users = db._execute(
            "SELECT id FROM users WHERE society_id = %s AND role IN ('admin', 'master')",
            (task["society_id"],), fetch_all=True
        ) or []

        for admin in admin_users:
            try:
                send_push_notification(
                    user_id=admin["id"],
                    title="Missed Patrol Alert",
                    body=f"Guard {task['guard_name']} missed patrol at {task['location_name']}."
                )
            except Exception:  # the task is already MISSED; one failed alert must not stop the rest
                log.exception("missed-patrol alert to user %s failed", admin["id"])

def assign_random_patrols():
    """Assign a random active patrol location to each on-duty guard."""
    # Find all on-duty security guards (checked in but not checked out)
    on_duty_guards = db._execute("""
        SELECT DISTINCT u.id AS user_id, u.society_id, u.name AS guard_name
        FROM gate_access ga
        JOIN users u ON ga.entity_id = u.linked_id AND u.role = 'security' AND u.society_id = ga.society_id
        WHERE ga.role = 'SEC' AND ga.time_out IS NULL
    """, fetch_all=True) or []

    for guard in on_duty_guards:
        user_id = guard["user_id"]
        society_id = guard["society_id"]
        
        # Don't assign a new task if they already have a PENDING task
        pending = db._execute(
            "SELECT id FROM patrol_tasks WHERE security_user_id = %s AND status = 'PENDING'",
            (user_id,), fetch_one=True
        )
        if pending:
            continue

        # Get active patrol locations
        locations = db._execute(
            "SELECT id, location_name, scan_interval FROM patrol_locations WHERE society_id = %s AND active = TRUE",
            (society_id,), fetch_all=True
        ) or []

        if not locations:
            continue
            
        # Filter for overdue locations based on scan_interval
        overdue_locations = []
        for loc in locations:
            last_scan = db._execute("SELECT scanned_at FROM patrol_scans WHERE location_id = %s ORDER BY scanned_at DESC LIMIT 1", (loc["id"],), fetch_one=True)
            interval = loc.get("scan_interval") or 120
            if not last_scan or (_ist_naive_now() - last_scan["scanned_at"]).total_seconds() > (interval * 60):
                overdue_locations.append(loc)
                
        # Prefer overdue locations, fallback to any active location
        pool = overdue_locations if overdue_locations else locations
        loc = secrets.choice(pool)
        
        db._execute("""
            INSERT INTO patrol_tasks (society_id, security_user_id, location_id, assigned_at, expires_at, status)
            VALUES (%s, %s, %s, NOW(), NOW() + make_interval(mins => %s), 'PENDING')
        """, (society_id, user_id, loc["id"], TASK_MINUTES))

        send_push_notification(
            user_id=user_id,
            title="New Patrol Assignment",
            body=f"Please scan {loc['location_name']} within the next {TASK_MINUTES} minutes."
        )

if __name__ == "__main__":
    init_db()
    check_missed_tasks()
    assign_random_patrols()
    print("Ran randomized patrol cron job successfully.")
