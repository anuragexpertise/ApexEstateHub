"""Guard salary from the roster and gate log, with the missed-patrol penalty (live Postgres)."""
import uuid
from decimal import Decimal

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

pytestmark = [pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON), pytest.mark.postgres_integration]


def test_two_sessions_make_one_salary_with_the_default_interval_penalty():
    from database.db_manager import db
    tag = uuid.uuid4().hex[:8]
    with db._conn() as conn:
        cur = conn.cursor()

        def one(sql, params):
            cur.execute(sql, params)
            return cur.fetchone()["id"]
        sid = one("INSERT INTO societies (name) VALUES (%s) RETURNING id", (f"Pay {tag}",))
        staff = one("INSERT INTO security_staff (society_id, name, salary_per_shift, ptl_penalty) "
                    "VALUES (%s,'G',800,50) RETURNING id", (sid,))
        user = one("INSERT INTO users (society_id, role, name, email, password_hash, linked_id) "
                   "VALUES (%s,'security','G',%s,'x',%s) RETURNING id", (sid, f"{tag}@x.in", staff))
        loc = one("INSERT INTO patrol_locations (society_id, location_name, qr_payload) VALUES (%s,'Gate',%s) RETURNING id",
                  (sid, tag))                                                   # scan_interval defaults to 120
        cur.execute("INSERT INTO security_roster (society_id, security_id, roster_date) VALUES (%s,%s,CURRENT_DATE - 1)", (sid, staff))
        for start, end in ((6, 10), (11, 15)):                                  # 8 hours: 4 scans expected
            cur.execute("INSERT INTO gate_access (society_id, role, entity_id, time_in, time_out) VALUES "
                        "(%s,'SEC',%s, CURRENT_DATE - 1 + make_interval(hours => %s), CURRENT_DATE - 1 + make_interval(hours => %s))",
                        (sid, staff, start, end))
        for hour in (7, 12, 20):                                                # the 20:00 scan is off duty
            cur.execute("INSERT INTO patrol_scans (society_id, location_id, security_user_id, scanned_at) "
                        "VALUES (%s,%s,%s, CURRENT_DATE - 1 + make_interval(hours => %s))", (sid, loc, user, hour))
        cur.execute("SELECT fn_auto_generate_payables(%s)", (sid,))
        cur.execute("SELECT fn_auto_generate_payables(%s)", (sid,))             # a second run adds nothing
        cur.execute("SELECT amount, shift_fraction FROM payables WHERE society_id=%s", (sid,))
        rows = cur.fetchall()
        conn.rollback()
    assert [(r["amount"], r["shift_fraction"]) for r in rows] == [(Decimal("700.00"), Decimal("1.00"))]
