# test/test_bulk_enroll_hardening.py
"""Pointer 8 (Admin enrols / bulk-enrols apartments, vendors, security staff).

Hermetic tests: the parser and the validators.
Live tests (explicit opt-in, throwaway database only):  ESTATEHUB_LIVE_TESTS=1 PGHOST=... pytest test/test_bulk_enroll_hardening.py
"""
import base64
import io
import os
from datetime import date, timedelta

import pandas as pd
import pytest

from app.dash_apps.callbacks import bulk_enroll_callbacks as be

PID = os.getpid()
PW = "Passw0rd!x"


def _xlsx(rows, columns):
    """An .xlsx data URI with REAL numeric cells (what Excel stores when someone types 101 or 9876543210)."""
    buf = io.BytesIO()
    pd.DataFrame(rows, columns=columns).to_excel(buf, index=False)
    return "data:application/vnd.ms-excel;base64," + base64.b64encode(buf.getvalue()).decode()


# ───────────────────────── hermetic ─────────────────────────
def test_numeric_cells_are_read_as_the_text_that_was_typed():
    # A blank cell in the column used to turn the whole column into floats: 101 -> "101.0", 9876543210 -> "9876543210.0".
    up = _xlsx([[101, 9876543210, 12345678], [None, None, None], [102, None, 87654321]], ["flat_number", "mobile", "password"])
    rows = be._parse_upload(up, "f.xlsx")
    assert [r["flat_number"] for r in rows] == ["101", "102"]
    assert rows[0]["mobile"] == "9876543210" and rows[1]["mobile"] == ""
    assert rows[0]["password"] == "12345678"


def test_blank_rows_are_skipped_but_row_numbers_still_match_excel():
    up = _xlsx([["a@x.in"], [None], ["b@x.in"]], ["email"])
    rows = be._parse_upload(up, "f.xlsx")
    assert [n for n, _ in be._numbered(rows)] == [2, 4]              # Excel rows 2 and 4 (row 3 was blank)


def test_na_text_is_not_turned_into_blank():
    rows = be._parse_upload(_xlsx([["NA"]], ["flat_number"]), "f.xlsx")
    assert rows[0]["flat_number"] == "NA"


def test_only_excel_files_and_size_and_row_limits():
    for bad in ("f.csv", "f.xls"):                      # .xls would need xlrd, which is not shipped
        with pytest.raises(ValueError, match="xlsx"):
            be._parse_upload("data:,x", bad)
    big = "data:application/octet-stream;base64," + base64.b64encode(b"0" * (be.MAX_UPLOAD_BYTES + 1)).decode()
    with pytest.raises(ValueError, match="too large"):
        be._parse_upload(big, "f.xlsx")
    with pytest.raises(ValueError, match="not a valid"):
        be._parse_upload("data:x;base64," + base64.b64encode(b"not a zip").decode(), "f.xlsx")
    many = _xlsx([[f"r{i}@x.in"] for i in range(be.MAX_BULK_ROWS + 50)], ["email"])
    assert len(be._parse_upload(many, "f.xlsx")) == be.MAX_BULK_ROWS + 1     # stops reading; the caller's cap then refuses it


@pytest.mark.parametrize("v,ok", [("a@b.in", True), (" A@B.IN ", True), ("a@b", False), ("a b@c.in", False), ("", False), ("x@" + "y" * 100 + ".in", False)])
def test_email_rule(v, ok):
    assert bool(be._valid_email(v)) is ok


@pytest.mark.parametrize("v,out", [("98765 43210", "9876543210"), ("+91-98765-43210", "+919876543210"), ("", None)])
def test_mobile_is_normalised(v, out):
    assert be._clean_mobile(v) == out


@pytest.mark.parametrize("v", ["12345", "98765x3210", "9876543210.0", "+1234567890123456"])
def test_bad_mobile_is_refused(v):
    with pytest.raises(ValueError):
        be._clean_mobile(v)


def test_pan_and_gstin_rules_match_the_single_add_form():
    assert be._clean_pan("abcde1234f") == "ABCDE1234F" and be._clean_pan("") is None
    with pytest.raises(ValueError):
        be._clean_pan("ABCDE12345")
    assert be._clean_gstin("22abcde1234f1z5") == "22ABCDE1234F1Z5"
    with pytest.raises(ValueError):
        be._clean_gstin("SHORT")


# ───────────────────────── live ─────────────────────────
live = pytest.mark.skipif(os.getenv("ESTATEHUB_LIVE_TESTS") != "1", reason="live database tests")


@pytest.fixture(scope="module")
def w():
    from database.db_manager import db
    from app.services import society_service as ss

    sid = ss.create_society_checked({"name": f"BE {PID}", "address": "x", "pan": "ABCDE1234H", "reg_num": "R3",
                                     "reg_cert_hash": "c" * 64, "state": "UP", "constitution": "AOA",
                                     "validity": str(date.today() + timedelta(days=30)), "created_by": 1})
    other = ss.create_society_checked({"name": f"BE2 {PID}", "address": "x", "pan": "ABCDE1234H", "reg_num": "R4",
                                       "reg_cert_hash": "d" * 64, "state": "UP", "constitution": "AOA",
                                       "validity": str(date.today() + timedelta(days=30)), "created_by": 1})

    def flat(s, n, size=900, active=True):
        return db._execute("INSERT INTO apartments (society_id, flat_number, apartment_size, active) VALUES (%s,%s,%s,%s) RETURNING id",
                           (s, n, size, active), fetch_one=True)["id"]

    ids = {"A-101": flat(sid, "A-101"), "A-102": flat(sid, "A-102"), "A-103": flat(sid, "A-103", active=False), "X-1": flat(other, "X-1")}
    yield dict(db=db, sid=sid, other=other, ids=ids)


def _user(w, email):
    return w["db"]._execute("SELECT * FROM users WHERE lower(email)=%s", (email,), fetch_one=True)


@live
def test_vendor_with_a_bad_pan_is_refused_and_a_good_one_is_stored_upper_case(w):
    rows = [{"email": f"v1_{PID}@x.in", "password": PW, "name": "V1", "pan_number": "ABCDE12345"},
            {"email": f"v2_{PID}@x.in", "password": PW, "name": "V2", "pan_number": "abcde1234f", "gstin": "22abcde1234f1z5", "mobile": "98765 43210"}]
    r = be._bulk_insert_vendors(rows, w["sid"], None)
    assert r["success"] == 1 and len(r["failed"]) == 1 and "PAN" in r["failed"][0][1]
    v = w["db"]._execute("SELECT v.* FROM vendors v JOIN users u ON u.linked_id=v.id AND u.role='vendor' WHERE lower(u.email)=%s",
                         (f"v2_{PID}@x.in",), fetch_one=True)
    assert (v["pan_number"], v["gstin"], v["mobile"]) == ("ABCDE1234F", "22ABCDE1234F1Z5", "9876543210")
    assert _user(w, f"v1_{PID}@x.in") is None and not w["db"]._execute(
        "SELECT 1 FROM vendors WHERE society_id=%s AND name='V1'", (w["sid"],), fetch_one=True)   # nothing half-created


@live
def test_image_and_id_columns_in_a_file_are_ignored(w):
    rows = [{"email": f"v3_{PID}@x.in", "password": PW, "name": "V3", "photo": "https://evil.example/t.png",
             "logo": "data:image/svg+xml;base64,AAA", "license": "https://evil.example/l.pdf"},
            {"email": f"g1_{PID}@x.in", "password": PW, "name": "G1", "photo": "https://evil.example/g.png", "id_proof": "https://evil.example/id.png"}]
    assert be._bulk_insert_vendors(rows[:1], w["sid"], None)["success"] == 1
    assert be._bulk_insert_security(rows[1:], w["sid"], None)["success"] == 1
    v = w["db"]._execute("SELECT photo, logo, license FROM vendors v JOIN users u ON u.linked_id=v.id AND u.role='vendor' WHERE lower(u.email)=%s",
                         (f"v3_{PID}@x.in",), fetch_one=True)
    g = w["db"]._execute("SELECT photo, id_proof FROM security_staff s JOIN users u ON u.linked_id=s.id AND u.role='security' WHERE lower(u.email)=%s",
                         (f"g1_{PID}@x.in",), fetch_one=True)
    assert set(v.values()) == {None} and set(g.values()) == {None}


@live
def test_security_salary_and_contact_checks(w):
    base = {"password": PW, "name": "G"}
    rows = [{**base, "email": f"s1_{PID}@x.in", "salary_per_shift": "abc"},
            {**base, "email": f"s2_{PID}@x.in", "salary_per_shift": "-5"},
            {**base, "email": f"s3_{PID}@x.in", "mobile": "12345"},
            {**base, "email": "not-an-email"},
            {**base, "email": f"s5_{PID}@x.in", "salary_per_shift": "650.50", "mobile": "9876543211"}]
    r = be._bulk_insert_security(rows, w["sid"], None)
    assert r["success"] == 1 and [f[0] for f in r["failed"]] == [2, 3, 4, 5]
    s = w["db"]._execute("SELECT salary_per_shift FROM security_staff s JOIN users u ON u.linked_id=s.id AND u.role='security' WHERE lower(u.email)=%s",
                         (f"s5_{PID}@x.in",), fetch_one=True)
    assert str(s["salary_per_shift"]) == "650.50"


@live
def test_rerunning_the_same_file_changes_nothing(w):
    rows = [{"email": f"v9_{PID}@x.in", "password": PW, "name": "V9"}]
    assert be._bulk_insert_vendors(rows, w["sid"], None)["success"] == 1
    again = be._bulk_insert_vendors(rows, w["sid"], None)
    assert again["success"] == 0 and len(again["skipped"]) == 1 and not again["failed"]


@live
def test_an_email_of_another_society_is_refused_not_adopted(w):
    em = f"cross_{PID}@x.in"
    w["db"]._execute("INSERT INTO users (society_id,email,password_hash,role) VALUES (%s,%s,'x','vendor')", (w["other"], em))
    r = be._bulk_insert_vendors([{"email": em.upper(), "password": PW, "name": "C"}], w["sid"], None)
    assert r["success"] == 0 and r["failed"] and "another account" in r["failed"][0][1]


@live
def test_owner_upload_matches_numeric_flats_and_refuses_bad_rows(w):
    ids = w["ids"]
    rows = [{"flat_number": "a 101", "email": f"o1_{PID}@x.in", "password": PW, "owner_name": "Asha", "mobile": "9000000001",
             "owner_photo": "https://evil.example/p.png", "id_proof": "https://evil.example/i.png"},
            {"flat_number": "A-102", "email": "bad-email", "password": PW},
            {"flat_number": "A-103", "email": f"o3_{PID}@x.in", "password": PW},          # inactive flat
            {"flat_number": "X-1", "email": f"o4_{PID}@x.in", "password": PW}]           # another society's flat
    r = be._bulk_insert_apartments(rows, w["sid"], None)
    assert r["success"] == 1 and sorted(f[0] for f in r["failed"]) == [3, 4, 5]
    a = w["db"]._execute("SELECT owner_name, mobile, owner_photo, id_proof FROM apartments WHERE id=%s", (ids["A-101"],), fetch_one=True)
    assert (a["owner_name"], a["mobile"], a["owner_photo"], a["id_proof"]) == ("Asha", "9000000001", None, None)


@live
def test_same_email_on_a_second_flat_is_said_plainly(w):
    r = be._bulk_insert_apartments([{"flat_number": "A-102", "email": f"o1_{PID}@x.in", "password": PW}], w["sid"], None)
    assert r["success"] == 0 and not r["skipped"] and "different flat" in r["failed"][0][1]
    same = be._bulk_insert_apartments([{"flat_number": "A-101", "email": f"o1_{PID}@x.in", "password": PW}], w["sid"], None)
    assert same["skipped"] and not same["failed"]


@live
def test_household_logins_use_the_same_flat_matching_and_reject_a_typo_in_user_type(w, monkeypatch):
    from app.services import undivided_declaration as ud
    monkeypatch.setattr(ud, "status", lambda sid: {"balanced": True, "evidence": True})
    ok = {"flat_number": "a101", "email": f"f1_{PID}@x.in", "password": PW, "name": "Ravi", "user_type": "family", "adult_confirmed": "yes"}
    typo = {**ok, "email": f"f2_{PID}@x.in", "user_type": "famly"}
    inactive = {**ok, "email": f"f3_{PID}@x.in", "flat_number": "A-103"}
    r = be._bulk_insert_apartment_users([ok, typo, inactive], w["sid"], None)
    assert r["success"] == 1 and sorted(f[0] for f in r["failed"]) == [3, 4]
    assert any("user_type" in f[1] for f in r["failed"]) and any("not found" in f[1] for f in r["failed"])
    assert _user(w, f"f1_{PID}@x.in")["user_type"] == "family"


@live
def test_team_roles_report_excel_row_numbers_and_emails(w):
    r = be._bulk_insert_team_role([{"email": "nope", "password": PW, "name": "T"}], w["sid"], None, role_name="staff")
    assert r["failed"][0][0] == 2 and r["failed"][0][2] == "nope"


@live
def test_asset_failures_do_not_leak_database_text(w):
    r = be._bulk_insert_assets([{"asset_name": "Pump", "purchase_date": "31/02/2025", "purchase_value": "1000"}], w["sid"], None)
    assert r["success"] == 0 and r["failed"][0][1] == "A date is not valid - write dates as YYYY-MM-DD."
