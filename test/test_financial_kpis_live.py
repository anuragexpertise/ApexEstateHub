"""
Admin > Financials KPI cards checked against the ledger and against the lists they open.

Runs on a REAL Postgres (like the other *_live modules): load database/estatehub.sql, run database/seed.py, set
PGHOST/PGDATABASE/PGUSER/PGPASSWORD and ESTATEHUB_LIVE_TESTS=1. Every test rolls back, so the demo data is untouched.
"""

import os
from decimal import Decimal

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

psycopg2 = pytest.importorskip("psycopg2")

pytestmark = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)

SOC = 1


@pytest.fixture()
def cur():
    conn = psycopg2.connect(
        host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"),
        dbname=os.getenv("PGDATABASE"), user=os.getenv("PGUSER"),
        password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"),
    )
    c = conn.cursor()
    yield c
    conn.rollback()
    conn.close()


def kpi(cur, kpi_id, soc=SOC):
    from app.dash_apps.pages.card_catalogue import KPI_CARDS
    card = KPI_CARDS[kpi_id]
    cur.execute(card["query"], (soc,) * card["params"])
    return Decimal(cur.fetchone()[0])


def kpi_for_apartment(cur, kpi_id, apt, soc=SOC):
    """Cards with params=2 take (society_id, apartment_id)."""
    from app.dash_apps.pages.card_catalogue import KPI_CARDS
    cur.execute(KPI_CARDS[kpi_id]["query"], (soc, apt))
    return Decimal(cur.fetchone()[0])


def a_clear_apartment(cur):
    """An active apartment that owes nothing in any status that counts as owed."""
    cur.execute("""SELECT a.id FROM apartments a
                    WHERE a.society_id=%s AND a.active
                      AND NOT EXISTS (SELECT 1 FROM receivables r WHERE r.entity_id=a.id AND r.role='apartment'
                                         AND r.status IN ('pending','partial','unverified'))
                    ORDER BY a.id LIMIT 1""", (SOC,))
    row = cur.fetchone()
    if not row:
        pytest.skip("seed has no dues-free apartment")
    return row[0]


def scalar(cur, sql, args=None):
    cur.execute(sql, args)
    return Decimal(cur.fetchone()[0])


def kpi_for_apartment(cur, kpi_id, apt, soc=SOC):
    """Owner-portal cards take (society_id, apartment_id), unlike the admin cards that bind society_id only."""
    from app.dash_apps.pages.card_catalogue import KPI_CARDS
    card = KPI_CARDS[kpi_id]
    assert card["params"] == 2
    cur.execute(card["query"], (soc, apt))
    return Decimal(cur.fetchone()[0])


def a_apartment(cur):
    cur.execute("SELECT id FROM apartments WHERE society_id=%s AND active ORDER BY id LIMIT 1", (SOC,))
    return cur.fetchone()[0]


def add_receivable(cur, apt, period, amount, paid, due, status):
    # account 4230 (Society Charge): the maintenance head 4210 already holds one row per apartment-month
    cur.execute(
        """INSERT INTO receivables (society_id, entity_id, role, acc_id, description, period_month,
                                    base_amount, amount, paid_amount, due_date, status)
           VALUES (%s,%s,'apartment',4230,'kpi test',%s,%s,%s,%s,%s,%s)
           RETURNING id""",
        (SOC, apt, period, amount, amount, paid, due, status))
    return cur.fetchone()[0]


def open_dispute(cur, receivable_id, raised_on="2020-01-15"):
    """A bill held by an open dispute (task 1.5): not in default, accrues no interest."""
    cur.execute(
        """INSERT INTO receivable_disputes (society_id, receivable_id, amount_held, reason, resolution_ref, raised_on)
           VALUES (%s,%s,100,'owner disputes the charge','GBM/2026/01',%s)""",
        (SOC, receivable_id, raised_on))


# ── Current Balance ────────────────────────────────────────────────
def test_current_balance_is_not_negative_and_ties_to_bank_ledger(cur):
    got = kpi(cur, "kpi_bank_balance")
    want = scalar(cur, """
        SELECT COALESCE((SELECT SUM(CASE WHEN f.drcr_bf='Dr' THEN f.bf_amount ELSE -f.bf_amount END)
                           FROM brought_forward f
                          WHERE f.society_id=%s AND f.acc_id IN (1311,1312) AND f.financial_year=fn_current_financial_year()),0)
             + COALESCE((SELECT SUM(CASE WHEN t.entry_side='Dr' THEN t.amount ELSE -t.amount END)
                           FROM transactions t
                          WHERE t.society_id=%s AND t.acc_id IN (1311,1312) AND t.status='paid'
                            AND t.trx_date BETWEEN make_date(fn_current_financial_year()::INT,4,1) AND CURRENT_DATE),0)""",
                  (SOC, SOC))
    assert got == want
    assert got >= 0


def test_current_balance_ignores_future_dated_bank_entries(cur):
    before = kpi(cur, "kpi_bank_balance")
    cur.execute("ALTER TABLE transactions DISABLE TRIGGER USER")
    cur.execute("""INSERT INTO transactions (society_id, entry_side, trx_date, acc_id, amount, mode, status, acc_particulars)
                   VALUES (%s,'Dr',CURRENT_DATE + 30,1311,10000,'cheque','paid','post-dated cheque')""", (SOC,))
    assert kpi(cur, "kpi_bank_balance") == before


# ── Receivables ────────────────────────────────────────────────────
def test_total_receivables_ties_to_sundry_debtors(cur):
    debtors = scalar(cur, """
        SELECT COALESCE(SUM(CASE WHEN f.drcr_bf='Dr' THEN f.bf_amount ELSE -f.bf_amount END),0)
             + COALESCE((SELECT SUM(CASE WHEN t.entry_side='Dr' THEN t.amount ELSE -t.amount END)
                           FROM transactions t WHERE t.society_id=%s AND t.acc_id IN (1500,1510,1520) AND t.status='paid'),0)
          FROM brought_forward f
         WHERE f.society_id=%s AND f.acc_id IN (1500,1510,1520) AND f.financial_year=fn_current_financial_year()""",
                     (SOC, SOC))
    assert kpi(cur, "kpi_receivables_total") == debtors


def test_unverified_claim_is_still_owed(cur):
    apt = a_apartment(cur)
    before = kpi(cur, "kpi_receivables_total")
    add_receivable(cur, apt, "2020-01-01", 1000, 0, "2020-01-10", "unverified")
    assert kpi(cur, "kpi_receivables_total") == before + 1000


def test_overdue_excludes_disputed_bills_like_the_list_it_opens(cur):
    listed = scalar(cur, "SELECT COALESCE(SUM(residual),0) FROM fn_receivables_named(%s,NULL,'overdue')", (SOC,))
    assert kpi(cur, "kpi_receivables_overdue") == listed


def test_overdue_card_matches_the_list_with_disputed_and_unverified_bills_present(cur):
    """The card and the list it opens must agree on live data, not just on a clean seed: an old bill that is
    disputed, and an old bill whose payment the owner reported but nobody has verified yet. Neither is in default
    (the list, the apartment list and fn_apartment_overdue_outstanding, which gate pass / NOC hang off, agree)."""
    apt = a_apartment(cur)
    before = kpi(cur, "kpi_receivables_overdue")
    add_receivable(cur, apt, "2020-01-01", 1000, 0, "2020-01-10", "pending")
    held = add_receivable(cur, apt, "2020-02-01", 400, 0, "2020-02-10", "pending")
    add_receivable(cur, apt, "2020-03-01", 250, 0, "2020-03-10", "unverified")
    open_dispute(cur, held)
    listed = scalar(cur, "SELECT COALESCE(SUM(residual),0) FROM fn_receivables_named(%s,NULL,'overdue')", (SOC,))
    assert kpi(cur, "kpi_receivables_overdue") == listed == before + 1000


def test_unverified_claim_is_owed_but_not_overdue(cur):
    apt = a_apartment(cur)
    owed, overdue = kpi(cur, "kpi_receivables_total"), kpi(cur, "kpi_receivables_overdue")
    add_receivable(cur, apt, "2020-01-01", 1000, 0, "2020-01-10", "unverified")
    assert kpi(cur, "kpi_receivables_total") == owed + 1000
    assert kpi(cur, "kpi_receivables_overdue") == overdue


# ── Owner portal ───────────────────────────────────────────────────
def test_owner_overdue_leaves_out_a_disputed_bill_and_matches_the_gate_pass_helper(cur):
    """An owner must not be shown an overdue figure for a bill the society itself holds under dispute."""
    apt = a_apartment(cur)
    before = kpi_for_apartment(cur, "kpi_my_overdue_dues", apt)
    rid = add_receivable(cur, apt, "2020-01-01", 1000, 0, "2020-01-10", "pending")
    assert kpi_for_apartment(cur, "kpi_my_overdue_dues", apt) == before + 1000
    open_dispute(cur, rid)
    got = kpi_for_apartment(cur, "kpi_my_overdue_dues", apt)
    assert got == before
    assert got == scalar(cur, "SELECT fn_apartment_overdue_outstanding(%s)", (apt,))


def test_receivables_this_month_is_bounded_and_net_of_part_payment(cur):
    apt = a_apartment(cur)
    before = kpi(cur, "kpi_receivables_this_month")
    cur.execute("""INSERT INTO receivables (society_id, entity_id, role, acc_id, description, period_month,
                                            base_amount, amount, paid_amount, due_date, status)
                   VALUES (%s,%s,'apartment',4230,'this month', date_trunc('month', CURRENT_DATE), 800, 800, 300, CURRENT_DATE+5, 'partial'),
                          (%s,%s,'apartment',4230,'next month', date_trunc('month', CURRENT_DATE) + INTERVAL '1 month', 700, 700, 0, CURRENT_DATE+35, 'pending')""",
                (SOC, apt, SOC, apt))
    assert kpi(cur, "kpi_receivables_this_month") == before + 500      # 800 - 300; next month's 700 is not this month's


# ── Dues cards: 'unverified' counts as owed everywhere (same rule as Total Receivables) ────────────
def test_apts_with_dues_and_clear_count_unverified_and_are_complements(cur):
    apt = a_clear_apartment(cur)
    dues0, clear0 = kpi(cur, "kpi_apartments_dues"), kpi(cur, "kpi_apartments_no_dues")
    add_receivable(cur, apt, "2020-01-01", 1000, 0, "2020-01-10", "unverified")
    assert kpi(cur, "kpi_apartments_dues") == dues0 + 1
    assert kpi(cur, "kpi_apartments_no_dues") == clear0 - 1
    total = scalar(cur, "SELECT COUNT(*) FROM apartments WHERE society_id=%s AND active", (SOC,))
    assert kpi(cur, "kpi_apartments_dues") + kpi(cur, "kpi_apartments_no_dues") == total


def test_apts_with_dues_ties_to_the_list_it_opens(cur):
    apt = a_clear_apartment(cur)
    add_receivable(cur, apt, "2020-01-01", 1000, 0, "2020-01-10", "unverified")
    listed = scalar(cur, "SELECT COUNT(*) FROM fn_apartments_list(%s, NULL, TRUE)", (SOC,))
    assert kpi(cur, "kpi_apartments_dues") == listed
    cleared = scalar(cur, "SELECT COUNT(*) FROM fn_apartments_list(%s, NULL, FALSE)", (SOC,))
    assert kpi(cur, "kpi_apartments_no_dues") == cleared


def test_unverified_claim_blocks_noc_everywhere(cur):
    # Owed-but-unconfirmed money blocks a NOC: the check, the standing resolver, the list flag and the view all agree.
    apt = a_clear_apartment(cur)
    cur.execute("SELECT eligible FROM fn_check_noc_eligibility(%s)", (apt,))
    assert cur.fetchone()[0] is True
    add_receivable(cur, apt, "2020-01-01", 1000, 0, "2020-01-10", "unverified")

    cur.execute("SELECT eligible, reason, outstanding FROM fn_check_noc_eligibility(%s)", (apt,))
    eligible, reason, outstanding = cur.fetchone()
    assert eligible is False
    assert outstanding == 1000
    assert "1000" in reason and "not yet verified" in reason

    cur.execute("SELECT noc_eligible, pending_dues FROM fn_apartments_list(%s, NULL, NULL) WHERE id=%s", (SOC, apt))
    assert cur.fetchone() == (False, 1000)
    cur.execute("SELECT noc_eligible, pending_dues FROM v_apartment_dues WHERE apartment_id=%s", (apt,))
    assert cur.fetchone() == (False, 1000)
    cur.execute("SELECT noc_blocked FROM fn_get_standing(%s,%s,CURRENT_DATE)", (SOC, apt))
    assert cur.fetchone()[0] is True
    assert scalar(cur, "SELECT fn_apartment_outstanding(%s)", (apt,)) == 1000
    assert scalar(cur, "SELECT receivables_outstanding FROM fn_apartment_dues_position(%s)", (apt,)) == 1000


def test_unverified_claim_is_owed_but_not_overdue_or_a_default(cur):
    # Reported-paid-awaiting-verification must not cost the owner the gate pass, a vote, candidacy or trigger s.22.
    apt = a_clear_apartment(cur)
    add_receivable(cur, apt, "2020-01-01", 1000, 0, "2020-01-10", "unverified")     # long past its due date
    cur.execute("SELECT dues_overdue, arrears_bye_law7, ineligible_vote, ineligible_stand, s22_blocked, dues_outstanding"
                " FROM fn_get_standing(%s,%s,CURRENT_DATE)", (SOC, apt))
    overdue, arrears, no_vote, no_stand, s22_blocked, confirmed = cur.fetchone()
    assert (overdue, arrears, confirmed) == (0, 0, 0)
    assert no_vote is False and no_stand is False
    assert s22_blocked is True                       # no confirmed default, so no service cut-off
    cur.execute("SELECT gate_pass, overdue_dues FROM fn_apartments_list(%s, NULL, NULL) WHERE id=%s", (SOC, apt))
    assert cur.fetchone() == (True, 0)
    assert scalar(cur, "SELECT fn_apartment_overdue_outstanding(%s)", (apt,)) == 0


def test_confirmed_dues_still_block_noc_with_the_old_message(cur):
    apt = a_clear_apartment(cur)
    add_receivable(cur, apt, "2020-01-01", 1000, 0, "2020-01-10", "pending")
    cur.execute("SELECT eligible, reason, outstanding FROM fn_check_noc_eligibility(%s)", (apt,))
    eligible, reason, outstanding = cur.fetchone()
    assert eligible is False and outstanding == 1000
    assert "not yet verified" not in reason


def test_my_pending_dues_counts_unverified_and_ties_to_its_drilldown(cur):
    apt = a_clear_apartment(cur)
    before = kpi_for_apartment(cur, "kpi_my_pending_dues", apt)
    add_receivable(cur, apt, "2020-01-01", 1000, 0, "2020-01-10", "unverified")
    add_receivable(cur, apt, "2020-02-01", 800, 300, "2020-02-10", "partial")
    got = kpi_for_apartment(cur, "kpi_my_pending_dues", apt)
    assert got == before + 1000 + 500
    listed = scalar(cur, "SELECT COALESCE(SUM(residual),0) FROM fn_receivables_named(%s,NULL,'owed',%s,'apartment')",
                    (SOC, apt))
    assert got == listed


def test_maintenance_due_counts_unverified(cur):
    apt = a_clear_apartment(cur)
    before = kpi(cur, "kpi_maintenance_due")
    add_receivable(cur, apt, "2020-01-01", 1000, 0, "2020-01-10", "unverified")
    assert kpi(cur, "kpi_maintenance_due") == before + 1000


# ── Receipts / Expenses ────────────────────────────────────────────
def test_expenses_exclude_asset_and_deposit_purchases(cur):
    want = scalar(cur, "SELECT COALESCE(SUM(amount),0) FROM expenses WHERE society_id=%s AND status='confirmed' "
                       "AND COALESCE(role,'other') NOT IN ('assets','deposits')", (SOC,))
    assert kpi(cur, "kpi_expenses_total") == want
    assert kpi(cur, "kpi_expenses_total") <= scalar(cur, "SELECT COALESCE(SUM(amount),0) FROM expenses WHERE society_id=%s AND status='confirmed'", (SOC,))


def test_receipts_exclude_asset_and_deposit_realisations(cur):
    want = scalar(cur, "SELECT COALESCE(SUM(amount),0) FROM receipts WHERE society_id=%s AND status='confirmed' "
                       "AND COALESCE(role,'other') NOT IN ('assets','deposits')", (SOC,))
    assert kpi(cur, "kpi_receipts_total") == want


# ── Payables ───────────────────────────────────────────────────────
def test_payables_this_month_is_pending_and_bounded(cur):
    before_total = kpi(cur, "kpi_payables_total")
    before_month = kpi(cur, "kpi_payables_this_month")
    cur.execute("""INSERT INTO payables (society_id, entity_id, role, acc_id, description, shift_date, amount, status)
                   SELECT %s, s.id, 'security', (SELECT id FROM accounts WHERE society_id=%s AND tab_name='Salary'),
                          x.d, CURRENT_DATE, x.amt, 'pending'
                     FROM (SELECT id FROM security_staff WHERE society_id=%s LIMIT 1) s,
                          (VALUES ('this month', 500::numeric)) x(d, amt)""", (SOC, SOC, SOC))
    cur.execute("""INSERT INTO payables (society_id, entity_id, role, acc_id, description, shift_date, amount, status)
                   SELECT %s, s.id, 'security', (SELECT id FROM accounts WHERE society_id=%s AND tab_name='Salary'),
                          'next month', date_trunc('month', CURRENT_DATE) + INTERVAL '1 month', 900, 'pending'
                     FROM (SELECT id FROM security_staff WHERE society_id=%s LIMIT 1) s""", (SOC, SOC, SOC))
    assert kpi(cur, "kpi_payables_total") == before_total + 1400
    assert kpi(cur, "kpi_payables_this_month") == before_month + 500
