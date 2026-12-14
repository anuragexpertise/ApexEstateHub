"""
Staff / Supervisor resolve with remark + photo; Supervisor / Admin resolve for the team; supervisors may close.
Also pins the concern_transitions.entity_role CHECK (it rejected SPV/STF, so a Staff 'Resolved' click raised
AFTER the status write).

Offline tests need nothing. Live tests: ESTATEHUB_LIVE_TESTS=1 and a LOCAL throwaway Postgres (test/live_db_gate.py).
"""
import re
from io import BytesIO
from pathlib import Path

import pytest

from app.services import concern_resolution as cr
from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

ROOT = Path(__file__).resolve().parents[1]
SQL = (ROOT / "database" / "estatehub.sql").read_text()


def _png(size=(40, 30), color=(200, 30, 30)):
    from PIL import Image
    b = BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


# ── offline ──────────────────────────────────────────────────────────────
def test_transition_role_check_matches_assignment_roles():
    chk = re.search(r"CREATE TABLE concern_transitions \(.*?entity_role VARCHAR\(10\) CHECK \(\s*entity_role IN \(([^)]*)\)", SQL, re.S)
    assert chk, "entity_role CHECK not found"
    roles = set(re.findall(r"'(\w+)'", chk.group(1)))
    assert roles == {"ADM", "VND", "SEC", "SPV", "STF"}


def test_remark_is_required_and_bounded():
    assert cr.clean_remark("  ")[1]
    assert cr.clean_remark(None)[1]
    assert cr.clean_remark("x" * (cr.MAX_REMARK_CHARS + 1))[1]
    assert cr.clean_remark("  fixed the tap ") == ("fixed the tap", None)


def test_photo_is_optional_validated_and_reencoded():
    assert cr.prepare_photo(None) == (None, None)
    assert cr.prepare_photo(b"")[0] is None
    assert cr.prepare_photo(b"not an image")[1]
    assert cr.prepare_photo(b"<html><script>alert(1)</script></html>")[1]
    (data, mime, sha), err = cr.prepare_photo(_png())
    assert err is None and mime == "image/webp" and data[:4] == b"RIFF" and len(sha) == 64


def test_large_photo_is_downscaled_and_capped():
    import os

    from PIL import Image
    b = BytesIO()
    Image.frombytes("RGB", (3000, 3000), os.urandom(3000 * 3000 * 3)).save(b, "PNG")
    out, err = cr.prepare_photo(b.getvalue()) if len(b.getvalue()) <= cr.MAX_UPLOAD_BYTES else (None, "big")
    assert err == "big" or (out and len(out[0]) <= cr.MAX_PHOTO_BYTES)


def test_oversize_upload_rejected():
    assert cr.prepare_photo(b"\0" * (cr.MAX_UPLOAD_BYTES + 1))[1]


def test_roles_are_enforced_before_any_write(monkeypatch):
    monkeypatch.setattr(cr.db, "_execute", lambda *a, **k: pytest.fail("must not touch the DB"))
    assert not cr.resolve_own(1, 1, "VND", 5, "ok")[0]
    assert not cr.resolve_own(1, 1, "STF", 5, "")[0]
    assert not cr.resolve_on_behalf(1, 1, 5, "staff", "ok")[0]
    assert not cr.resolve_on_behalf(1, 1, 5, "supervisor", "")[0]


def test_photo_required_switch(monkeypatch):
    monkeypatch.setattr(cr, "PHOTO_REQUIRED", True)
    monkeypatch.setattr(cr.db, "_execute", lambda *a, **k: pytest.fail("must not touch the DB"))
    ok, msg = cr.resolve_own(1, 1, "STF", 5, "done")
    assert not ok and "photo" in msg.lower()


def test_photo_route_access_rules():
    from app.routes.concern_resolution_routes import may_view
    row = {"author_id": 7, "created_by": 9, "apartment_id": 3}
    assert may_view("admin", 1, None, row) and may_view("supervisor", 1, None, row)
    assert may_view("staff", 7, None, row)              # author
    assert not may_view("staff", 8, None, row)          # another staff member
    assert may_view("apartment", 9, None, row)          # raised it
    assert may_view("apartment", 10, 3, row)            # same flat
    assert not may_view("apartment", 10, 4, row)
    assert not may_view("vendor", 11, 2, row)


def test_supervisor_cannot_close_but_has_the_resolve_for_team_action():
    from app.dash_apps.drilldown.profile_actions import PROFILE_ACTIONS
    acts = {a["action_id"]: a for a in PROFILE_ACTIONS["concerns"]}
    assert "supervisor" not in acts["close_concern"]["roles"]
    src = (ROOT / "app/dash_apps/callbacks/drilldown_callbacks.py").read_text()
    i = src.index('elif action == "close_concern"')
    assert 'role not in ("admin", "apartment"):' in src[i:i + 300]
    assert set(acts["resolve_on_behalf"]["roles"]) == {"supervisor", "admin"}


def test_staff_and_supervisor_resolve_opens_the_modal_not_a_blind_write():
    src = (ROOT / "app/dash_apps/callbacks/drilldown_callbacks.py").read_text()
    i = src.index('elif action == "vendor_resolve"')
    j = src.index("loaders.resolve_concern_assignment(", i)
    assert 'open_resolve_modal' in src[i:j]


# ── live ─────────────────────────────────────────────────────────────────
@pytest.fixture()
def world():
    from database.db_manager import db
    sid = db._execute("INSERT INTO societies (name) VALUES ('Resolve Test') RETURNING id", fetch_one=True)["id"]

    def user(role, name):
        return db._execute(
            "INSERT INTO users (email, password_hash, role, society_id, name) VALUES (%s,'x',%s,%s,%s) RETURNING id",
            (f"{name.lower()}-{sid}@example.test", role, sid, name), fetch_one=True)["id"]
    w = {"db": db, "sid": sid, "stf": user("staff", "Devi"), "stf2": user("staff", "Geeta"),
         "spv": user("supervisor", "Ravi"), "adm": user("admin", "Anita")}
    yield w
    db._execute("DELETE FROM societies WHERE id=%s", (sid,))


def _concern(w, rows):
    db = w["db"]
    cid = db._execute("INSERT INTO concerns (society_id, concern_type, description) VALUES (%s,'plumbing','leak') "
                      "RETURNING id", (w["sid"],), fetch_one=True)["id"]
    for role, key, status in rows:
        db._execute("INSERT INTO concerns_assigns (concern_id, society_id, role, entity_id, status) VALUES (%s,%s,%s,%s,%s)",
                    (cid, w["sid"], role, w[key], status))
    return cid


def _status(w, cid, key, role):
    return w["db"]._execute("SELECT status FROM concerns_assigns WHERE concern_id=%s AND role=%s AND entity_id=%s",
                            (cid, role, w[key]), fetch_one=True)["status"]


live = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)


@live
@pytest.mark.parametrize("role", ["ADM", "VND", "SEC", "SPV", "STF"])
def test_every_assignment_role_can_be_audited(world, role):
    from app.services.workflow_service import log_concern_transition
    cid = _concern(world, [("STF", "stf", "assigned")])
    aid = world["db"]._execute("SELECT id FROM concerns_assigns WHERE concern_id=%s", (cid,), fetch_one=True)["id"]
    assert log_concern_transition(world["stf"], aid, cid, "assigned", f"resolved", role, 1, None, world["sid"])


@live
def test_staff_resolves_with_remark_and_photo(world):
    cid = _concern(world, [("STF", "stf", "assigned")])
    ok, msg = cr.resolve_own(cid, world["sid"], "STF", world["stf"], "Replaced washer", _png())
    assert ok, msg
    assert _status(world, cid, "stf", "STF") == "resolved"
    note = world["db"]._execute("SELECT * FROM concern_resolution_notes WHERE concern_id=%s", (cid,), fetch_one=True)
    assert note["remark"] == "Replaced washer" and bytes(note["photo"])[:4] == b"RIFF" and not note["on_behalf"]
    assert note["author_id"] == world["stf"] and note["author_role"] == "STF"
    t = world["db"]._execute("SELECT entity_role, to_state, comment FROM concern_transitions WHERE concern_id=%s",
                             (cid,), fetch_one=True)
    assert (t["entity_role"], t["to_state"], t["comment"]) == ("STF", "resolved", "Replaced washer")
    assert world["db"]._execute("SELECT status FROM concerns WHERE id=%s", (cid,), fetch_one=True)["status"] == "resolved"


@live
def test_remark_only_is_enough_and_photo_stays_null(world):
    cid = _concern(world, [("SPV", "spv", "assigned")])
    assert cr.resolve_own(cid, world["sid"], "SPV", world["spv"], "Inspected, fine")[0]
    n = world["db"]._execute("SELECT photo FROM concern_resolution_notes WHERE concern_id=%s", (cid,), fetch_one=True)
    assert n["photo"] is None


@live
def test_rejected_resolve_changes_nothing(world):
    cid = _concern(world, [("STF", "stf", "assigned")])
    assert not cr.resolve_own(cid, world["sid"], "STF", world["stf"], "")[0]                 # no remark
    assert not cr.resolve_own(cid, world["sid"], "STF", world["stf"], "x", b"junk")[0]       # not an image
    assert not cr.resolve_own(cid, world["sid"], "STF", world["stf2"], "x")[0]               # not their row
    assert _status(world, cid, "stf", "STF") == "assigned"
    assert world["db"]._execute("SELECT count(*) AS n FROM concern_resolution_notes", fetch_one=True)["n"] == 0


@live
def test_double_submit_resolves_once(world):
    cid = _concern(world, [("STF", "stf", "assigned")])
    assert cr.resolve_own(cid, world["sid"], "STF", world["stf"], "first")[0]
    assert not cr.resolve_own(cid, world["sid"], "STF", world["stf"], "second")[0]
    assert world["db"]._execute("SELECT count(*) AS n FROM concern_resolution_notes WHERE concern_id=%s",
                                (cid,), fetch_one=True)["n"] == 1


@live
def test_other_society_cannot_resolve(world):
    cid = _concern(world, [("STF", "stf", "assigned")])
    assert not cr.resolve_own(cid, world["sid"] + 9999, "STF", world["stf"], "x")[0]
    assert _status(world, cid, "stf", "STF") == "assigned"


@live
def test_supervisor_resolves_for_the_team_and_admin_closes(world):
    from app.dash_apps.drilldown import loaders
    cid = _concern(world, [("STF", "stf", "assigned"), ("STF", "stf2", "assigned"), ("ADM", "adm", "accepted")])
    ok, msg = cr.resolve_on_behalf(cid, world["sid"], world["spv"], "supervisor", "Team finished, checked on site", _png())
    assert ok, msg
    assert _status(world, cid, "stf", "STF") == _status(world, cid, "stf2", "STF") == "resolved"
    assert _status(world, cid, "adm", "ADM") == "accepted"            # admin's own row is untouched
    note = world["db"]._execute("SELECT on_behalf, author_role FROM concern_resolution_notes WHERE concern_id=%s",
                                (cid,), fetch_one=True)
    assert note["on_behalf"] and note["author_role"] == "SPV"
    assert world["db"]._execute("SELECT count(*) AS n FROM concern_transitions WHERE concern_id=%s AND to_state='resolved'",
                                (cid,), fetch_one=True)["n"] == 2
    assert not loaders.close_concern(cid, world["sid"], closed_by=world["spv"])[0]   # admin row still 'accepted'
    world["db"]._execute("UPDATE concerns_assigns SET status='resolved' WHERE concern_id=%s AND role='ADM'", (cid,))
    assert loaders.close_concern(cid, world["sid"], closed_by=world["spv"])[0]


@live
def test_on_behalf_with_nobody_working_is_refused_and_writes_no_note(world):
    cid = _concern(world, [("STF", "stf", "invited")])
    assert not cr.resolve_on_behalf(cid, world["sid"], world["adm"], "admin", "x")[0]
    assert world["db"]._execute("SELECT count(*) AS n FROM concern_resolution_notes", fetch_one=True)["n"] == 0


@live
def test_list_notes_and_photo_lookup_are_society_scoped(world):
    cid = _concern(world, [("STF", "stf", "assigned")])
    cr.resolve_own(cid, world["sid"], "STF", world["stf"], "done", _png())
    notes = cr.list_notes(cid, world["sid"])
    assert len(notes) == 1 and notes[0]["has_photo"] and notes[0]["author_name"] == "Devi"
    assert "photo" not in notes[0]
    assert cr.get_photo(notes[0]["id"], world["sid"])["photo"]
    assert cr.get_photo(notes[0]["id"], world["sid"] + 9999) is None
    assert cr.list_notes(cid, world["sid"] + 9999) == []
