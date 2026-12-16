"""
fn_todo_tasks(society, user): who is asked to do what. Every test runs in a transaction that is rolled back.
(the SQL is in database/estatehub.sql)
"""
import os

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

psycopg2 = pytest.importorskip("psycopg2")
pytestmark = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)

SOC = 1


@pytest.fixture()
def cur():
    c = psycopg2.connect(host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
                         user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"))
    k = c.cursor()
    k.execute("SELECT to_regproc('fn_todo_tasks') IS NOT NULL")
    if not k.fetchone()[0]:
        c.close()
        pytest.skip("To Do Tasks is not installed in this database (reset from estatehub.sql)")
    yield k
    c.rollback()
    c.close()


def q1(cur, sql, params=()):
    cur.execute(sql, params)
    r = cur.fetchone()
    return r[0] if r else None


def db_today(cur):
    """The database's own CURRENT_DATE: what the SQL compares against. Python's date.today() can differ from it near
    midnight or across time zones, which made these tests fail depending on when and where they ran."""
    return q1(cur, "SELECT CURRENT_DATE::text")


def tasks(cur, user):
    cur.execute("SELECT task_key, task_type, action_key, title, detail, amount, priority FROM fn_todo_tasks(%s,%s) "
                "ORDER BY priority, created_at, task_key", (SOC, user))
    return cur.fetchall()


def keys(cur, user):
    return {t[0] for t in tasks(cur, user)}


@pytest.fixture()
def w(cur):
    g = {}
    one = lambda sql, p=(): q1(cur, sql, p)  # noqa: E731
    g["admin"] = one("SELECT id FROM users WHERE society_id=%s AND role='admin' AND active ORDER BY id LIMIT 1", (SOC,))
    g["acct"] = one("SELECT id FROM users WHERE society_id=%s AND role='accountant' AND active LIMIT 1", (SOC,))
    g["guard"] = one("SELECT id FROM users WHERE society_id=%s AND role='security' AND active ORDER BY id LIMIT 1", (SOC,))
    cur.execute("""SELECT u.id, u.linked_id FROM users u WHERE u.society_id=%s AND u.role='apartment' AND u.active AND u.user_type='owner'
                      AND u.linked_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM committee_offices o WHERE o.user_id=u.id)
                    ORDER BY u.id LIMIT 2""", (SOC,))
    (g["owner"], g["apt"]), (g["owner2"], g["apt2"]) = cur.fetchall()
    for off in ("treasurer", "secretary", "joint_secretary"):
        cur.execute("SELECT o.user_id, o.apartment_id FROM committee_offices o WHERE o.society_id=%s AND o.office_code=%s AND o.status='active' LIMIT 1", (SOC, off))
        g[off], g[off + "_apt"] = cur.fetchone()
    g["acc"] = one("""SELECT a.id FROM accounts a WHERE a.society_id=%s AND a.drcr_account='Cr' AND a.is_active
                      AND NOT EXISTS (SELECT 1 FROM accounts c WHERE c.parent_account_id=a.id) ORDER BY a.id LIMIT 1""", (SOC,))
    cur.execute("SELECT set_config('estatehub.mc_maintenance', 'on', TRUE)")      # a bulk clean-up is maintenance, not a reversal
    cur.execute("UPDATE receipts SET status='cancelled' WHERE society_id=%s AND status='pending'", (SOC,))   # a clean slate
    cur.execute("SELECT set_config('estatehub.mc_maintenance', 'off', TRUE)")
    cur.execute("UPDATE receivables SET status='pending', reported_amount=NULL WHERE society_id=%s AND status='unverified'", (SOC,))
    return g


def raise_receipt(cur, w, by, entity, role="apartment", amount=700, mode="cash", name=None, particulars="t", trx=None):
    cur.execute("SELECT receipt_id FROM fn_save_receipt(%s,%s,%s,%s,%s,%s,%s,CURRENT_DATE,%s,NULL,%s,%s)",
                (SOC, w["acc"], particulars, amount, entity, role, mode, by, trx, name))
    return cur.fetchone()[0]


# ── who is asked to verify what ──────────────────────────────────────────────────────────────────
def test_an_admin_is_asked_to_verify_a_guards_receipt_and_oldest_aged_ones_are_high_priority(cur, w):
    rid = raise_receipt(cur, w, w["guard"], w["apt"])
    t = {x[0]: x for x in tasks(cur, w["admin"])}
    assert f"receipt:{rid}" in t and t[f"receipt:{rid}"][2] == "verify" and t[f"receipt:{rid}"][6] == 2
    cur.execute("UPDATE receipts SET created_at = NOW() - INTERVAL '30 hours' WHERE id=%s", (rid,))
    assert {x[0]: x for x in tasks(cur, w["admin"])}[f"receipt:{rid}"][6] == 1


def test_nobody_else_is_asked_to_verify_it(cur, w):
    rid = raise_receipt(cur, w, w["guard"], w["apt"])
    for who in ("guard", "owner", "owner2", "acct"):
        assert f"receipt:{rid}" not in keys(cur, w[who]), who


def test_an_owners_payment_report_is_titled_as_one(cur, w):
    cur.execute("SELECT receipt_id FROM fn_report_apartment_payment_fifo(%s,%s,'upi',%s,'maintenance','UTR-TODO-1')", (w["apt"], 900, w["owner"]))
    rid = cur.fetchone()[0]
    t = {x[0]: x for x in tasks(cur, w["admin"])}[f"receipt:{rid}"]
    assert t[1] == "verify_owner_payment" and "UTR-TODO-1" in t[4] and float(t[5]) == 900.0


def _secretary_absent(cur):
    cur.execute("INSERT INTO committee_absences (society_id, office_code, start_date, reason) VALUES (%s,'secretary',CURRENT_DATE,'on leave')", (SOC,))


def test_a_receipt_for_an_office_bearers_flat_goes_to_the_officers_not_the_admin(cur, w):
    rid = raise_receipt(cur, w, w["treasurer"], w["treasurer_apt"])
    assert f"receipt:{rid}" not in keys(cur, w["admin"])
    assert f"receipt:{rid}" in keys(cur, w["secretary"])
    assert f"receipt:{rid}" not in keys(cur, w["joint_secretary"])     # a deputy only while the Secretary is absent
    _secretary_absent(cur)
    assert f"receipt:{rid}" in keys(cur, w["joint_secretary"])
    assert f"receipt:{rid}" not in keys(cur, w["treasurer"])           # never their own


def test_a_receipt_raised_by_an_admin_for_their_own_flat_goes_to_all_three_officers(cur, w):
    cur.execute("UPDATE users SET linked_id=%s WHERE id=%s", (w["apt"], w["admin"]))
    cur.execute("SELECT receipt_id FROM fn_pay_apartment_dues_fifo(%s,%s,'cash',%s,'own flat')", (w["apt"], 500, w["admin"]))
    rid = cur.fetchone()[0]
    for officer in ("treasurer", "secretary"):
        assert f"receipt:{rid}" in keys(cur, w[officer]), officer
    assert f"receipt:{rid}" not in keys(cur, w["joint_secretary"])     # a deputy only while the Secretary is absent
    _secretary_absent(cur)
    assert f"receipt:{rid}" in keys(cur, w["joint_secretary"])
    assert f"receipt:{rid}" not in keys(cur, w["admin"])


def test_every_task_listed_is_one_the_user_may_actually_verify(cur, w):
    """The list must never offer something the verify rule would refuse."""
    raise_receipt(cur, w, w["guard"], w["apt"], particulars="a")
    raise_receipt(cur, w, w["treasurer"], w["treasurer_apt"], particulars="b")
    cur.execute("SELECT receipt_id FROM fn_report_apartment_payment_fifo(%s,%s,'upi',%s,'m','UTR-TODO-2')", (w["apt2"], 400, w["owner2"]))
    for who in ("admin", "treasurer", "secretary", "joint_secretary", "owner", "guard", "acct"):
        for key, *_ in tasks(cur, w[who]):
            if key.startswith("receipt:"):
                cur.execute("SELECT r.society_id, r.created_by, r.verifier_policy FROM receipts r WHERE r.id=%s", (int(key.split(":")[1]),))
                soc, creator, policy = cur.fetchone()
                assert q1(cur, "SELECT fn_receipt_verifier_error(%s,%s,%s,%s,NULL)", (soc, w[who], creator, policy)) is None, (who, key)


def test_an_accountant_has_no_verification_tasks_because_the_app_lets_only_the_admin_verify(cur, w):
    raise_receipt(cur, w, w["guard"], w["apt"])
    assert not [k for k in keys(cur, w["acct"]) if k.startswith(("receipt:", "billgroup:", "handover:"))]


def test_a_paid_or_rejected_receipt_leaves_the_list(cur, w):
    rid = raise_receipt(cur, w, w["guard"], w["apt"])
    assert f"receipt:{rid}" in keys(cur, w["admin"])
    cur.execute("SELECT fn_reject_apartment_self_payment('receipt',%s,%s,0,NULL)", (str(rid), w["admin"]))
    assert f"receipt:{rid}" not in keys(cur, w["admin"])


# ── the guard's cash ─────────────────────────────────────────────────────────────────────────────
def test_a_guard_is_asked_to_hand_over_cash_without_being_told_the_total(cur, w):
    raise_receipt(cur, w, w["guard"], w["apt"], amount=300)
    raise_receipt(cur, w, w["guard"], w["apt2"], amount=200, particulars="two")
    mine = [t for t in tasks(cur, w["guard"]) if t[1] == "submit_handover"]
    assert len(mine) == 1 and mine[0][0] == f"handover_day:{db_today(cur)}" and mine[0][5] is None and "2 cash receipt" in mine[0][4]
    assert "500" not in mine[0][3] + mine[0][4]


def test_a_handover_moves_the_task_from_the_guard_to_the_admin(cur, w):
    raise_receipt(cur, w, w["guard"], w["apt"], amount=300)
    cur.execute("SELECT handover_id, status FROM fn_guard_cash_handover_submit(%s,%s,%s,%s,NULL)", (SOC, w["guard"], db_today(cur), 250))
    hid, status = cur.fetchone()
    assert status == "disputed"
    assert not [t for t in tasks(cur, w["guard"]) if t[1] == "submit_handover"]
    t = {x[0]: x for x in tasks(cur, w["admin"])}[f"handover:{hid}"]
    assert t[1] == "accept_handover" and t[6] == 1 and "expected Rs 300" in t[4] and "declared Rs 250" in t[4]
    assert q1(cur, "SELECT fn_guard_cash_handover_accept(%s,%s,%s)", (hid, w["admin"], SOC)).startswith("Success")
    assert f"handover:{hid}" not in keys(cur, w["admin"])


def test_a_guard_who_took_no_cash_has_no_handover_task(cur, w):
    raise_receipt(cur, w, w["guard"], w["apt"], amount=300, mode="upi", trx="UTR-NOCASH-1", particulars="upi")
    assert not [t for t in tasks(cur, w["guard"]) if t[1] == "submit_handover"]


def test_an_old_shift_is_high_priority_and_only_the_last_fortnight_is_asked_for(cur, w):
    rid = raise_receipt(cur, w, w["guard"], w["apt"], amount=100, particulars="old")
    cur.execute("UPDATE receipts SET receipt_date = CURRENT_DATE - 3 WHERE id=%s", (rid,))
    t = [x for x in tasks(cur, w["guard"]) if x[1] == "submit_handover"]
    assert len(t) == 1 and t[0][6] == 1
    cur.execute("UPDATE receipts SET receipt_date = CURRENT_DATE - 30 WHERE id=%s", (rid,))
    assert not [x for x in tasks(cur, w["guard"]) if x[1] == "submit_handover"]


# ── the others ───────────────────────────────────────────────────────────────────────────────────
def test_an_owner_with_overdue_bills_is_asked_to_pay_and_a_tenant_is_not(cur, w):
    cur.execute("""UPDATE receivables SET due_date = CURRENT_DATE - 10, status='pending'
                    WHERE society_id=%s AND entity_id=%s AND role='apartment' AND id = (SELECT MIN(id) FROM receivables WHERE society_id=%s AND entity_id=%s AND role='apartment')""",
                (SOC, w["apt"], SOC, w["apt"]))
    t = [x for x in tasks(cur, w["owner"]) if x[1] == "pay_dues"]
    assert len(t) == 1 and t[0][0] == f"dues:{w['apt']}" and float(t[0][5]) > 0 and t[0][2] == "pay_dues"
    cur.execute("UPDATE users SET user_type='tenant' WHERE id=%s", (w["owner"],))
    assert not [x for x in tasks(cur, w["owner"]) if x[1] == "pay_dues"]


def test_an_admin_is_asked_to_accept_then_resolve_a_concern(cur, w):
    cur.execute("INSERT INTO concerns (society_id, status) VALUES (%s,'assigned') RETURNING id", (SOC,))
    cid = cur.fetchone()[0]
    cur.execute("INSERT INTO concerns_assigns (concern_id, society_id, role, entity_id, status) VALUES (%s,%s,'ADM',%s,'assigned')",
                (cid, SOC, w["admin"]))
    t = {x[0]: x for x in tasks(cur, w["admin"])}[f"concern:{cid}"]
    assert t[3].startswith("Accept") and t[2] == "open"
    cur.execute("UPDATE concerns_assigns SET status='accepted' WHERE concern_id=%s AND role='ADM'", (cid,))
    assert {x[0]: x for x in tasks(cur, w["admin"])}[f"concern:{cid}"][3].startswith("Resolve")
    cur.execute("UPDATE concerns_assigns SET status='resolved' WHERE concern_id=%s AND role='ADM'", (cid,))
    assert f"concern:{cid}" not in keys(cur, w["admin"])
    assert f"concern:{cid}" not in keys(cur, w["acct"])


def test_the_upi_nudge_is_for_the_admin_only_and_goes_once_it_is_set(cur, w):
    cur.execute("UPDATE societies SET upi_vpa=NULL WHERE id=%s", (SOC,))
    assert "setup:upi" in keys(cur, w["admin"])
    assert "setup:upi" not in keys(cur, w["owner"]) and "setup:upi" not in keys(cur, w["guard"])
    assert q1(cur, "SELECT fn_set_society_upi(%s,%s,'soc@okbank','Society')", (SOC, w["admin"])).startswith("Success")
    assert "setup:upi" not in keys(cur, w["admin"])


def test_a_user_of_another_society_or_an_inactive_one_gets_nothing(cur, w):
    cur.execute("SELECT COUNT(*) FROM fn_todo_tasks(%s,%s)", (SOC + 99, w["admin"]))
    assert cur.fetchone()[0] == 0
    cur.execute("UPDATE users SET active=FALSE WHERE id=%s", (w["admin"],))
    assert tasks(cur, w["admin"]) == []
    cur.execute("SELECT COUNT(*) FROM fn_todo_tasks(%s,%s)", (SOC, 999999))
    assert cur.fetchone()[0] == 0


# ── a penalty is a charge on a flat ──────────────────────────────────────────────────────────────
def test_a_bounce_penalty_is_refused_on_anything_but_a_flats_payment(cur, w):
    cur.execute("SELECT id FROM vendors WHERE society_id=%s ORDER BY id LIMIT 1", (SOC,))
    ven = cur.fetchone()[0]
    rid = raise_receipt(cur, w, w["guard"], ven, role="vendor", amount=400, particulars="vendor fee")
    msg = q1(cur, "SELECT fn_reject_apartment_self_payment('receipt',%s,%s,50,'bounced')", (str(rid), w["admin"]))
    assert msg.startswith("Error") and "flat" in msg
    assert q1(cur, "SELECT status FROM receipts WHERE id=%s", (rid,)) == "pending"       # nothing was half-done
    assert q1(cur, "SELECT fn_reject_apartment_self_payment('receipt',%s,%s,0,NULL)", (str(rid), w["admin"])).startswith("Success")
    rid2 = raise_receipt(cur, w, w["guard"], w["apt"], amount=401, particulars="flat fee")
    assert q1(cur, "SELECT fn_reject_apartment_self_payment('receipt',%s,%s,50,'bounced')", (str(rid2), w["admin"])).startswith("Success")
