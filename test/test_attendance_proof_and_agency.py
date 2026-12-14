"""Attendance proof (timed QR / patrol-NFC tag / geofence), agency-scoped attendance, CSV export access.
Live tests: ESTATEHUB_LIVE_TESTS=1 and a LOCAL throwaway Postgres (test/live_db_gate.py)."""
from datetime import date, datetime, timedelta

import pytest

from app.services import employee_attendance as ea
from test.live_db_gate import LIVE_DB_REASON, live_db_enabled


# ── offline ──────────────────────────────────────────────────────────────
def test_haversine():
    assert ea.distance_m(28.6, 77.2, 28.6, 77.2) == 0
    d = ea.distance_m(28.6000, 77.2000, 28.6009, 77.2000)       # ~100 m north
    assert 95 < d < 105


def test_fix_validation():
    assert ea._valid_fix(28.6, 77.2) and not ea._valid_fix(91, 0) and not ea._valid_fix(None, 1) and not ea._valid_fix("x", 1)


def test_unknown_method_refused(monkeypatch):
    assert ea.verify_proof(1, "telepathy")[0] is None


def test_csv_cell_neutralises_formulas():
    from app.routes.attendance_routes import _cell
    assert _cell("=HYPERLINK(1)") == "'=HYPERLINK(1)" and _cell("+1") == "'+1" and _cell("Ravi") == "Ravi" and _cell(None) == ""


def test_agency_csv_needs_a_vendor_session(monkeypatch):
    from flask import Flask

    import app.routes.attendance_routes as r
    app = Flask(__name__)
    app.register_blueprint(r.attendance_bp)
    c = app.test_client()
    monkeypatch.setattr(r, "get_current_user_id", lambda: None)
    assert c.get("/agency/attendance.csv").status_code == 401
    monkeypatch.setattr(r, "get_current_user_id", lambda: 5)
    for role in ("admin", "staff", "security", "apartment"):
        monkeypatch.setattr(r, "get_current_user_role", lambda role=role: role)
        monkeypatch.setattr(r, "get_current_society_id", lambda: 1)
        monkeypatch.setattr(r, "get_current_linked_id", lambda: 3)
        assert c.get("/agency/attendance.csv").status_code == 403
    monkeypatch.setattr(r, "get_current_user_role", lambda: "vendor")
    monkeypatch.setattr(r.ea, "agency_attendance", lambda s, v, a, b: [{
        "person": "=cmd", "role_code": "SEC", "time_in": datetime(2026, 1, 1, 9), "time_out": datetime(2026, 1, 1, 17), "method": "qr"}])
    resp = c.get("/agency/attendance.csv")
    assert resp.status_code == 200 and "'=cmd" in resp.get_data(as_text=True) and "480" in resp.get_data(as_text=True)
    assert c.get("/agency/attendance.csv?from=garbage").status_code == 400


def test_the_timed_qr_path_records_its_method():
    import inspect

    from app.services import qr_service
    assert 'method="qr"' in inspect.getsource(qr_service.validate_attendance_qr)


# ── live ─────────────────────────────────────────────────────────────────
live = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)


@pytest.fixture()
def world():
    from database.db_manager import db
    sid = db._execute("INSERT INTO societies (name, geofence_lat, geofence_lon, geofence_radius_m) "
                      "VALUES ('Attend Test', 28.6000000, 77.2000000, 150) RETURNING id", fetch_one=True)["id"]
    other = db._execute("INSERT INTO societies (name) VALUES ('Attend Other') RETURNING id", fetch_one=True)["id"]

    def user(role, n, soc=None):
        return db._execute("INSERT INTO users (email,password_hash,role,society_id,name) VALUES (%s,'x',%s,%s,%s) RETURNING id",
                           (f"{n}-{sid}@e.test", role, soc or sid, n), fetch_one=True)["id"]
    w = {"db": db, "sid": sid, "other": other, "stf": user("staff", "a"), "stf2": user("staff", "b"), "stf3": user("staff", "c")}
    w["v1"] = db._execute("INSERT INTO vendors (society_id, business_name) VALUES (%s,'Agency One') RETURNING id", (sid,), fetch_one=True)["id"]
    w["v2"] = db._execute("INSERT INTO vendors (society_id, business_name) VALUES (%s,'Agency Two') RETURNING id", (sid,), fetch_one=True)["id"]
    w["loc"] = db._execute("INSERT INTO patrol_locations (society_id, location_name, qr_payload, nfc_enabled) "
                           "VALUES (%s,'Gate','PAT-%s-1',TRUE) RETURNING id", (sid, sid), fetch_one=True)["id"]
    w["loc_plain"] = db._execute("INSERT INTO patrol_locations (society_id, location_name, qr_payload) "
                                 "VALUES (%s,'Tower','PAT-%s-2') RETURNING id", (sid, sid), fetch_one=True)["id"]
    w["tag"], w["tag_plain"] = f"PAT-{sid}-1", f"PAT-{sid}-2"
    yield w
    db._execute("DELETE FROM societies WHERE id IN (%s,%s)", (sid, other))


def _require(w, on=True):
    w["db"]._execute("UPDATE societies SET attendance_proof_mode=%s WHERE id=%s", ("required" if on else "off", w["sid"]))


def _row(w, key):
    return w["db"]._execute("SELECT * FROM gate_access WHERE society_id=%s AND entity_id=%s AND role='STF' ORDER BY id DESC LIMIT 1",
                            (w["sid"], w[key]), fetch_one=True)


@live
def test_off_mode_plain_button_still_works_and_is_labelled_manual(world):
    assert ea.clock_in(world["sid"], world["stf"])[0]
    assert _row(world, "stf")["method"] == "manual"


@live
def test_required_mode_refuses_the_plain_button(world):
    _require(world)
    ok, msg = ea.clock_in(world["sid"], world["stf"])
    assert not ok and "QR" in msg and _row(world, "stf") is None


@live
def test_geofence_inside_ok_outside_and_imprecise_refused(world):
    _require(world)
    sid, u = world["sid"], world["stf"]
    assert not ea.clock_in(sid, u, method="geofence", lat=28.6100, lon=77.2000, accuracy=10)[0]       # ~1.1 km away
    assert not ea.clock_in(sid, u, method="geofence", lat=28.6001, lon=77.2000, accuracy=500)[0]      # too imprecise
    assert not ea.clock_in(sid, u, method="geofence", lat=None, lon=None)[0]
    assert not ea.clock_in(sid, u, method="geofence", lat=200, lon=0, accuracy=5)[0]
    assert _row(world, "stf") is None
    ok, msg = ea.clock_in(sid, u, method="geofence", lat=28.6003, lon=77.2001, accuracy=15)
    assert ok, msg
    r = _row(world, "stf")
    assert r["method"] == "geofence" and float(r["proof_lat"]) == pytest.approx(28.6003)


@live
def test_geofence_needs_the_society_to_have_one(world):
    world["db"]._execute("UPDATE societies SET geofence_lat=NULL, geofence_lon=NULL WHERE id=%s", (world["sid"],))
    ok, msg = ea.clock_in(world["sid"], world["stf"], method="geofence", lat=28.6, lon=77.2, accuracy=5)
    assert not ok and "not set up" in msg


@live
def test_patrol_and_nfc_tags(world):
    _require(world)
    sid, u = world["sid"], world["stf"]
    assert not ea.clock_in(sid, u, method="patrol", patrol_payload="nonsense")[0]
    assert not ea.clock_in(sid, u, method="patrol", patrol_payload="")[0]
    assert not ea.clock_in(sid, u, method="nfc", patrol_payload=world["tag_plain"])[0]       # not NFC-enabled
    assert ea.clock_in(sid, u, method="nfc", patrol_payload=world["tag"])[0]
    r = _row(world, "stf")
    assert r["method"] == "nfc" and r["patrol_location_id"] == world["loc"]
    assert ea.clock_in(sid, world["stf2"], method="patrol", patrol_payload=world["tag_plain"])[0]


@live
def test_another_societys_tag_or_inactive_tag_is_refused(world):
    db = world["db"]
    foreign = db._execute("INSERT INTO patrol_locations (society_id, location_name, qr_payload) VALUES (%s,'X','FOREIGN-%s') RETURNING id",
                          (world["other"], world["sid"]), fetch_one=True)
    assert foreign
    assert not ea.clock_in(world["sid"], world["stf"], method="patrol", patrol_payload=f"FOREIGN-{world['sid']}")[0]
    db._execute("UPDATE patrol_locations SET active=FALSE WHERE id=%s", (world["loc"],))
    assert not ea.clock_in(world["sid"], world["stf"], method="patrol", patrol_payload=world["tag"])[0]


@live
def test_clock_out_never_needs_proof(world):
    assert ea.clock_in(world["sid"], world["stf"])[0]
    _require(world)
    assert ea.clock_out(world["sid"], world["stf"])[0]


@live
def test_double_clock_in_with_proof_opens_one_shift(world):
    assert ea.clock_in(world["sid"], world["stf"], method="patrol", patrol_payload=world["tag"])[0]
    assert not ea.clock_in(world["sid"], world["stf"], method="patrol", patrol_payload=world["tag"])[0]


@live
def test_timed_qr_clock_in_is_recorded_as_qr(world):
    import time

    from app.services import qr_service
    res = qr_service.validate_attendance_qr(int(time.time()), world["sid"], world["stf"])
    assert res["status"] == "PASS"
    assert _row(world, "stf")["method"] == "qr"


@live
def test_agency_sees_only_its_own_people(world):
    sid = world["sid"]
    assert ea.set_agency(sid, "STF", world["stf"], world["v1"])[0]
    assert ea.set_agency(sid, "STF", world["stf2"], world["v2"])[0]
    for k in ("stf", "stf2", "stf3"):
        ea.clock_in(sid, world[k])
    one = ea.agency_attendance(sid, world["v1"])
    two = ea.agency_attendance(sid, world["v2"])
    assert [r["person"] for r in one] == ["a"] and [r["person"] for r in two] == ["b"]   # stf3 is society-employed: nobody's
    assert ea.agency_of(sid, "STF", world["stf3"]) is None
    assert ea.agency_of(sid, "STF", world["stf"])["agency"] == "Agency One"


@live
def test_agency_window_and_isolation_across_societies(world):
    sid, db = world["sid"], world["db"]
    ea.set_agency(sid, "STF", world["stf"], world["v1"])
    db._execute("INSERT INTO gate_access (society_id, role, entity_id, time_in, time_out) VALUES (%s,'STF',%s,%s,%s)",
                (sid, world["stf"], datetime.now() - timedelta(days=90), datetime.now() - timedelta(days=90) + timedelta(hours=8)))
    assert ea.agency_attendance(sid, world["v1"]) == []                                  # outside the default 31 days
    assert len(ea.agency_attendance(sid, world["v1"], date.today() - timedelta(days=100), None)) == 1
    assert ea.agency_attendance(world["other"], world["v1"]) == []                       # wrong society


@live
def test_set_agency_validation(world):
    sid = world["sid"]
    assert not ea.set_agency(sid, "ACC", world["stf"], world["v1"])[0]
    assert not ea.set_agency(sid, "STF", world["stf"], 99999999)[0]
    assert not ea.set_agency(sid, "STF", 99999999, world["v1"])[0]
    other_vendor = world["db"]._execute("INSERT INTO vendors (society_id, business_name) VALUES (%s,'Foreign') RETURNING id",
                                        (world["other"],), fetch_one=True)["id"]
    assert not ea.set_agency(sid, "STF", world["stf"], other_vendor)[0]
    assert ea.set_agency(sid, "STF", world["stf"], world["v1"])[0]
    assert ea.set_agency(sid, "STF", world["stf"], None)[0] and ea.agency_of(sid, "STF", world["stf"]) is None
