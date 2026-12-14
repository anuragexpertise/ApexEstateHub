"""Staff / Supervisor concern scope (server-side): staff see only their own concerns; a supervisor sees theirs,
the ones they assigned, and the Needs Triage queue. Live tests need ESTATEHUB_LIVE_TESTS=1 + a LOCAL throwaway DB."""
import pytest

from app.dash_apps.drilldown import loaders
from test.live_db_gate import LIVE_DB_REASON, live_db_enabled


def test_other_roles_are_not_narrowed():
    for r in ("admin", "apartment", "vendor", "security", "master", None):
        assert loaders.team_scope_sql(r, 5) == ("", [])


def test_team_login_without_identity_sees_nothing():
    assert loaders.team_scope_sql("staff", None)[0] == " AND FALSE"
    assert loaders.team_scope_sql("supervisor", 0)[0] == " AND FALSE"


def test_staff_clause_is_only_their_own_row():
    sql, params = loaders.team_scope_sql("staff", 7)
    assert "'STF'" in sql and "triage" not in sql.lower() and "status='open'" not in sql and params == [7]


def test_supervisor_clause_adds_assigned_by_and_triage():
    sql, params = loaders.team_scope_sql("supervisor", 7)
    assert "'SPV'" in sql and "assigned_by" in sql and "status='open'" in sql and params == [7, 7]


def test_scope_is_applied_in_list_count_and_profile():
    src = open(loaders.__file__).read()
    assert src.count("_session_team_scope()") >= 4      # two list builders + profile (+ definition use)


live = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)


@pytest.fixture()
def world(monkeypatch):
    from database.db_manager import db
    sid = db._execute("INSERT INTO societies (name) VALUES ('Scope Test') RETURNING id", fetch_one=True)["id"]

    def user(role, n):
        return db._execute("INSERT INTO users (email,password_hash,role,society_id,name) VALUES (%s,'x',%s,%s,%s) RETURNING id",
                           (f"{n}-{sid}@e.test", role, sid, n), fetch_one=True)["id"]
    w = {"db": db, "sid": sid, "stf": user("staff", "a"), "stf2": user("staff", "b"),
         "spv": user("supervisor", "c"), "spv2": user("supervisor", "d"), "adm": user("admin", "e")}

    def concern(rows, status=None, by=None):
        cid = db._execute("INSERT INTO concerns (society_id, concern_type, description) VALUES (%s,'x','y') RETURNING id",
                          (sid,), fetch_one=True)["id"]
        for role, key, st in rows:
            db._execute("INSERT INTO concerns_assigns (concern_id,society_id,role,entity_id,status,assigned_by) "
                        "VALUES (%s,%s,%s,%s,%s,%s)", (cid, sid, role, w[key], st, w[by] if by else None))
        return cid
    w["mk"] = concern
    yield w
    db._execute("DELETE FROM societies WHERE id=%s", (sid,))


def _visible(w, role, key):
    sql, params = loaders.team_scope_sql(role, w[key])
    rows = w["db"]._execute("SELECT c.id FROM concerns c WHERE c.society_id=%s" + sql, tuple([w["sid"]] + params), fetch_all=True)
    return {r["id"] for r in rows}


@live
def test_staff_sees_only_own_including_finished(world):
    mine = world["mk"]([("STF", "stf", "assigned")])
    done = world["mk"]([("STF", "stf", "resolved")])
    theirs = world["mk"]([("STF", "stf2", "assigned")])
    unassigned = world["mk"]([])
    assert _visible(world, "staff", "stf") == {mine, done}
    assert theirs not in _visible(world, "staff", "stf") and unassigned not in _visible(world, "staff", "stf")


@live
def test_supervisor_sees_own_assigned_by_and_triage_only(world):
    own = world["mk"]([("SPV", "spv", "assigned")])
    delegated = world["mk"]([("STF", "stf", "assigned")], by="spv")
    triage = world["mk"]([])
    invited_only = world["mk"]([("VND", "adm", "invited")]) if False else world["mk"]([("ADM", "adm", "invited")])
    others = world["mk"]([("STF", "stf2", "assigned")], by="spv2")
    other_spv = world["mk"]([("SPV", "spv2", "assigned")])
    seen = _visible(world, "supervisor", "spv")
    assert {own, delegated, triage, invited_only} <= seen
    assert others not in seen and other_spv not in seen


@live
def test_profile_of_someone_elses_concern_is_not_loadable(world, monkeypatch):
    mine = world["mk"]([("STF", "stf", "assigned")])
    theirs = world["mk"]([("STF", "stf2", "assigned")])
    monkeypatch.setattr(loaders, "_session_team_scope", lambda: loaders.team_scope_sql("staff", world["stf"]))
    assert loaders.load_profile("concern", mine, world["sid"])
    assert loaders.load_profile("concern", theirs, world["sid"]) is None
    monkeypatch.setattr(loaders, "_session_team_scope", lambda: ("", []))   # admin: unaffected
    assert loaders.load_profile("concern", theirs, world["sid"])
