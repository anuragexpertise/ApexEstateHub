"""
Live regression tests for the admin expense-creation review (fn_save_expense / fn_verify_expense and the Python
helpers that depend on them). Every test runs in a transaction that is rolled back.

    ESTATEHUB_LIVE_TESTS=1 PGHOST=127.0.0.1 PGDATABASE=... PGUSER=... pytest test/test_expense_creation_hardening_live.py

Finding ids (EXP-H1 ...) refer to the "Admin Expense Creation Review" report.
"""
import datetime as dt
import os
import uuid
from decimal import Decimal

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

pytestmark = [pytest.mark.postgres_integration, pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)]
psycopg2 = pytest.importorskip("psycopg2")
extras = pytest.importorskip("psycopg2.extras")

SOC = 1
TODAY = dt.date.today()
SAVE = "SELECT * FROM fn_save_expense(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"


@pytest.fixture()
def cur():
    c = psycopg2.connect(host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
                         user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"),
                         cursor_factory=extras.RealDictCursor)
    k = c.cursor()
    k.execute("SELECT to_regprocedure('fn_verify_expense(integer,integer,character varying,integer)') IS NOT NULL AS ok")
    if not k.fetchone()["ok"]:
        c.close()
        pytest.skip("the expense-hardening schema (alter_001_expense_hardening.sql) is not installed in this database")
    yield k
    c.rollback()
    c.close()


@pytest.fixture()
def ctx(cur):
    one = lambda sql, p=(): (cur.execute(sql, p), cur.fetchone())[1]
    admin = one("SELECT id FROM users WHERE society_id=%s AND role='admin' ORDER BY id LIMIT 1", (SOC,))["id"]
    acct = one("SELECT id FROM users WHERE society_id=%s AND role='accountant' ORDER BY id LIMIT 1", (SOC,))["id"]
    repair = one("SELECT id FROM accounts WHERE society_id=%s AND drcr_account='Dr' AND id BETWEEN 5100 AND 5199 "
                 "AND NOT EXISTS (SELECT 1 FROM accounts c WHERE c.parent_account_id=accounts.id AND c.id<>accounts.id) "
                 "ORDER BY id LIMIT 1", (SOC,))["id"]
    bank = one("SELECT primary_bank_account_id AS id FROM societies WHERE id=%s", (SOC,))["id"]
    cr = one("SELECT id FROM accounts WHERE society_id=%s AND drcr_account='Cr' ORDER BY id LIMIT 1", (SOC,))["id"]
    group = one("SELECT parent_account_id AS id FROM accounts WHERE id=%s", (repair,))["id"]
    # a second, ACTIVE society with its own admin, vendor and expense account
    tag = uuid.uuid4().hex[:8]
    soc2 = one("INSERT INTO societies(name) VALUES (%s) RETURNING id", (f"Rival Heights {tag}",))["id"]
    admin2 = one("INSERT INTO users(email,password_hash,role,society_id) VALUES (%s,'x','admin',%s) RETURNING id", (f"admin@{tag}.test", soc2))["id"]
    vendor2 = one("INSERT INTO vendors(society_id,business_name) VALUES (%s,'Rival Vendor') RETURNING id", (soc2,))["id"]
    acc2 = one("INSERT INTO accounts(society_id,name,drcr_account,is_active) VALUES (%s,'Rival Repairs','Dr',true) RETURNING id", (soc2,))["id"]
    cur.execute("UPDATE societies SET onboarding_state='active' WHERE id=%s", (soc2,))
    return dict(admin=admin, accountant=acct, repair=repair, bank=bank, cr=cr, group=group,
                soc2=soc2, admin2=admin2, vendor2=vendor2, acc2=acc2)


def save(cur, ctx, acc=None, part="Plumber", amt=1500, mode="bank", ref=None, ent=None, role="other",
         by=None, date=None, soc=SOC, tds=0, sec=None):
    cur.execute(SAVE, (soc, acc or ctx["repair"], part, amt, ent, role, mode, date or TODAY, by or ctx["admin"],
                       None, ref if ref is not None else f"U{abs(hash((part, amt, mode, ent))) % 10**8}", None, tds, sec, False, None))
    return cur.fetchone()


def refused(cur, ctx, match, **kw):
    cur.execute("SAVEPOINT s")
    with pytest.raises(psycopg2.Error) as ei:
        save(cur, ctx, **kw)
    cur.execute("ROLLBACK TO SAVEPOINT s")
    assert match.lower() in str(ei.value).lower(), str(ei.value)


def verify(cur, expense_id, user, mode=None, soc=SOC):
    cur.execute("SELECT * FROM fn_verify_expense(%s,%s,%s,%s)", (expense_id, user, mode, soc))
    return cur.fetchone()["msg"]


# ── EXP-H1: verification is scoped to the caller's society ───────────────────────────────────────────────────────
def test_h1_other_societys_expense_cannot_be_verified(cur, ctx):
    r = save(cur, ctx, acc=ctx["acc2"], soc=ctx["soc2"], by=ctx["admin2"], mode="bank", ref="U-X")
    msg = verify(cur, r["expense_id"], ctx["admin"], soc=SOC)          # society 1's admin, society 1's session
    assert msg.lower().startswith("error"), msg
    cur.execute("SELECT status FROM expenses WHERE id=%s", (r["expense_id"],))
    assert cur.fetchone()["status"] == "pending"
    cur.execute("SELECT count(*) AS n FROM transactions WHERE source_table='expenses' AND source_id=%s", (r["expense_id"],))
    assert cur.fetchone()["n"] == 0


def test_h1_verifier_must_belong_to_the_society(cur, ctx):
    r = save(cur, ctx)
    assert verify(cur, r["expense_id"], ctx["admin2"]).lower().startswith("error")


# ── EXP-H2: maker-checker ────────────────────────────────────────────────────────────────────────────────────────
def test_h2_creator_cannot_verify_own_expense(cur, ctx):
    # maker/checker table: an Accountant's expense is checked by the Treasurer or Core (the admin login is the President's seat)
    r = save(cur, ctx, by=ctx["accountant"])
    msg = verify(cur, r["expense_id"], ctx["accountant"])
    assert "separation of duties" in msg.lower(), msg
    assert verify(cur, r["expense_id"], ctx["admin"]).lower().startswith("verified")


def test_h2_an_officers_own_expense_needs_two_other_core_seats(cur, ctx):
    # a President / Secretary / Treasurer as maker (here the society admin login = the President's seat)
    r = save(cur, ctx)
    assert "separation of duties" in verify(cur, r["expense_id"], ctx["admin"]).lower()
    assert "core" in verify(cur, r["expense_id"], ctx["accountant"]).lower()        # the Accountant cannot stand in for Core


def test_h2_sole_verifier_may_but_is_flagged(cur, ctx):
    # before any Core office is seated (onboarding) the older rule applies: the sole admin may self-verify, flagged
    cur.execute("UPDATE committee_offices SET status='ended', ended_at=NOW() WHERE society_id=%s", (SOC,))
    cur.execute("UPDATE users SET active=false WHERE society_id=%s AND id<>%s AND role IN ('admin','accountant')", (SOC, ctx["admin"]))
    r = save(cur, ctx)
    assert verify(cur, r["expense_id"], ctx["admin"]).lower().startswith("verified")
    cur.execute("SELECT 1 FROM compliance_flags WHERE source_table='expenses' AND source_id=%s AND rule_code='SELF_VERIFIED_EXPENSE'", (r["expense_id"],))
    assert cur.fetchone()


# ── EXP-M1: account rules ────────────────────────────────────────────────────────────────────────────────────────
def test_m1_account_rules(cur, ctx):
    refused(cur, ctx, "society bank account", acc=ctx["bank"])
    refused(cur, ctx, "Cr account", acc=ctx["cr"], part="income acct")
    refused(cur, ctx, "group account", acc=ctx["group"], part="group acct")
    cur.execute("UPDATE accounts SET is_active=false WHERE id=%s", (ctx["repair"],))
    refused(cur, ctx, "inactive", part="inactive acct")


# ── EXP-M5: payee and creator belong to the society ──────────────────────────────────────────────────────────────
def test_m5_tenancy(cur, ctx):
    refused(cur, ctx, "not a valid vendor", ent=ctx["vendor2"], role="vendor", part="foreign payee")
    refused(cur, ctx, "cannot record expenses", by=ctx["admin2"], part="foreign creator")


# ── EXP-M6: duplicates ───────────────────────────────────────────────────────────────────────────────────────────
def test_m6_duplicates(cur, ctx):
    save(cur, ctx, part="Electricity bill", amt=4200, ref="UTR-A")
    refused(cur, ctx, "duplicate expense", part="Electricity bill", amt=4200, ref="UTR-B")      # payee-less duplicate
    save(cur, ctx, part="Paint", amt=8000, ref="UTR-SAME")
    refused(cur, ctx, "transaction reference", part="Paint (again)", amt=8000, ref="UTR-SAME")   # same UTR
    save(cur, ctx, part="Gardener", amt=Decimal("1000.004"), ref="UTR-G1")
    refused(cur, ctx, "duplicate expense", part="Gardener", amt=Decimal("1000.004"), ref="UTR-G2")


# ── EXP-M8: bye-law cash limit applied at creation ───────────────────────────────────────────────────────────────
def test_m8_cash_limit_at_creation(cur, ctx):
    refused(cur, ctx, "limit", mode="cash", amt=3000, part="cash 3000")
    assert save(cur, ctx, mode="cash", amt=1000, part="cash 1000")["status"] == "pending"


# ── EXP-M9: modes and roles ──────────────────────────────────────────────────────────────────────────────────────
def test_m9_neft_rtgs_imps_recordable_and_clear_errors(cur, ctx):
    for m in ("neft", "rtgs", "imp"):
        assert save(cur, ctx, mode=m, part=f"{m} pay", ref=f"UTR-{m}")["status"] == "pending"
    refused(cur, ctx, "invalid payment mode", mode="barter", part="bad mode")
    refused(cur, ctx, "invalid payee role", role="apartment", part="bad role")


def test_m9_verify_writes_the_mode_back(cur, ctx):
    r = save(cur, ctx, mode="bank", ref="UTR-M", by=ctx["accountant"])
    assert verify(cur, r["expense_id"], ctx["admin"], mode="upi").lower().startswith("verified")
    cur.execute("SELECT mode FROM expenses WHERE id=%s", (r["expense_id"],))
    row_mode = cur.fetchone()["mode"]
    cur.execute("SELECT DISTINCT mode FROM transactions WHERE source_table='expenses' AND source_id=%s", (r["expense_id"],))
    assert {x["mode"] for x in cur.fetchall()} == {row_mode} == {"upi"}


def test_m9_verify_rejects_unknown_mode(cur, ctx):
    r = save(cur, ctx, mode="bank", ref="UTR-N")
    assert verify(cur, r["expense_id"], ctx["accountant"], mode="bogus").lower().startswith("error")


# ── EXP-M7: a closed period is refused when the expense is recorded ──────────────────────────────────────────────
def test_m7_locked_period_refused_at_creation(cur, ctx):
    cur.execute("INSERT INTO fy_locks(society_id, locked_through) VALUES (%s, 2025)", (SOC,))
    refused(cur, ctx, "locked", date=dt.date(2025, 6, 1), part="old period")


# ── EXP-L2 / L3 ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_l2_raw_insert_has_no_phantom_tds(cur, ctx):
    cur.execute("""INSERT INTO expenses(society_id,user_id,role,expense_date,acc_id,particulars,amount,mode,status)
                   VALUES (%s,%s,'other',%s,%s,'raw',10000,'bank','pending') RETURNING tds_pct""",
                (SOC, ctx["admin"], TODAY, ctx["repair"]))
    assert cur.fetchone()["tds_pct"] == 0


def test_l3_amounts_are_rounded_once(cur, ctx):
    r = save(cur, ctx, amt=Decimal("1000.005"), part="three decimals", ref="U-3D")
    cur.execute("SELECT amount FROM expenses WHERE id=%s", (r["expense_id"],))
    assert cur.fetchone()["amount"] == Decimal("1000.01")
    refused(cur, ctx, "at least 0.01", amt=Decimal("0.004"), part="tiny")


# ── EXP-M4 and EXP-M10 (Python helpers against the real database) ───────────────────────────────────────────────
class _DB:
    def __init__(self, cur): self.cur = cur
    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        self.cur.execute(sql, params or ())
        return self.cur.fetchone() if fetch_one else self.cur.fetchall() if fetch_all else None


def test_m4_payee_less_194c_is_not_reported_as_unconfigured(cur, ctx):
    from database import tds_compliance
    cur.execute("SELECT id FROM accounts WHERE society_id=%s AND tds_section='194C' LIMIT 1", (SOC,))
    row = cur.fetchone()
    if not row:
        pytest.skip("no account with TDS section 194C in this database")
    sug = tds_compliance.suggest_expense_tax_fields(_DB(cur), SOC, row["id"], None, Decimal("60000"), expense_date=TODAY.isoformat())
    assert sug["tds_basis"] != "section-not-configured"
    assert sug["tds_basis"] == "payee-required" and "payee" in (sug["tds_config_warning"] or "").lower()


def test_m10_split_payee_less_payments_are_added_together(cur, ctx):
    ea = pytest.importorskip("app.services.expense_approval")
    ids = [save(cur, ctx, part=f"split {i}", amt=19000, ref=f"U-S{i}")["expense_id"] for i in range(3)]
    cur.execute("SELECT id, society_id, entity_id, role, acc_id, amount, expense_date FROM expenses WHERE id=%s", (ids[0],))
    e = cur.fetchone()
    assert ea.effective_amount(e, _DB(cur)) == Decimal("57000")
    need, _ = ea.required_signers(ids[0], _DB(cur), SOC)
    assert need >= 1
    with pytest.raises(Exception):
        ea.required_signers(ids[0], _DB(cur), ctx["soc2"])       # another society's expense looks missing (EXP-H1)
