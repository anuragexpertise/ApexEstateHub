"""
Regression tests for two schema defects (database/estatehub.sql).

1. fn_save_expense: its duplicate/future-date block had been copied from fn_save_receipt and still named
   p_receipt_date and the receipts table, so EVERY call failed with
   'column "p_receipt_date" does not exist'.
2. fn_dispose_deposit / fn_dispose_asset looked up the TDS receivable account by tab_name = 'TDSRec', but the chart's
   account 1350 ("TDS and Advance Tax Receivable") has tab 'TAR', so passing a TDS amount always raised
   "Cannot apply TDS: No TDS Receivable account configured".

The first two tests read the SQL file and need no database. The rest are live tests against a REAL Postgres, rolled
back:

    ESTATEHUB_LIVE_TESTS=1 PGHOST=... PGDATABASE=... PGUSER=... pytest test/test_expense_and_tds_disposal_live.py
"""
import os
import re
from pathlib import Path

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

SQL = (Path(__file__).resolve().parent.parent / "database" / "estatehub.sql").read_text(encoding="utf-8")


def _function_body(name: str) -> str:
    start = SQL.index(f"CREATE OR REPLACE FUNCTION {name}(")
    return SQL[start:SQL.index("\n$$;", start)]


# ── no database needed ────────────────────────────────────────────────────────────────────────────────────────
def test_fn_save_expense_does_not_use_receipt_names():
    body = _function_body("fn_save_expense")
    assert "p_receipt_date" not in body, "fn_save_expense must use p_expense_date (copy-paste from fn_save_receipt)"
    assert not re.search(r"\bFROM\s+receipts\b", body), "fn_save_expense must check duplicates against expenses"
    assert re.search(r"\bFROM\s+expenses\s+e\b", body)


def test_disposals_look_up_the_real_tds_receivable_tab():
    assert "TDSRec" not in SQL, "no account has tab_name 'TDSRec'; the TDS receivable account is tab 'TAR'"
    for fn in ("fn_dispose_deposit", "fn_dispose_asset"):
        assert "tab_name = 'TAR'" in _function_body(fn), fn


# ── live ──────────────────────────────────────────────────────────────────────────────────────────────────────
_skip = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)


def live(fn):
    """Skip unless opted in to the live DB, and count in the separate postgres_integration report."""
    return pytest.mark.postgres_integration(_skip(fn))
psycopg2 = pytest.importorskip("psycopg2")

SOC = 1
TDS_RECEIVABLE_ACC = 1350
BANK_ACC = 1311


@pytest.fixture()
def conn():
    c = psycopg2.connect(
        host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"),
        dbname=os.getenv("PGDATABASE"), user=os.getenv("PGUSER"),
        password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"),
    )
    cur = c.cursor()
    cur.execute("SELECT to_regprocedure('fn_dispose_deposit(integer,numeric,character varying,integer,date,text,integer,"
                "numeric,integer,integer)') IS NOT NULL")
    if not cur.fetchone()[0]:
        c.close()
        pytest.skip("estatehub.sql is not installed in this database")
    yield c
    c.rollback()
    c.close()


@pytest.fixture()
def cur(conn):
    return conn.cursor()


@pytest.fixture()
def ctx(cur):
    cur.execute("SELECT id FROM users WHERE society_id=%s AND role='admin' ORDER BY id LIMIT 1", (SOC,))
    admin = cur.fetchone()[0]
    cur.execute("SELECT id FROM users WHERE society_id=%s AND role='accountant' ORDER BY id LIMIT 1", (SOC,))
    accountant = cur.fetchone()[0]
    cur.execute("SELECT id FROM accounts WHERE society_id=%s AND drcr_account='Dr' AND tab_name <> 'CiH' "
                "AND id BETWEEN 5100 AND 5199 "
                "AND NOT EXISTS (SELECT 1 FROM accounts c WHERE c.society_id=accounts.society_id "
                "AND c.parent_account_id=accounts.id) ORDER BY id LIMIT 1", (SOC,))
    expense_acc = cur.fetchone()[0]
    cur.execute("SELECT id FROM accounts WHERE society_id=%s AND drcr_account='Cr' AND id BETWEEN 4000 AND 4999 "
                "ORDER BY id LIMIT 1", (SOC,))
    income_acc = cur.fetchone()[0]
    return {"admin": admin, "accountant": accountant, "exp": expense_acc, "inc": income_acc}


def _save_expense(cur, ctx, particulars="Regression expense", amount=1800, mode="cash", day="2026-08-03",
                  entity=None, role="other", ref=None, tds=0):
    cur.execute("SELECT * FROM fn_save_expense(%s,%s,%s,%s,%s,%s,%s,%s::date,%s,NULL,%s,NULL,%s)",
                (SOC, ctx["exp"], particulars, amount, entity, role, mode, day, ctx["admin"], ref, tds))
    return cur.fetchone()


def _legs(cur, table, source_id, day):
    cur.execute("""SELECT acc_id, entry_side, amount FROM transactions
                    WHERE source_table=%s AND source_id=%s AND trx_date=%s::date ORDER BY id""", (table, source_id, day))
    return cur.fetchall()


def _journal_balanced(cur, journal_id):
    cur.execute("SELECT COALESCE(SUM(CASE WHEN entry_side='Dr' THEN amount ELSE -amount END),0) "
                "FROM transactions WHERE journal_id=%s", (journal_id,))
    return float(cur.fetchone()[0]) == 0.0


def _balance_sheet_ties(cur):
    cur.execute("SELECT ok FROM fn_tieout_report(%s, 2026) WHERE check_key='balance_sheet'", (SOC,))
    return cur.fetchone()[0]


# ── fn_save_expense ───────────────────────────────────────────────────────────────────────────────────────────
@live
def test_save_expense_runs_and_is_pending_with_no_ledger_posting(cur, ctx):
    expense_id, trx_id, journal_id, status, _warn = _save_expense(cur, ctx)
    assert status == "pending" and trx_id is None and journal_id is None
    cur.execute("SELECT status, amount FROM expenses WHERE id=%s", (expense_id,))
    assert cur.fetchone() == ("pending", 1800)
    assert _legs(cur, "expenses", expense_id, "2026-08-03") == []


@live
def test_a_saved_expense_can_be_verified_and_posts_a_balanced_journal(cur, ctx):
    expense_id = _save_expense(cur, ctx, mode="bank", amount=5000, ref="NEFT-REG-1")[0]
    cur.execute("SELECT fn_verify_expense(%s,%s,'bank')", (expense_id, ctx["accountant"]))
    legs = _legs(cur, "expenses", expense_id, "2026-08-03")
    assert sorted(side for _a, side, _m in legs) == ["Cr", "Dr"]
    assert {float(m) for _a, _s, m in legs} == {5000.0}
    cur.execute("SELECT journal_id FROM transactions WHERE source_table='expenses' AND source_id=%s LIMIT 1", (expense_id,))
    assert _journal_balanced(cur, cur.fetchone()[0])
    assert _balance_sheet_ties(cur)


@live
def test_a_duplicate_expense_within_24_hours_is_rejected(cur, ctx):
    _save_expense(cur, ctx, entity=1, role="vendor", mode="bank", amount=5000, ref="NEFT-REG-2")
    with pytest.raises(psycopg2.errors.CheckViolation, match="Duplicate expense"):
        _save_expense(cur, ctx, entity=1, role="vendor", mode="bank", amount=5000, ref="NEFT-REG-2")


@live
def test_a_different_amount_is_not_a_duplicate(cur, ctx):
    _save_expense(cur, ctx, entity=1, role="vendor", mode="bank", amount=5000, ref="NEFT-REG-3")
    assert _save_expense(cur, ctx, entity=1, role="vendor", mode="bank", amount=5001, ref="NEFT-REG-4")[3] == "pending"


@live
def test_a_future_dated_expense_is_rejected(cur, ctx):
    cur.execute("SELECT (CURRENT_DATE + 5)::text")
    with pytest.raises(psycopg2.errors.CheckViolation, match="Expense date cannot be in the future"):
        _save_expense(cur, ctx, day=cur.fetchone()[0])


@live
def test_an_income_account_is_rejected_for_an_expense(cur, ctx):
    with pytest.raises(psycopg2.Error, match="income"):
        cur.execute("SELECT * FROM fn_save_expense(%s,%s,'Wrong account',100,NULL,'other','cash',date '2026-08-04',%s,"
                    "NULL,NULL,NULL,0)", (SOC, ctx["inc"], ctx["admin"]))


@live
def test_a_large_cash_expense_is_refused_before_the_40a3_warning_is_reached(cur, ctx):
    """The society's own cash limit (Model Bye-Laws, Rs 2,500 by default) now bites first, so a Rs 12,000 cash
    expense is refused outright; the Sec 40A(3) tax warning only shows for a limit set above Rs 10,000."""
    import psycopg2
    with pytest.raises(psycopg2.errors.CheckViolation, match="cheque / bank transfer"):
        _save_expense(cur, ctx, amount=12000, mode="cash")


# ── disposals with TDS ────────────────────────────────────────────────────────────────────────────────────────
def _held_deposit(cur):
    """A deposit with no disposal leg in the ledger (the deposits.disposed flag is not set by fn_dispose_deposit)."""
    cur.execute("""SELECT d.id FROM deposits d
                    WHERE d.society_id=%s AND NOT d.disposed
                      AND NOT EXISTS (SELECT 1 FROM transactions t WHERE t.source_table='deposits' AND t.source_id=d.id
                                         AND t.entry_side='Cr' AND t.acc_id=d.acc_id)
                    ORDER BY d.id LIMIT 1""", (SOC,))
    row = cur.fetchone()
    if not row:
        pytest.skip("no held deposit in this database")
    return row[0]


@live
def test_deposit_disposal_with_tds_books_the_tds_to_the_receivable_account(cur, ctx):
    dep = _held_deposit(cur)
    cur.execute("SELECT * FROM fn_dispose_deposit(%s,160000,'bank',%s,date '2026-09-28','Regression maturity',%s,700)",
                (dep, ctx["admin"], BANK_ACC))
    _receipt, _trx, journal = cur.fetchone()
    legs = {(a, side): float(m) for a, side, m in _legs(cur, "deposits", dep, "2026-09-28")}
    assert legs[(TDS_RECEIVABLE_ACC, "Dr")] == 700.0           # TDS deducted at source
    assert legs[(BANK_ACC, "Dr")] == 159300.0                  # only the net reaches the bank
    # The investment account is relieved at COST (not at the proceeds); the difference is a loss (Dr) here because the
    # held deposit cost more than 160000. Interest/gain and loss legs are covered in test_asset_deposit_hardening_live.
    cur.execute("SELECT acc_id, purchase_value FROM deposits WHERE id=%s", (dep,))
    inv_acc, cost = cur.fetchone()
    assert legs[(inv_acc, "Cr")] == float(cost)
    assert _journal_balanced(cur, journal)
    assert _balance_sheet_ties(cur)


@live
def test_deposit_disposal_without_tds_has_no_tds_leg(cur, ctx):
    dep = _held_deposit(cur)
    cur.execute("SELECT * FROM fn_dispose_deposit(%s,160000,'bank',%s,date '2026-09-28','No TDS',%s,0)",
                (dep, ctx["admin"], BANK_ACC))
    assert TDS_RECEIVABLE_ACC not in {a for a, _s, _m in _legs(cur, "deposits", dep, "2026-09-28")}


@live
def test_deposit_tds_cannot_exceed_the_sale_value(cur, ctx):
    dep = _held_deposit(cur)
    with pytest.raises(psycopg2.Error, match="TDS amount cannot exceed sale value"):
        cur.execute("SELECT * FROM fn_dispose_deposit(%s,1000,'bank',%s,date '2026-09-28','Too much TDS',%s,1500)",
                    (dep, ctx["admin"], BANK_ACC))


@live
def test_asset_disposal_with_tds_books_the_tds_to_the_receivable_account(cur, ctx):
    cur.execute("SELECT id FROM assets WHERE society_id=%s AND NOT disposed ORDER BY id LIMIT 1", (SOC,))
    asset = cur.fetchone()[0]
    cur.execute("SELECT * FROM fn_dispose_asset(%s,9000,'bank',%s,date '2026-09-28','Regression sale',%s,100)",
                (asset, ctx["admin"], BANK_ACC))
    _receipt, _trx, journal = cur.fetchone()
    legs = {(a, side): float(m) for a, side, m in _legs(cur, "assets", asset, "2026-09-28")}
    assert legs[(TDS_RECEIVABLE_ACC, "Dr")] == 100.0
    assert legs[(BANK_ACC, "Dr")] == 8900.0
    assert _journal_balanced(cur, journal)
    assert _balance_sheet_ties(cur)
    cur.execute("SELECT disposed FROM assets WHERE id=%s", (asset,))
    assert cur.fetchone()[0] is True


# ── TDS posting direction, deposit disposal state (regressions) ───────────────────────────────────────────────
# fn_verify_expense used to Dr the net to the expense, Dr the TDS to TDS Payable (a Cr account) and Cr the bank the
# GROSS: the expense was understated, a liability was debited and the bank showed money it never paid. fn_save_expense
# had the same shape and a DEFAULT 10 on p_tds_pct. fn_dispose_deposit / fn_dispose_asset tagged the TDS leg
# mode 'journal', which broke the all-cash voucher rule for a cash disposal with TDS.
def test_fn_save_expense_does_not_default_a_tds_rate():
    assert re.search(r"p_tds_pct\s+NUMERIC\s+DEFAULT\s+0\b", _function_body("fn_save_expense")), \
        "a caller that omits the rate must not silently get TDS deducted"


def test_no_posting_function_debits_the_tds_payable_account():
    for fn in ("fn_verify_expense", "fn_save_expense", "fn_verify_payment"):
        body = _function_body(fn)
        # the TDS leg is the one that uses v_tds_acc; it must be a credit
        for m in re.finditer(r"VALUES\s*\(\s*[^;]*?'(Dr|Cr)'[^;]*?v_tds_acc", body, re.S):
            assert m.group(1) == "Cr", f"{fn} must credit TDS Payable, not debit it"


def _tds_payable(cur):
    cur.execute("SELECT id FROM accounts WHERE society_id=%s AND tab_name='TDSP'", (SOC,))
    return cur.fetchone()[0]


@live
def test_verify_expense_with_tds_books_gross_expense_cr_tds_payable_cr_bank_net(cur, ctx):
    tdsp = _tds_payable(cur)
    expense_id = _save_expense(cur, ctx, mode="bank", amount=1000, tds=10)[0]
    cur.execute("SELECT msg FROM fn_verify_expense(%s,%s,'bank')", (expense_id, ctx["accountant"]))
    assert not cur.fetchone()[0].startswith("Error")
    legs = {(a, s): float(m) for a, s, m in _legs(cur, "expenses", expense_id, "2026-08-03")}
    assert legs[(ctx["exp"], "Dr")] == 1000.0                 # the expense is the GROSS bill
    assert legs[(tdsp, "Cr")] == 100.0                        # withheld: a liability, credited
    assert (tdsp, "Dr") not in legs
    assert legs[(BANK_ACC, "Cr")] == 900.0                    # only the net leaves the bank
    cur.execute("SELECT journal_id FROM transactions WHERE source_table='expenses' AND source_id=%s LIMIT 1", (expense_id,))
    assert _journal_balanced(cur, cur.fetchone()[0])
    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")              # run the deferred double-entry trigger now
    assert _balance_sheet_ties(cur)


@live
def test_verify_cash_expense_with_tds_moves_only_the_net_in_cash(cur, ctx):
    tdsp = _tds_payable(cur)
    expense_id = _save_expense(cur, ctx, mode="cash", amount=1000, tds=10)[0]
    cur.execute("SELECT msg FROM fn_verify_expense(%s,%s,'cash')", (expense_id, ctx["accountant"]))
    assert not cur.fetchone()[0].startswith("Error")
    legs = {(a, s): float(m) for a, s, m in _legs(cur, "expenses", expense_id, "2026-08-03")}
    assert legs == {(ctx["exp"], "Dr"): 1000.0, (tdsp, "Cr"): 100.0}     # no Cash-in-Hand leg by design
    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")                         # an all-cash voucher: Dr 1000 - Cr 100 = 900 out


@live
def test_verify_expense_refuses_when_tds_is_set_but_no_tds_payable_account(cur, ctx):
    expense_id = _save_expense(cur, ctx, mode="bank", amount=1000, tds=10)[0]
    cur.execute("UPDATE accounts SET tab_name='TDSP_OFF', name='TDS (moved)' WHERE society_id=%s AND tab_name='TDSP'", (SOC,))
    cur.execute("SELECT msg FROM fn_verify_expense(%s,%s,'bank')", (expense_id, ctx["accountant"]))
    msg = cur.fetchone()[0]
    assert msg.startswith("Error") and "TDS Payable" in msg
    cur.execute("SELECT status FROM expenses WHERE id=%s", (expense_id,))
    assert cur.fetchone()[0] == "pending"                                # nothing posted, nothing silently skipped
    assert _legs(cur, "expenses", expense_id, "2026-08-03") == []


@live
def test_deposit_disposal_marks_the_deposit_and_cannot_be_repeated(cur, ctx):
    dep = _held_deposit(cur)
    cur.execute("SELECT * FROM fn_dispose_deposit(%s,160000,'bank',%s,date '2026-09-28','Once',%s,0)",
                (dep, ctx["admin"], BANK_ACC))
    receipt_id = cur.fetchone()[0]
    cur.execute("SELECT disposed, sale_date, sale_value, disposed_by FROM deposits WHERE id=%s", (dep,))
    disposed, sale_date, sale_value, disposed_by = cur.fetchone()
    assert disposed is True and str(sale_date) == "2026-09-28" and float(sale_value) == 160000.0
    assert disposed_by == ctx["admin"]
    cur.execute("SELECT status, amount FROM receipts WHERE id=%s", (receipt_id,))
    assert cur.fetchone() == ("confirmed", 160000)
    cur.execute("SAVEPOINT again")
    with pytest.raises(psycopg2.Error, match="already disposed"):
        cur.execute("SELECT * FROM fn_dispose_deposit(%s,160000,'bank',%s,date '2026-09-29','Twice',%s,0)",
                    (dep, ctx["admin"], BANK_ACC))
    cur.execute("ROLLBACK TO SAVEPOINT again")


@live
def test_cash_disposals_with_tds_stay_an_all_cash_voucher(cur, ctx):
    dep = _held_deposit(cur)
    cur.execute("SELECT * FROM fn_dispose_deposit(%s,160000,'cash',%s,date '2026-09-28','Cash maturity',%s,700)",
                (dep, ctx["admin"], BANK_ACC))
    cur.execute("SELECT * FROM fn_dispose_asset((SELECT id FROM assets WHERE society_id=%s AND NOT disposed ORDER BY id LIMIT 1),"
                "9000,'cash',%s,date '2026-09-28','Cash sale',%s,100)", (SOC, ctx["admin"], BANK_ACC))
    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")              # used to raise "journal ... is out of balance: Dr 100, Cr 1000"


# ── fn_verify_payment: no silent default TDS; the Python caller passes the rate ───────────────────────────────
def test_fn_verify_payment_does_not_default_a_tds_rate():
    assert re.search(r"p_tds_pct\s+NUMERIC\s+DEFAULT\s+0\b", _function_body("fn_verify_payment")), \
        "omitting the rate must not deduct TDS (it used to default to 10 and withheld 10% on every payable)"


def test_loader_verify_payment_passes_the_rate_explicitly(monkeypatch):
    pytest.importorskip("dash")
    from app.dash_apps.drilldown import loaders
    seen = []

    def fake_execute(sql, params=None, **_kw):
        seen.append((sql, params))
        return {"msg": "Payment verified", "expense_id": 7}

    monkeypatch.setattr(loaders.db, "_execute", fake_execute)
    assert loaders.verify_payment(5, 2) == (True, "Payment verified", 7)
    sql, params = seen[-1]
    assert sql.count("%s") == 4 and params[:3] == (5, 2, "cash") and params[3] == 0   # rate passed, = 0
    loaders.verify_payment(5, 2, mode="bank", tds_pct=10)
    assert seen[-1][1][3] == 10
    n = len(seen)
    assert loaders.verify_payment(5, 2, tds_pct=150)[0] is False        # rejected before touching the database
    assert loaders.verify_payment(5, 2, tds_pct="abc")[0] is False
    assert len(seen) == n


def _pending_payable(cur, amount=1000):
    cur.execute("INSERT INTO payables(society_id, entity_id, role, acc_id, description, amount, status) "
                "VALUES (%s, 1, 'vendor', %s, 'Regression payable', %s, 'pending') RETURNING id", (SOC, 5102, amount))
    return cur.fetchone()[0]


@live
def test_verify_payment_without_a_rate_deducts_no_tds(cur, ctx):
    tdsp = _tds_payable(cur)
    pid = _pending_payable(cur)
    cur.execute("SELECT msg FROM fn_verify_payment(%s,%s,'bank')", (pid, ctx["admin"]))
    assert not cur.fetchone()[0].startswith("Error")
    cur.execute("SELECT acc_id, entry_side, amount FROM transactions WHERE source_table='payables' AND source_id=%s", (pid,))
    legs = cur.fetchall()
    assert tdsp not in {a for a, _s, _m in legs}
    assert sorted((s, float(m)) for _a, s, m in legs) == [("Cr", 1000.0), ("Dr", 1000.0)]


@live
def test_verify_payment_with_a_rate_credits_tds_payable_and_pays_the_net(cur, ctx):
    tdsp = _tds_payable(cur)
    pid = _pending_payable(cur)
    cur.execute("SELECT msg FROM fn_verify_payment(%s,%s,'bank',10)", (pid, ctx["admin"]))
    assert not cur.fetchone()[0].startswith("Error")
    cur.execute("SELECT acc_id, entry_side, amount FROM transactions WHERE source_table='payables' AND source_id=%s", (pid,))
    legs = {(a, s): float(m) for a, s, m in cur.fetchall()}
    assert legs[(5102, "Dr")] == 1000.0
    assert legs[(tdsp, "Cr")] == 100.0 and (tdsp, "Dr") not in legs
    assert legs[(BANK_ACC, "Cr")] == 900.0
    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
