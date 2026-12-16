"""
Live tests for the guard-receipt and owner-payment hardening
(the SQL is in database/estatehub.sql).

    ESTATEHUB_LIVE_TESTS=1 PGHOST=... PGDATABASE=... PGUSER=... PGPASSWORD=... pytest test/test_receipt_payment_hardening_live.py

Every test runs inside a transaction that is rolled back.
"""
import os

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

psycopg2 = pytest.importorskip("psycopg2")

pytestmark = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)

SOC = 1


@pytest.fixture()
def cur():
    c = psycopg2.connect(
        host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
        user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"))
    k = c.cursor()
    k.execute("SELECT to_regproc('fn_receipt_verifier_error') IS NOT NULL")
    if not k.fetchone()[0]:
        c.close()
        pytest.skip("receipt/payment hardening is not installed in this database")
    yield k
    c.rollback()
    c.close()


def q1(cur, sql, params=()):
    cur.execute(sql, params)
    r = cur.fetchone()
    return r[0] if r else None


def attempt(cur, sql, params=()):
    """Run a statement inside a savepoint. Returns (True, rows) or (False, error text)."""
    cur.execute("SAVEPOINT a")
    try:
        cur.execute(sql, params)
        rows = cur.fetchall() if cur.description else []
        cur.execute("RELEASE SAVEPOINT a")
        return True, rows
    except psycopg2.Error as e:
        cur.execute("ROLLBACK TO SAVEPOINT a")
        return False, str(e)


@pytest.fixture()
def w(cur):
    """The actors and accounts the tests need, looked up rather than hard-coded."""
    cur.execute("UPDATE societies SET max_receipt_amount = 1000000 WHERE id=%s", (SOC,))
    g = {}
    g["guard"] = q1(cur, "SELECT id FROM users WHERE society_id=%s AND role='security' AND active ORDER BY id LIMIT 1", (SOC,))
    g["guard2"] = q1(cur, "SELECT id FROM users WHERE society_id=%s AND role='security' AND active ORDER BY id OFFSET 1 LIMIT 1", (SOC,))
    g["admin"] = q1(cur, "SELECT id FROM users WHERE society_id=%s AND role='admin' AND active ORDER BY id LIMIT 1", (SOC,))
    g["acct"] = q1(cur, "SELECT id FROM users WHERE society_id=%s AND role='accountant' AND active ORDER BY id LIMIT 1", (SOC,))
    cur.execute("""SELECT u.id, u.linked_id FROM users u
                    WHERE u.society_id=%s AND u.role='apartment' AND u.active AND u.linked_id IS NOT NULL
                      AND NOT EXISTS (SELECT 1 FROM committee_offices o WHERE o.user_id=u.id AND o.status='active'
                                       AND o.office_code IN ('president','vice_president','secretary','joint_secretary','treasurer'))
                    ORDER BY u.id LIMIT 2""", (SOC,))
    (g["owner"], g["apt"]), (g["owner2"], g["apt2"]) = cur.fetchall()
    for off in ("treasurer", "secretary", "joint_secretary"):
        cur.execute("SELECT o.user_id, o.apartment_id FROM committee_offices o WHERE o.society_id=%s AND o.office_code=%s "
                    "AND o.status='active' LIMIT 1", (SOC, off))
        g[off], g[off + "_apt"] = cur.fetchone()
    g["vendor"] = q1(cur, "SELECT id FROM vendors WHERE society_id=%s ORDER BY id LIMIT 1", (SOC,))
    g["acc"] = q1(cur, """SELECT a.id FROM accounts a WHERE a.society_id=%s AND a.drcr_account='Cr' AND a.is_active
                          AND NOT EXISTS (SELECT 1 FROM accounts c WHERE c.parent_account_id = a.id) ORDER BY a.id LIMIT 1""", (SOC,))
    return g


def save(cur, w, *, by, amount=500, mode="cash", role="apartment", entity=None, ref=None, name=None,
         trx=None, particulars="gate collection", day=None):
    return attempt(cur, "SELECT * FROM fn_save_receipt(%s,%s,%s,%s,%s,%s,%s,COALESCE(%s::date, CURRENT_DATE),%s,%s,%s,%s)",
                   (SOC, w["acc"], particulars, amount, entity, role, mode, day, by, ref, trx, name))   # day None = the database's today


# ── G1: what a guard may record ─────────────────────────────────────────────────────────────────
def test_guard_records_a_payment_from_a_flat_and_it_stays_pending(cur, w):
    ok, rows = save(cur, w, by=w["guard"], entity=w["apt"], role="apartment")
    assert ok, rows
    rid, _trx, _j, status, _warn = rows[0]
    assert status == "pending"
    cur.execute("SELECT verifier_policy, provisional_no FROM receipts WHERE id=%s", (rid,))
    policy, prov = cur.fetchone()
    assert policy == "standard"
    assert prov and prov.startswith("PR-")


def test_guard_records_a_visitor_against_the_flat_visited(cur, w):
    ok, rows = save(cur, w, by=w["guard"], entity=w["apt"], role="other", name="Ravi Kumar", amount=100)
    assert ok, rows
    rid = rows[0][0]
    shown = q1(cur, "SELECT entity_name FROM fn_receipts_list(%s,NULL,NULL,NULL) WHERE id=%s", (SOC, rid))
    assert shown.startswith("Visitor: Ravi Kumar")


@pytest.mark.parametrize("role", ["security", "assets", "deposits"])
def test_guard_cannot_record_other_payer_kinds(cur, w, role):
    ok, err = save(cur, w, by=w["guard"], entity=w["apt"], role=role)
    assert not ok and "security guard can record receipts only" in err


def test_guard_must_name_a_payer_and_a_visitor(cur, w):
    ok, err = save(cur, w, by=w["guard"], entity=None, role="apartment")
    assert not ok and "Select the apartment" in err
    ok, err = save(cur, w, by=w["guard"], entity=w["apt"], role="other", name="")
    assert not ok and "visitor" in err.lower()
    ok, err = save(cur, w, by=w["guard"], entity=999999, role="other", name="X Y")
    assert not ok and "apartment visited" in err


def test_guard_cannot_name_a_flat_of_another_society(cur, w):
    ok, err = save(cur, w, by=w["guard"], entity=999999, role="apartment")
    assert not ok and "not a valid apartment" in err


def test_non_cash_needs_a_reference_in_sql(cur, w):
    ok, err = save(cur, w, by=w["guard"], entity=w["apt"], mode="upi")
    assert not ok and "transaction reference is required" in err
    ok, _ = save(cur, w, by=w["guard"], entity=w["apt"], mode="upi", trx="UTR-HARDEN-1")
    assert ok


def test_amount_above_the_society_ceiling_is_refused_in_sql(cur, w):
    cur.execute("UPDATE societies SET max_receipt_amount = 5000 WHERE id=%s", (SOC,))
    ok, err = save(cur, w, by=w["admin"], entity=w["apt"], amount=5000.01)
    assert not ok and "limit" in err


def test_creator_must_belong_to_the_society(cur, w):
    ok, err = save(cur, w, by=999999, entity=w["apt"])
    assert not ok and "not an active member" in err


# ── G2: the s.186 total is per payer, including a visitor who has no entity of their own ────────
def test_splitting_a_visitor_payment_does_not_escape_the_cash_limit(cur, w):
    ok, _ = save(cur, w, by=w["guard"], entity=w["apt"], role="other", name="Ravi  Kumar", amount=150000)
    assert ok
    ok, err = save(cur, w, by=w["guard"], entity=w["apt"], role="other", name="ravi kumar", amount=60000, particulars="second")
    assert not ok and "269ST" in err


def test_a_different_visitor_is_a_different_payer(cur, w):
    assert save(cur, w, by=w["guard"], entity=w["apt"], role="other", name="Ravi Kumar", amount=150000)[0]
    assert save(cur, w, by=w["guard"], entity=w["apt"], role="other", name="Meena Rao", amount=150000, particulars="second visitor")[0]


def test_a_large_anonymous_cash_receipt_must_name_the_payer(cur, w):
    ok, err = save(cur, w, by=w["admin"], entity=None, role="other", amount=15000)
    assert not ok and "must name the payer" in err


def test_a_rejected_receipt_does_not_count_towards_the_cash_total(cur, w):
    ok, rows = save(cur, w, by=w["admin"], entity=w["apt"], role="apartment", amount=150000)
    assert ok
    cur.execute("UPDATE receipts SET status='rejected' WHERE id=%s", (rows[0][0],))
    ok, _ = save(cur, w, by=w["admin"], entity=w["apt"], role="apartment", amount=100000, particulars="after rejection")
    assert ok


# ── G3 / audit ───────────────────────────────────────────────────────────────────────────────────
def test_every_receipt_is_audited_in_sql(cur, w):
    ok, rows = save(cur, w, by=w["guard"], entity=w["apt"])
    assert ok
    n = q1(cur, "SELECT COUNT(*) FROM audit_events WHERE action='receipt_create' AND resource_id=%s", (str(rows[0][0]),))
    assert n == 1


def test_guard_cash_handover_matches_or_is_disputed(cur, w):
    assert save(cur, w, by=w["guard"], entity=w["apt"], amount=300)[0]
    assert save(cur, w, by=w["guard"], entity=w["apt2"], amount=200, particulars="second")[0]
    ok, rows = attempt(cur, "SELECT * FROM fn_guard_cash_handover_submit(%s,%s,CURRENT_DATE,%s,%s)", (SOC, w["guard"], 500, None))
    assert ok, rows
    hid, expected, declared, diff, status = rows[0]
    assert (float(expected), float(diff), status) == (500.0, 0.0, "submitted")
    assert "Success" in q1(cur, "SELECT fn_guard_cash_handover_accept(%s,%s,%s)", (hid, w["admin"], SOC))


def test_guard_cash_handover_with_a_shortfall_is_disputed_and_only_a_verifier_accepts(cur, w):
    assert save(cur, w, by=w["guard"], entity=w["apt"], amount=300)[0]
    ok, rows = attempt(cur, "SELECT * FROM fn_guard_cash_handover_submit(%s,%s,CURRENT_DATE,%s,%s)", (SOC, w["guard"], 250, "short"))
    hid, _e, _d, diff, status = rows[0]
    assert status == "disputed" and float(diff) == -50.0
    assert "Error" in q1(cur, "SELECT fn_guard_cash_handover_accept(%s,%s,%s)", (hid, w["guard"], SOC))
    assert "difference" in q1(cur, "SELECT fn_guard_cash_handover_accept(%s,%s,%s)", (hid, w["admin"], SOC))


def test_only_a_guard_can_submit_a_handover(cur, w):
    ok, err = attempt(cur, "SELECT * FROM fn_guard_cash_handover_submit(%s,%s,CURRENT_DATE,%s,%s)", (SOC, w["owner"], 0, None))
    assert not ok and "security guard" in err


def test_the_guards_own_receipt_list_works(cur, w):
    ok, rows = save(cur, w, by=w["guard"], entity=w["apt"])
    n = q1(cur, "SELECT COUNT(*) FROM fn_receipts_list(%s,NULL,NULL,NULL) WHERE user_id=%s", (SOC, w["guard"]))
    assert n >= 1


# ── O2: owner self-report ────────────────────────────────────────────────────────────────────────
def report(cur, w, amount=1000, mode="upi", ref="UTR-O2-1", owner=None, apt=None):
    return attempt(cur, "SELECT * FROM fn_report_apartment_payment_fifo(%s,%s,%s,%s,%s,%s)",
                   (apt or w["apt"], amount, mode, owner or w["owner"], "maintenance", ref))


def test_owner_non_cash_report_needs_a_reference(cur, w):
    ok, rows = report(cur, w, ref=None)
    assert ok and rows[0][1].startswith("Error") and "reference" in rows[0][1]


def test_owner_report_then_duplicate_reference_is_refused(cur, w):
    ok, rows = report(cur, w)
    assert rows[0][1].startswith("Success")
    ok, rows = report(cur, w, owner=w["owner2"], apt=w["apt2"])
    assert rows[0][1].startswith("Error") and "already been used" in rows[0][1]


def test_owner_cannot_report_for_another_flat(cur, w):
    ok, rows = report(cur, w, owner=w["owner2"], apt=w["apt"], ref="UTR-O2-X")
    assert rows[0][1].startswith("Error") and "not authorized" in rows[0][1]


def test_identical_cash_report_is_refused_twice(cur, w):
    assert report(cur, w, mode="cash", ref=None, amount=700)[1][0][1].startswith("Success")
    assert report(cur, w, mode="cash", ref=None, amount=700)[1][0][1].startswith("Error")


# ── O3: the selective report ─────────────────────────────────────────────────────────────────────
def open_bills(cur, apt):
    cur.execute("SELECT id FROM receivables WHERE entity_id=%s AND role='apartment' AND society_id=%s "
                "AND status IN ('pending','partial') ORDER BY id LIMIT 2", (apt, SOC))
    return [r[0] for r in cur.fetchall()]


def selective(cur, apt, ids, by, trx="UTR-SEL-1"):
    return attempt(cur, "SELECT fn_report_apartment_payment_selective(%s,%s,%s,%s,%s,%s,%s)",
                   (apt, 500, ids, "upi", by, None, trx))


def test_selective_report_by_the_owner_works(cur, w):
    ids = open_bills(cur, w["apt"])
    if not ids:
        pytest.skip("seed has no open bill for this flat")
    ok, rows = selective(cur, w["apt"], ids, w["owner"])
    assert ok, rows


def test_selective_report_refuses_a_user_who_only_shares_the_linked_id(cur, w):
    ids = open_bills(cur, w["apt"])
    if not ids:
        pytest.skip("seed has no open bill for this flat")
    # a guard whose linked_id happens to equal the apartment id used to pass the ownership test
    cur.execute("UPDATE users SET linked_id=%s WHERE id=%s", (w["apt"], w["guard"]))
    ok, err = selective(cur, w["apt"], ids, w["guard"])
    assert not ok and "Unauthorized" in err


def test_selective_report_refuses_another_flats_bills(cur, w):
    ids = open_bills(cur, w["apt2"])
    if not ids:
        pytest.skip("seed has no open bill for the second flat")
    ok, err = selective(cur, w["apt"], ids, w["owner"])
    assert not ok and "not open bills of this apartment" in err


# ── G7: confirm / reject ─────────────────────────────────────────────────────────────────────────
def pending_report(cur, w):
    rows = report(cur, w, ref="UTR-CONF-1")[1]
    assert rows[0][1].startswith("Success"), rows
    return rows[0][0]


def test_confirm_refuses_a_non_verifier_and_accepts_an_admin(cur, w):
    rid = pending_report(cur, w)
    assert "Error" in q1(cur, "SELECT fn_confirm_apartment_self_payment(%s,%s,NULL)", (rid, w["owner2"]))
    assert "Error" in q1(cur, "SELECT fn_confirm_apartment_self_payment(%s,%s,NULL)", (rid, w["guard"]))
    assert "Success" in q1(cur, "SELECT fn_confirm_apartment_self_payment(%s,%s,NULL)", (rid, w["admin"]))


def test_confirm_with_a_cash_override_is_tested_against_the_cash_limit(cur, w):
    rows = report(cur, w, amount=250000, ref="UTR-BIG-1")[1]
    rid = rows[0][0]
    msg = q1(cur, "SELECT fn_confirm_apartment_self_payment(%s,%s,'cash')", (rid, w["admin"]))
    assert msg.startswith("Error") and "269ST" in msg


def test_reject_checks_the_verifier_the_reason_and_the_cap(cur, w):
    rid = pending_report(cur, w)
    assert "Error" in q1(cur, "SELECT fn_reject_apartment_self_payment('receipt',%s,%s,0,NULL)", (str(rid), w["owner2"]))
    assert "reason" in q1(cur, "SELECT fn_reject_apartment_self_payment('receipt',%s,%s,100,NULL)", (str(rid), w["admin"]))
    assert "cannot exceed" in q1(cur, "SELECT fn_reject_apartment_self_payment('receipt',%s,%s,99999,'bounced')", (str(rid), w["admin"]))
    assert "cannot be negative" in q1(cur, "SELECT fn_reject_apartment_self_payment('receipt',%s,%s,-5,'x')", (str(rid), w["admin"]))
    assert "Success" in q1(cur, "SELECT fn_reject_apartment_self_payment('receipt',%s,%s,100,'cheque bounced')", (str(rid), w["admin"]))
    assert q1(cur, "SELECT status FROM receipts WHERE id=%s", (rid,)) == "rejected"
    assert q1(cur, "SELECT COUNT(*) FROM audit_events WHERE action='self_payment_reject' AND resource_id=%s", (str(rid),)) == 1


# ── O4: an office-bearer's own flat is verified by the officers ──────────────────────────────────
def test_admin_paying_their_own_flat_raises_a_pending_officer_receipt(cur, w):
    cur.execute("UPDATE users SET linked_id=%s WHERE id=%s", (w["apt"], w["admin"]))
    cur.execute("SELECT * FROM fn_pay_apartment_dues_fifo(%s,%s,'cash',%s,'own flat')", (w["apt"], 1000, w["admin"]))
    trx, allocated, _un, _j, rid = cur.fetchone()
    assert trx is None and float(allocated) == 0 and rid
    assert q1(cur, "SELECT verifier_policy FROM receipts WHERE id=%s", (rid,)) == "officer"
    assert q1(cur, "SELECT status FROM receipts WHERE id=%s", (rid,)) == "pending"
    # not the accountant, not the admin who raised it ...
    assert "treasurer, secretary or joint secretary" in q1(cur, "SELECT fn_confirm_apartment_self_payment(%s,%s,NULL)", (rid, w["acct"]))
    assert "own flat" in q1(cur, "SELECT fn_confirm_apartment_self_payment(%s,%s,NULL)", (rid, w["admin"]))
    # ... the officers
    assert "Success" in q1(cur, "SELECT fn_confirm_apartment_self_payment(%s,%s,NULL)", (rid, w["treasurer"]))


def test_admin_paying_someone_elses_flat_still_posts_directly(cur, w):
    cur.execute("SELECT * FROM fn_pay_apartment_dues_fifo(%s,%s,'cash',%s,'other flat')", (w["apt"], 1000, w["admin"]))
    trx, *_rest = cur.fetchone()
    assert trx is not None


def test_a_receipt_raised_by_the_treasurer_goes_to_the_secretary_or_joint_secretary(cur, w):
    ok, rows = save(cur, w, by=w["treasurer"], entity=w["treasurer_apt"], role="apartment", amount=800)
    assert ok, rows
    rid = rows[0][0]
    assert q1(cur, "SELECT verifier_policy FROM receipts WHERE id=%s", (rid,)) == "officer"
    cur.execute("SELECT fn_receipt_verifier_error(%s,%s,%s,'officer',%s)", (SOC, w["treasurer"], w["treasurer"], rid))
    assert "separation of duties" in cur.fetchone()[0]
    cur.execute("SELECT fn_receipt_verifier_error(%s,%s,%s,'officer',%s)", (SOC, w["acct"], w["treasurer"], rid))
    assert "treasurer, secretary or joint secretary" in cur.fetchone()[0]
    cur.execute("SELECT fn_receipt_verifier_error(%s,%s,%s,'officer',%s)", (SOC, w["secretary"], w["treasurer"], rid))
    assert cur.fetchone()[0] is None
    # the Joint Secretary has the Secretary's powers only while the Secretary is absent (maker/checker deputy rule)
    cur.execute("SELECT fn_receipt_verifier_error(%s,%s,%s,'officer',%s)", (SOC, w["joint_secretary"], w["treasurer"], rid))
    assert cur.fetchone()[0] is not None
    cur.execute("INSERT INTO committee_absences (society_id, office_code, start_date, reason) VALUES (%s,'secretary',CURRENT_DATE,'on leave')", (SOC,))
    cur.execute("SELECT fn_receipt_verifier_error(%s,%s,%s,'officer',%s)", (SOC, w["joint_secretary"], w["treasurer"], rid))
    assert cur.fetchone()[0] is None


def test_an_ordinary_owner_payment_is_still_verified_by_the_admin(cur, w):
    ok, rows = save(cur, w, by=w["owner"], entity=w["apt"], role="apartment", amount=400)
    assert ok
    assert q1(cur, "SELECT verifier_policy FROM receipts WHERE id=%s", (rows[0][0],)) == "standard"


def test_the_officer_rule_falls_back_when_no_officer_is_seated(cur, w):
    cur.execute("UPDATE committee_offices SET term_end = CURRENT_DATE - 1 "
                "WHERE society_id=%s AND office_code IN ('treasurer','secretary','joint_secretary')", (SOC,))
    # nobody eligible is seated: the standard admin / accountant rule applies instead of locking the receipt for ever
    cur.execute("SELECT fn_receipt_verifier_error(%s,%s,%s,'officer',NULL)", (SOC, w["acct"], w["owner"]))
    assert cur.fetchone()[0] is None
    cur.execute("SELECT fn_receipt_verifier_error(%s,%s,%s,'officer',NULL)", (SOC, w["owner2"], w["owner"]))
    assert "admin or accountant" in cur.fetchone()[0]


# ── O1: the society's UPI handle ─────────────────────────────────────────────────────────────────
def test_only_an_admin_sets_the_upi_handle_and_it_must_be_valid(cur, w):
    assert "Error" in q1(cur, "SELECT fn_set_society_upi(%s,%s,'soc@okbank','Society')", (SOC, w["owner"]))
    assert "valid UPI" in q1(cur, "SELECT fn_set_society_upi(%s,%s,'not a vpa','Society')", (SOC, w["admin"]))
    assert "Success" in q1(cur, "SELECT fn_set_society_upi(%s,%s,'soc@okbank','Society')", (SOC, w["admin"]))
    assert q1(cur, "SELECT upi_vpa FROM societies WHERE id=%s", (SOC,)) == "soc@okbank"
