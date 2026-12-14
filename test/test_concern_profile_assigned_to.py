"""fn_concern_profile.assigned_to must name Supervisor and Staff assignees, like fn_concern_assignments does.

Its CASE had branches for ADM / VND / SEC only. SPV and STF fell through to NULL, string_agg skips NULLs, and the
"Assigned To" field was blank for a concern whose only assignee was a Supervisor or Staff member.

test_supervisor_concern_and_identity.py asserts `WHEN 'STF' THEN` is in the schema file, but fn_concern_assignments
already contains it, so that check could never see this gap. These tests look at fn_concern_profile itself.

The live test needs a real Postgres and the explicit opt-in (test/live_db_gate.py):

    ESTATEHUB_LIVE_TESTS=1 PGHOST=127.0.0.1 PGPORT=... PGDATABASE=... PGUSER=... PGSSLMODE=disable pytest test/test_concern_profile_assigned_to.py
"""
import re
from pathlib import Path

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

SCHEMA = (Path(__file__).resolve().parent.parent / "database" / "estatehub.sql").read_text(encoding="utf-8")


def _function(name):
    m = re.search(rf"CREATE OR REPLACE FUNCTION {name}\(.*?\n\$\$;", SCHEMA, re.S)
    assert m, f"{name} not found in estatehub.sql"
    return m.group(0)


def test_profile_function_names_every_assignee_role():
    body = _function("fn_concern_profile")
    for role in ("ADM", "VND", "SEC", "SPV", "STF"):
        assert f"WHEN '{role}' THEN" in body, f"fn_concern_profile has no branch for {role}"
    # SPV / STF are users.id, so the users join must cover them or the names come back NULL.
    assert "ca.role IN ('ADM', 'SPV', 'STF')" in body


def test_profile_and_assignments_functions_cover_the_same_roles():
    """The two readers of concerns_assigns must not drift apart again."""
    roles = lambda body: set(re.findall(r"WHEN '([A-Z]{3})' THEN", body))  # noqa: E731
    assert roles(_function("fn_concern_profile")) == roles(_function("fn_concern_assignments")) \
        == {"ADM", "VND", "SEC", "SPV", "STF"}


# ── real Postgres ────────────────────────────────────────────────────────────────────────────────────────────────



@pytest.fixture()
def world():
    from database.db_manager import db
    sid = db._execute("INSERT INTO societies (name) VALUES ('Assigned To Test') RETURNING id", fetch_one=True)["id"]

    def user(role, name):
        return db._execute(
            "INSERT INTO users (email, password_hash, role, society_id, name) VALUES (%s,'x',%s,%s,%s) RETURNING id",
            (f"{name.lower()}-{sid}@example.test", role, sid, name), fetch_one=True)["id"]

    w = {"db": db, "sid": sid,
         "stf": user("staff", "Devi"), "spv": user("supervisor", "Ravi"), "adm": user("admin", "Anita")}
    yield w
    db._execute("DELETE FROM societies WHERE id=%s", (sid,))


def _concern(w, assignees):
    db = w["db"]
    cid = db._execute("INSERT INTO concerns (society_id, concern_type, description) VALUES (%s,'plumbing','leak') "
                      "RETURNING id", (w["sid"],), fetch_one=True)["id"]
    for role, key in assignees:
        db._execute("INSERT INTO concerns_assigns (concern_id, society_id, role, entity_id, status) "
                    "VALUES (%s,%s,%s,%s,'assigned')", (cid, w["sid"], role, w[key]))
    return cid


def _assigned_to(w, cid):
    row = w["db"]._execute("SELECT assigned_to FROM fn_concern_profile(%s, %s)", (cid, w["sid"]), fetch_one=True)
    return row["assigned_to"]


@pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
@pytest.mark.postgres_integration
@pytest.mark.parametrize("assignees,expected", [
    ([("STF", "stf")], {"Devi"}),                                    # the reported gap: only a Staff assignee
    ([("SPV", "spv")], {"Ravi"}),                                    # ... and only a Supervisor
    ([("ADM", "adm")], {"Anita"}),                                   # unchanged behaviour
    ([("STF", "stf"), ("SPV", "spv"), ("ADM", "adm")], {"Devi", "Ravi", "Anita"}),
])
def test_assigned_to_names_the_assignees(world, assignees, expected):
    cid = _concern(world, assignees)
    got = _assigned_to(world, cid)
    assert got is not None, "Assigned To is blank"
    assert set(got.split(", ")) == expected


@pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
@pytest.mark.postgres_integration
def test_assigned_to_agrees_with_fn_concern_assignments(world):
    """fn_concern_assignments is the single source for a concern's assignee list; the profile field must match it."""
    cid = _concern(world, [("STF", "stf"), ("SPV", "spv")])
    names = {r["entity_name"] for r in world["db"]._execute(
        "SELECT entity_name FROM fn_concern_assignments(%s)", (cid,), fetch_all=True)}
    assert set(_assigned_to(world, cid).split(", ")) == names == {"Devi", "Ravi"}


@pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
@pytest.mark.postgres_integration
def test_a_concern_with_no_assignee_is_still_null(world):
    assert _assigned_to(world, _concern(world, [])) is None
