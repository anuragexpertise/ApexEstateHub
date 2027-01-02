"""Admin > Patrol Compliance: each card must count exactly the rows its drill-down lists (live Postgres)."""
import uuid

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

pytestmark = [pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON), pytest.mark.postgres_integration]


@pytest.fixture()
def patrol():
    from database.db_manager import db
    tag = uuid.uuid4().hex[:8]
    sid = db._execute("INSERT INTO societies (name) VALUES (%s) RETURNING id", (f"Patrol {tag}",), fetch_one=True)["id"]
    guard, other = (db._execute("INSERT INTO users (society_id, role, name, email, password_hash) VALUES (%s,'security',%s,%s,'x') "
                                "RETURNING id", (sid, n, f"{n}-{tag}@x.in"), fetch_one=True)["id"] for n in ("g1", "g2"))
    loc = db._execute("INSERT INTO patrol_locations (society_id, location_name, qr_payload) VALUES (%s,'Gate',%s) RETURNING id",
                      (sid, tag), fetch_one=True)["id"]
    yield db, sid, guard, other, loc
    for table in ("patrol_tasks", "patrol_scans", "patrol_locations", "users"):
        db._execute(f"DELETE FROM {table} WHERE society_id=%s", (sid,))
    db._execute("DELETE FROM societies WHERE id=%s", (sid,))


def _task(db, sid, guard, loc, status="PENDING", expires_in=15, assigned="NOW()"):
    return db._execute(f"INSERT INTO patrol_tasks (society_id, security_user_id, location_id, assigned_at, expires_at, status) "
                       f"VALUES (%s,%s,%s,{assigned}, NOW() + make_interval(mins => %s), %s) RETURNING id",
                       (sid, guard, loc, expires_in, status), fetch_one=True)["id"]


def _count(db, sid, status, guard=None):
    from app.services.patrol import task_count_sql
    return db._execute(task_count_sql(status, own=bool(guard)), (sid, guard) if guard else (sid,), fetch_one=True)["v"]


def _rows(sid, entity="patrol_tasks", **filters):
    from app.dash_apps.drilldown import loaders
    rows, total = loaders.load_list(entity, {"society_id": sid, **filters})
    sql, params = loaders._build_list_sql(entity, {"society_id": sid, **filters})      # the export/inspector copy
    assert len(loaders.db._execute(sql, params, fetch_all=True)) == len(rows) == total
    return rows


def test_cards_match_their_lists(patrol):
    db, sid, guard, other, loc = patrol
    done = _task(db, sid, guard, loc, "COMPLETED")
    for _ in range(2):                                           # two scans in one window: still one row
        db._execute("INSERT INTO patrol_scans (society_id, location_id, security_user_id) VALUES (%s,%s,%s)", (sid, loc, guard))
    _task(db, sid, guard, loc)                                   # open
    _task(db, sid, other, loc, "PENDING", expires_in=-1)         # window closed, cron not run yet
    _task(db, sid, guard, loc, "MISSED", assigned="NOW() - INTERVAL '2 days'")   # not today

    for status, expected in (("COMPLETED", 1), ("PENDING", 1), ("MISSED", 1)):
        assert _count(db, sid, status) == expected
        assert len(_rows(sid, status=status, today=True)) == expected
    assert _rows(sid, status="COMPLETED", today=True)[0]["completed_at"] is not None
    assert len(_rows(sid, "patrol_scans", today=True)) == 2
    assert _count(db, sid, "MISSED", guard=guard) == 0
    assert _rows(sid, status="MISSED", today=True, security_user_id=guard) == []

    from app.dash_apps.drilldown import loaders
    assert loaders.load_profile("patrol_task", done, sid)["status"] == "COMPLETED"


def test_late_scan_does_not_complete_and_job_marks_missed_once(patrol, monkeypatch):
    import scripts.patrol_cron as pc
    from app.services.qr_service import validate_patrol_qr
    db, sid, guard, _other, loc = patrol
    task = _task(db, sid, guard, loc, expires_in=-30)
    assert validate_patrol_qr(loc, sid, guard)["status"] == "PASS"          # the visit itself is still logged

    def status():
        return db._execute("SELECT status FROM patrol_tasks WHERE id=%s", (task,), fetch_one=True)["status"]
    assert status() == "PENDING"
    db._execute("INSERT INTO users (society_id, role, name, email, password_hash) VALUES (%s,'admin','a',%s,'x')",
                (sid, f"a-{uuid.uuid4().hex}@x.in"))
    sent = []
    monkeypatch.setattr(pc, "send_push_notification", lambda **kw: sent.append(kw))
    pc.check_missed_tasks()
    pc.check_missed_tasks()
    assert status() == "MISSED"
    assert len([s for s in sent if "Gate" in s["body"]]) == 1


def test_patrol_lists_have_columns():
    from app.dash_apps.drilldown.curated import curated_meta
    for entity in ("patrol_scans", "patrol_tasks"):
        assert curated_meta()[entity]["list_columns"] and curated_meta()[entity]["profile_fields"]
