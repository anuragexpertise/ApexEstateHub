"""
Live tests for the maker/checker enforcement in database/estatehub.sql (fn_mc_*, the hooks in fn_verify_expense and
fn_receipt_verifier_error, and the reversal trigger), and for its parity with app/security/maker_checker.py.
Every test runs in a transaction that is rolled back.

    ESTATEHUB_LIVE_TESTS=1 PGHOST=127.0.0.1 PGDATABASE=... PGUSER=... pytest test/test_maker_checker_sql_live.py
"""
import datetime as dt
import itertools
import os

import pytest

from app.security import maker_checker as mc
from app.services import maker_checker_service as svc
from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

pytestmark = [pytest.mark.postgres_integration, pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)]
psycopg2 = pytest.importorskip("psycopg2")
extras = pytest.importorskip("psycopg2.extras")

SOC = 1
TODAY = dt.date.today()


class CurDB:
    """Lets the service run on the test's own (rolled-back) transaction."""
    def __init__(self, cur):
        self.cur = cur

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        self.cur.execute(sql, params)
        if fetch_one:
            return self.cur.fetchone()
        if fetch_all:
            return self.cur.fetchall()
        return None


@pytest.fixture()
def cur():
    c = psycopg2.connect(host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
                         user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"),
                         cursor_factory=extras.RealDictCursor)
    k = c.cursor()
    k.execute("SELECT to_regproc('fn_mc_check_error') IS NOT NULL AS ok")
    if not k.fetchone()["ok"]:
        c.close()
        pytest.skip("the maker/checker schema is not installed in this database")
    yield k
    c.rollback()
    c.close()


@pytest.fixture()
def w(cur):
    """The cast of society 1. Core officers become role 'admin', exactly as committee_service.appoint makes them."""
    one = lambda sql, p=(): (cur.execute(sql, p), cur.fetchone())[1]
    g = {}
    for off in ("president", "secretary", "treasurer", "vice_president", "joint_secretary"):
        g[off] = one("SELECT user_id AS id FROM committee_offices WHERE society_id=%s AND office_code=%s AND status='active' LIMIT 1", (SOC, off))["id"]
    cur.execute("UPDATE users SET role='admin' WHERE id = ANY(%s)", ([g["president"], g["secretary"], g["treasurer"]],))
    g["admin"] = one("SELECT id FROM users WHERE society_id=%s AND role='admin' AND linked_id IS NULL AND NOT is_master_admin ORDER BY id LIMIT 1", (SOC,))["id"]
    g["acct"] = one("SELECT id FROM users WHERE society_id=%s AND role='accountant' ORDER BY id LIMIT 1", (SOC,))["id"]
    g["sup"] = one("SELECT id FROM users WHERE society_id=%s AND role='supervisor' ORDER BY id LIMIT 1", (SOC,))["id"]
    g["guard"] = one("SELECT id FROM users WHERE society_id=%s AND role='security' ORDER BY id LIMIT 1", (SOC,))["id"]
    g["owner"] = one("""SELECT u.id FROM users u WHERE u.society_id=%s AND u.role='apartment' AND u.linked_id IS NOT NULL
                         AND NOT EXISTS (SELECT 1 FROM committee_offices o WHERE o.user_id=u.id AND o.status='active')
                         ORDER BY u.id LIMIT 1""", (SOC,))["id"]
    g["repair"] = one("SELECT id FROM accounts WHERE society_id=%s AND drcr_account='Dr' AND id BETWEEN 5100 AND 5199 "
                      "AND NOT EXISTS (SELECT 1 FROM accounts c WHERE c.parent_account_id=accounts.id AND c.id<>accounts.id) ORDER BY id LIMIT 1", (SOC,))["id"]
    g["income"] = one("SELECT a.id FROM accounts a WHERE a.society_id=%s AND a.drcr_account='Cr' AND a.is_active "
                      "AND NOT EXISTS (SELECT 1 FROM accounts c WHERE c.parent_account_id=a.id) ORDER BY a.id LIMIT 1", (SOC,))["id"]
    cur.execute("UPDATE societies SET max_receipt_amount = 10000000 WHERE id=%s", (SOC,))
    return g


def expense(cur, w, by, amount=1500, ref=None):
    cur.execute("SELECT * FROM fn_save_expense(%s,%s,%s,%s,%s,%s,%s,%s::date,%s,NULL,%s,NULL,0,NULL,false,NULL)",
                (SOC, w["repair"], "Plumber", amount, None, "other", "bank", TODAY, by, ref or f"U{by}-{amount}-{id(cur) % 997}"))
    return cur.fetchone()["expense_id"]


def verify(cur, expense_id, user):
    cur.execute("SELECT * FROM fn_verify_expense(%s,%s,NULL,%s)", (expense_id, user, SOC))
    return cur.fetchone()["msg"]


def gate(cur, kind, pk, actor, reason="entered twice by mistake"):
    # a checker's signature needs the one-use password proof the application records after confirming the password
    cur.execute("SELECT fn_mc_record_proof(%s,%s,'reversal',q.id) FROM mc_reversal_requests q "
                "WHERE q.society_id=%s AND q.resource_type=%s AND q.resource_id=%s AND q.status='pending'",
                (SOC, actor, SOC, kind, pk))
    cur.execute("SELECT * FROM fn_mc_reversal_gate(%s,%s,%s,%s,%s)", (SOC, kind, pk, actor, reason))
    r = cur.fetchone()
    return r["proceed"], r["msg"]


def err(cur, maker, checker, activity="expense", action="create", amount=None, subject=None):
    cur.execute("SELECT fn_mc_check_error(%s,%s,%s,'financial',%s,%s,%s,%s) AS e", (SOC, maker, checker, activity, action, amount, subject))
    return cur.fetchone()["e"]


# ── the table: SQL == Python ─────────────────────────────────────────────────────────────────────────────────────
def test_the_sql_table_equals_the_python_table(cur):
    cur.execute("SELECT domain, activity, action, maker_class, checker_classes, signees FROM fn_mc_rules()")
    sql = {(r["domain"], r["activity"], r["action"], r["maker_class"], frozenset(r["checker_classes"]), r["signees"]) for r in cur.fetchall()}
    py = {(r.domain, r.activity, r.action, m, frozenset(r.checkers), r.signees) for r in mc.RULES for m in r.makers}
    assert sql == py


def test_actor_and_check_agree_between_python_and_sql_for_every_pair(cur, w):
    """Every maker x checker x activity x action in society 1, plus a day the Secretary is absent: the pure table (fed by
    the database's own facts) and fn_mc_check_error give the same yes / no."""
    db = CurDB(cur)
    people = {k: w[k] for k in ("admin", "president", "secretary", "treasurer", "vice_president", "joint_secretary",
                                 "acct", "sup", "guard", "owner")}
    for absent_secretary in (False, True):
        if absent_secretary:
            cur.execute("INSERT INTO committee_absences (society_id, office_code, start_date, reason) VALUES (%s,'secretary',CURRENT_DATE,'leave')", (SOC,))
        cur.execute("SELECT unnest(fn_mc_absent_offices(%s)) AS o", (SOC,))
        absent = frozenset(r["o"] for r in cur.fetchall())
        actors = {k: svc.actor_for(SOC, uid, db=db) for k, uid in people.items()}
        for (mk, ck), (activity, action) in itertools.product(itertools.permutations(people, 2),
                                                               itertools.product((mc.RECEIPT, mc.EXPENSE), (mc.CREATE, mc.REVERSE))):
            maker, checker = actors[mk], actors[ck]
            if mc.needs_checker(mc.FINANCIAL, activity, action, maker) is not True:
                continue                                    # 'no checker' rows: the database lets the maker or Core post, Python has no checker
            if mc.rule_for(mc.FINANCIAL, activity, action, maker).signees > 1:
                continue                                    # several signees: covered by the signing tests below
            same_flat = maker.apartment_id and maker.apartment_id == checker.apartment_id
            py = mc.may_check(mc.FINANCIAL, activity, action, maker, checker, absent=absent, primary_available=True)
            sql = err(cur, people[mk], people[ck], activity, action) is None
            assert py == sql, (mk, ck, activity, action, absent_secretary, same_flat)


# ── verifying an expense ─────────────────────────────────────────────────────────────────────────────────────────
def test_an_accountants_expense_is_checked_by_the_treasurer_or_core_never_by_a_supervisor_or_owner(cur, w):
    e = expense(cur, w, w["acct"])
    assert "separation" in verify(cur, e, w["acct"]).lower()
    assert verify(cur, e, w["sup"]).lower().startswith("error")
    assert verify(cur, e, w["treasurer"]).lower().startswith("verified")


def test_an_officers_expense_needs_two_other_core_seats(cur, w):
    e = expense(cur, w, w["secretary"], amount=2500)
    assert "separation" in verify(cur, e, w["secretary"]).lower()
    assert "core" in verify(cur, e, w["acct"]).lower()                       # the Accountant cannot stand in for Core
    first = verify(cur, e, w["president"])
    assert "1 of 2" in first, first
    # the admin login IS the President's seat: it cannot be the second signee
    assert "already signed" in verify(cur, e, w["admin"]).lower()
    assert verify(cur, e, w["treasurer"]).lower().startswith("verified")
    cur.execute("SELECT COUNT(DISTINCT seat) AS n FROM mc_signoffs WHERE resource_type='expenses' AND resource_id=%s", (e,))
    assert cur.fetchone()["n"] == 2


def test_the_makers_own_seat_cannot_sign_from_a_second_login(cur, w):
    e = expense(cur, w, w["president"], amount=2500)            # the President is the maker ...
    assert "seat" in verify(cur, e, w["admin"]).lower()         # ... so the admin login (the same seat) may not sign


def test_above_the_threshold_even_an_accountants_expense_needs_two_core_seats(cur, w):
    cur.execute("INSERT INTO expense_approval_policy (society_id, threshold, min_signers, require_resolution) VALUES (%s,1000,2,false) "
                "ON CONFLICT (society_id) DO UPDATE SET threshold=1000, min_signers=2, require_resolution=false", (SOC,))
    small = expense(cur, w, w["acct"], amount=900)
    assert verify(cur, small, w["treasurer"]).lower().startswith("verified")
    big = expense(cur, w, w["acct"], amount=5000, ref="U-big")
    assert "1 of 2" in verify(cur, big, w["treasurer"])
    assert verify(cur, big, w["president"]).lower().startswith("verified")


def test_a_short_quorum_is_flagged_not_blocked(cur, w):
    cur.execute("UPDATE committee_offices SET status='ended' WHERE society_id=%s AND office_code IN ('treasurer','joint_secretary')", (SOC,))
    e = expense(cur, w, w["secretary"], amount=2500)            # only the President's seat is left besides the maker
    assert verify(cur, e, w["president"]).lower().startswith("verified")
    cur.execute("SELECT 1 FROM compliance_flags WHERE source_table='expenses' AND source_id=%s AND rule_code='MC_QUORUM_SHORT'", (e,))
    assert cur.fetchone()


def test_nothing_applies_before_a_core_office_is_seated(cur, w):
    cur.execute("UPDATE committee_offices SET status='ended' WHERE society_id=%s", (SOC,))
    e = expense(cur, w, w["acct"])
    assert verify(cur, e, w["admin"]).lower().startswith("verified")           # the older rules


# ── deputies and absence ─────────────────────────────────────────────────────────────────────────────────────────
def test_the_joint_secretary_has_the_secretarys_power_only_while_the_secretary_is_absent(cur, w):
    assert err(cur, w["acct"], w["joint_secretary"]) is not None
    cur.execute("INSERT INTO committee_absences (society_id, office_code, start_date, end_date, reason) "
                "VALUES (%s,'secretary',CURRENT_DATE,CURRENT_DATE,'travelling')", (SOC,))
    assert err(cur, w["acct"], w["joint_secretary"]) is None
    cur.execute("UPDATE committee_absences SET start_date=CURRENT_DATE-5, end_date=CURRENT_DATE-1 WHERE society_id=%s", (SOC,))
    assert err(cur, w["acct"], w["joint_secretary"]) is not None               # the absence is over


def test_a_vacant_presidency_lets_the_vice_president_act_and_ends_the_admin_logins_power(cur, w):
    assert err(cur, w["acct"], w["vice_president"]) is not None
    cur.execute("UPDATE committee_offices SET status='ended' WHERE society_id=%s AND office_code='president'", (SOC,))
    assert err(cur, w["acct"], w["vice_president"]) is None
    cur.execute("SELECT fn_mc_effective_offices(%s,%s) AS o", (SOC, w["admin"]))
    assert "president" not in cur.fetchone()["o"]


def test_nobody_from_the_makers_flat_checks(cur, w):
    cur.execute("SELECT linked_id FROM users WHERE id=%s", (w["owner"],))
    apt = cur.fetchone()["linked_id"]
    cur.execute("UPDATE committee_offices SET apartment_id=%s WHERE society_id=%s AND office_code='treasurer'", (apt, SOC))
    cur.execute("UPDATE users SET linked_id=%s WHERE id=%s", (apt, w["treasurer"]))
    assert "conflict of interest" in err(cur, w["owner"], w["treasurer"], "receipt")
    assert err(cur, w["owner"], w["acct"], "receipt") is None
    other = apt + 1000
    assert "conflict of interest" in err(cur, w["guard"], w["treasurer"], "receipt", subject=apt)
    assert err(cur, w["guard"], w["treasurer"], "receipt", subject=other) is None


# ── reversal: request, check, then (and only then) cancel ────────────────────────────────────────────────────────
def pending_receipt(cur, w, by):
    cur.execute("INSERT INTO receipts (society_id, role, receipt_date, acc_id, particulars, amount, mode, status, created_by, user_id) "
                "VALUES (%s,'other',CURRENT_DATE,%s,'gate collection',500,'cash','pending',%s,%s) RETURNING id", (SOC, w["income"], by, by))
    return cur.fetchone()["id"]


def cancel(cur, rid):
    cur.execute("SAVEPOINT c")
    try:
        cur.execute("UPDATE receipts SET status='cancelled' WHERE id=%s", (rid,))
        cur.execute("RELEASE SAVEPOINT c")
        return True
    except psycopg2.Error:
        cur.execute("ROLLBACK TO SAVEPOINT c")
        return False


def test_a_receipt_cannot_be_cancelled_without_an_approved_request(cur, w):
    rid = pending_receipt(cur, w, w["guard"])
    assert not cancel(cur, rid)
    proceed, msg = gate(cur, "receipts", rid, w["acct"])
    assert not proceed and "Reversal requested" in msg
    assert not cancel(cur, rid)                                                 # a request is not an approval
    assert gate(cur, "receipts", rid, w["acct"])[1].startswith("your reversal request")   # the maker cannot approve
    assert gate(cur, "receipts", rid, w["sup"])[0] is False                     # a Supervisor is not a checker
    assert gate(cur, "receipts", rid, w["treasurer"])[0] is True
    assert cancel(cur, rid)
    cur.execute("SELECT status FROM mc_reversal_requests WHERE resource_type='receipts' AND resource_id=%s", (rid,))
    assert cur.fetchone()["status"] == "executed"


def test_an_approval_is_good_for_one_cancel_only(cur, w):
    rid = pending_receipt(cur, w, w["guard"])
    gate(cur, "receipts", rid, w["acct"])
    assert gate(cur, "receipts", rid, w["treasurer"])[0]
    assert cancel(cur, rid)
    other = pending_receipt(cur, w, w["guard"])
    assert not cancel(cur, other)


def test_a_reason_is_required_and_a_rejected_request_cancels_nothing(cur, w):
    rid = pending_receipt(cur, w, w["guard"])
    assert "reason" in gate(cur, "receipts", rid, w["acct"], reason="oops")[1]
    gate(cur, "receipts", rid, w["acct"])
    cur.execute("SELECT id FROM mc_reversal_requests WHERE resource_id=%s AND status='pending'", (rid,))
    req = cur.fetchone()["id"]
    assert svc.reject_reversal(SOC, req, w["treasurer"], "the payer did pay; keep it", db=CurDB(cur)) == (True, "Reversal request refused")
    assert not cancel(cur, rid)
    assert gate(cur, "receipts", rid, w["acct"])[1].startswith("Reversal requested")      # and a fresh request may be raised


def test_an_officers_reversal_needs_two_other_core_seats(cur, w):
    rid = pending_receipt(cur, w, w["secretary"])
    proceed, msg = gate(cur, "receipts", rid, w["secretary"])                    # the Secretary asks to reverse a fine
    assert not proceed and "2 different Core seats" in msg
    assert gate(cur, "receipts", rid, w["acct"])[0] is False                    # Accountant is not Core
    p, m = gate(cur, "receipts", rid, w["president"])
    assert not p and "1 of 2" in m
    assert "already signed" in gate(cur, "receipts", rid, w["admin"])[1]         # admin login = the President's seat
    assert gate(cur, "receipts", rid, w["treasurer"])[0] is True
    assert cancel(cur, rid)


def test_the_expense_reversal_trigger_covers_expenses_too(cur, w):
    e = expense(cur, w, w["acct"])
    cur.execute("SAVEPOINT x")
    with pytest.raises(psycopg2.Error):
        cur.execute("UPDATE expenses SET status='cancelled' WHERE id=%s", (e,))
    cur.execute("ROLLBACK TO SAVEPOINT x")


def test_before_a_core_seat_exists_reversal_is_as_it_was(cur, w):
    cur.execute("UPDATE committee_offices SET status='ended' WHERE society_id=%s", (SOC,))
    rid = pending_receipt(cur, w, w["guard"])
    assert gate(cur, "receipts", rid, w["admin"])[0] is True
    assert cancel(cur, rid)


# ── the service ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_service_declares_absences_only_for_core_and_the_admin_login(cur, w):
    db = CurDB(cur)
    assert svc.declare_absence(SOC, w["owner"], "secretary", TODAY, None, "leave", db=db)[0] is False
    assert svc.declare_absence(SOC, w["president"], "secretary", TODAY, None, "no", db=db)[0] is False        # reason too short
    assert svc.declare_absence(SOC, w["admin"], "secretary", TODAY, TODAY, "medical leave", db=db) == (True, "Absence recorded")
    assert err(cur, w["acct"], w["joint_secretary"]) is None


def test_who_may_check_reads_like_the_table(cur, w):
    db = CurDB(cur)
    acct = svc.actor_for(SOC, w["acct"], db=db)
    assert svc.who_may_check(mc.FINANCIAL, mc.EXPENSE, mc.CREATE, acct, db=db) == "Core (President, Secretary or Treasurer) or Treasurer"
    off = svc.actor_for(SOC, w["secretary"], db=db)
    assert "2 different Core seats" in svc.who_may_check(mc.FINANCIAL, mc.EXPENSE, mc.CREATE, off, db=db)
    assert svc.who_may_check(mc.FINANCIAL, mc.RECEIPT, mc.CREATE, off, db=db) == "nobody (no checker is needed)"


def test_open_reversals_marks_the_stale_ones(cur, w):
    rid = pending_receipt(cur, w, w["guard"])
    gate(cur, "receipts", rid, w["acct"])
    cur.execute("UPDATE mc_reversal_requests SET requested_at = NOW() - INTERVAL '9 days' WHERE resource_id=%s", (rid,))
    rows = svc.open_reversals(SOC, db=CurDB(cur))
    assert rows and rows[0]["stale"] is True
    gate(cur, "receipts", rid, w["treasurer"])
    cur.execute("SELECT 1 FROM compliance_flags WHERE source_table='receipts' AND source_id=%s AND rule_code='MC_STALE_REVERSAL'", (rid,))
    assert cur.fetchone()


# ── the maintenance switch ───────────────────────────────────────────────────────────────────────────────────────
def test_the_maintenance_switch_works_for_one_transaction_and_is_always_audited(cur, w):
    rid = pending_receipt(cur, w, w["guard"])
    assert not cancel(cur, rid)
    cur.execute("SELECT set_config('estatehub.mc_maintenance', 'on', TRUE)")
    assert cancel(cur, rid)
    cur.execute("SELECT 1 FROM audit_events WHERE action='mc_reversal_bypass' AND resource_type='receipts' AND resource_id=%s", (str(rid),))
    assert cur.fetchone()
    cur.execute("SELECT set_config('estatehub.mc_maintenance', 'off', TRUE)")
    other = pending_receipt(cur, w, w["guard"])
    assert not cancel(cur, other)
