"""Admin / Owner Polls tab: the two KPI cards against the lists they open, and poll expiry."""
import pytest

from app.dash_apps.drilldown import loaders
from app.dash_apps.pages.card_catalogue import KPI_CARDS
from app.services import scheduler
from test.live_db_gate import LIVE_DB_REASON, live_db_enabled


@pytest.mark.parametrize("status", ["active", None])
def test_active_list_and_count_drop_polls_past_their_end(monkeypatch, status):
    seen = []

    def execute(sql, params=None, **kw):
        assert sql.count("%s") == len(params)
        seen.append(sql)
        return [] if kw.get("fetch_all") else {"n": 0}

    monkeypatch.setattr(loaders.db, "_execute", execute)
    loaders.load_list("polls", {"society_id": 1, "status": status})
    assert len(seen) == 2 and all(("ends_at" in sql) == bool(status) for sql in seen)


def test_overdue_polls_are_expired_as_soon_as_the_scheduler_starts(monkeypatch):
    calls = []

    class Stop(Exception):
        pass

    def wait(timeout=None):
        assert 0 < timeout <= scheduler.POLL_SWEEP_SECONDS
        raise Stop

    monkeypatch.setattr(scheduler, "expire_polls_job", lambda: calls.append("expire"))
    monkeypatch.setattr(scheduler, "_get_next_poll_event_time", lambda: None)   # nothing in the future
    monkeypatch.setattr(scheduler.poll_event_signal, "wait", wait)
    with pytest.raises(Stop):
        scheduler.poll_scheduler_loop()
    assert calls == ["expire"]


@pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
def test_cards_match_what_each_viewer_can_list():
    import psycopg2
    import psycopg2.extras

    from database.db_config import connection_params

    conn = psycopg2.connect(**connection_params(), cursor_factory=psycopg2.extras.RealDictCursor)
    try:
        cur = conn.cursor()

        def rows(sql, *params):
            cur.execute(sql, params)
            return cur.fetchall()

        admin = rows("SELECT id, society_id FROM users WHERE role='admin' AND society_id IS NOT NULL ORDER BY id LIMIT 1")[0]
        sid = admin["society_id"]
        owner = rows("SELECT id FROM users u WHERE role='apartment' AND society_id=%s AND NOT EXISTS "
                     "(SELECT 1 FROM committee_offices o WHERE o.user_id=u.id) ORDER BY id LIMIT 1", sid)[0]["id"]
        cur.execute("DELETE FROM polls WHERE society_id=%s", (sid,))
        add = ("INSERT INTO polls(society_id,title,open_to,choice_count,choice_1,choice_2,ends_at) "
               "VALUES (%s,%s,%s,2,'Yes','No',(NOW() AT TIME ZONE 'Asia/Kolkata') + %s::interval)")
        for title, open_to, ends in (("open", "no_dues", "1 hour"), ("ended", "no_dues", "-1 hour"),
                                     ("wc", "committee", "1 hour")):
            cur.execute(add, (sid, title, open_to, ends))

        for uid, total, active in ((admin["id"], 3, 2), (owner, 2, 1)):
            for card, status, expected in (("kpi_polls_total", None, total), ("kpi_polls_active", "active", active)):
                value = rows(KPI_CARDS[card]["query"] + " AND fn_poll_visible_to(id, %s)", sid, uid)[0]["v"]
                listed = rows("SELECT l.* FROM fn_polls_list(%s,%s,%s) l WHERE fn_poll_visible_to(l.id, %s)"
                              + loaders._open_poll_sql(status), sid, None, status, uid)
                assert (value, len(listed)) == (expected, expected), (card, uid)
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.parametrize("voted", [True, False])
def test_a_poll_with_votes_is_not_deleted(monkeypatch, voted):
    ran = []

    def execute(sql, params=None, **kw):
        ran.append(sql)
        return {"v": 1} if voted and sql.startswith("SELECT") else None

    monkeypatch.setattr(loaders.db, "_execute", execute)
    ok, message = loaders.delete_entity("polls", 5, 1)
    assert ok is not voted and any(sql.startswith("DELETE") for sql in ran) is not voted
    assert ("votes" in message) is voted


@pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
def test_database_keeps_voted_polls_but_lets_a_society_be_removed():
    import psycopg2
    import psycopg2.extras

    from database.db_config import connection_params

    conn = psycopg2.connect(**connection_params(), cursor_factory=psycopg2.extras.RealDictCursor)
    try:
        cur = conn.cursor()

        def one(sql, *params):
            cur.execute(sql, params)
            return cur.fetchone()

        sid = one("INSERT INTO societies(name) VALUES ('Poll Guard Test') RETURNING id")["id"]
        add = ("INSERT INTO polls(society_id,title,choice_count,choice_1,choice_2) "
               "VALUES (%s,'P',2,'Yes','No') RETURNING id")
        unvoted, voted = one(add, sid)["id"], one(add, sid)["id"]
        cur.execute("INSERT INTO poll_ballots(poll_id,choice) VALUES (%s,1)", (voted,))

        cur.execute("DELETE FROM polls WHERE id=%s", (unvoted,))
        assert cur.rowcount == 1
        cur.execute("SAVEPOINT s")
        with pytest.raises(psycopg2.Error, match="cannot be deleted"):
            cur.execute("DELETE FROM polls WHERE id=%s", (voted,))
        cur.execute("ROLLBACK TO SAVEPOINT s")

        cur.execute("DELETE FROM societies WHERE id=%s", (sid,))
        assert one("SELECT COUNT(*) AS n FROM polls WHERE id=%s", voted)["n"] == 0
    finally:
        conn.rollback()
        conn.close()
