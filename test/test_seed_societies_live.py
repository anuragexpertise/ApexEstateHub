"""Seeded databases: Sunrise (1) and Apple Farms (2) both UP_AOA_2010, master data filled, Apple Farms at zero."""
import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

pytestmark = [pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON), pytest.mark.postgres_integration]

# Columns that stay NULL by design (state that does not exist for these rows).
OK_EMPTY = {
    "events": {"cancelled_at", "cancelled_by"},
    "vendors": {"rcm_category", "msme_udyam_number"},
    "committee_offices": {"term_end", "elected_via_poll_id", "ended_at", "ended_reason"},
    "assets": {"last_depreciation_date", "disposed_at", "sale_value", "sale_acc_id", "disposed_by",
               "gst_disposal_liability"},
}
TABLES = ("apartments", "vendors", "security_staff", "committee_offices", "assets", "concerns", "events",
          "patrol_locations", "patrol_scans")


@pytest.fixture()
def cur():
    from database import seed
    conn = seed.get_conn()
    c = conn.cursor()
    yield c
    conn.rollback()
    conn.close()


@pytest.mark.parametrize("sid", (1, 2))
def test_regime_and_no_unexpected_empty_columns(cur, sid):
    cur.execute("SELECT 1 AS x FROM societies WHERE id=%s", (sid,))
    if not cur.fetchone():
        pytest.skip(f"society {sid} not seeded")
    cur.execute("SELECT regime_code FROM society_legal_regime WHERE society_id=%s", (sid,))
    assert cur.fetchone()["regime_code"] == "UP_AOA_2010"
    for t in TABLES:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=%s", (t,))
        for col in [r["column_name"] for r in cur.fetchall()]:
            if col in OK_EMPTY.get(t, ()):
                continue
            cur.execute(f"SELECT COUNT(*) AS n FROM {t} WHERE society_id=%s AND ({col} IS NULL OR {col}::text='')", (sid,))
            assert cur.fetchone()["n"] == 0, f"{t}.{col} has empty values for society {sid}"


def test_apple_farms_is_society_2_with_zero_balances(cur):
    cur.execute("SELECT name FROM societies WHERE id=2")
    row = cur.fetchone()
    if not row:
        pytest.skip("Apple Farms not seeded")
    assert row["name"] == "Apple Farms"
    cur.execute("SELECT COUNT(*) AS n FROM transactions WHERE society_id=2")
    assert cur.fetchone()["n"] == 0
    cur.execute("SELECT COUNT(*) AS n FROM brought_forward WHERE society_id=2 AND bf_amount <> 0")
    assert cur.fetchone()["n"] == 0
    for table, n in (("apartments", 10), ("vendors", 10), ("security_staff", 10)):
        cur.execute(f"SELECT COUNT(*) AS n FROM {table} WHERE society_id=2")
        assert cur.fetchone()["n"] == n
    cur.execute("SELECT COUNT(*) AS n FROM committee_offices WHERE society_id=2 AND status='active'")
    assert cur.fetchone()["n"] == 10


def test_history_journals_when_present_are_balanced_and_tie_to_brought_forward(cur):
    cur.execute("SELECT COUNT(*) AS n FROM bank_statement_lines WHERE society_id=1 AND onboarding_history")
    if not cur.fetchone()["n"]:
        pytest.skip("Sunrise seeded without --history")
    cur.execute("""SELECT journal_id, SUM(CASE WHEN entry_side='Dr' THEN amount ELSE -amount END) AS d
                     FROM transactions WHERE society_id=1 AND source_table='bank_statement_lines' GROUP BY journal_id""")
    assert all(r["d"] == 0 for r in cur.fetchall())
    cur.execute("""SELECT SUM(CASE WHEN t.entry_side='Dr' THEN t.amount ELSE -t.amount END) AS net
                     FROM transactions t WHERE t.society_id=1 AND t.source_table='bank_statement_lines' AND t.acc_id=1311""")
    assert cur.fetchone()["net"] == 0          # opening at calc start == brought forward at the control date


def test_historical_pending_receivables_tie_to_the_debtors_brought_forward(cur):
    cur.execute("SELECT COALESCE(SUM(amount - paid_amount),0) AS d FROM receivables WHERE society_id=1 AND role='apartment' "
                "AND period_month < '2026-04-01' AND status IN ('pending','partial')")
    hist = cur.fetchone()["d"]
    if not hist:
        pytest.skip("Sunrise not seeded")
    cur.execute("SELECT bf_amount FROM brought_forward WHERE society_id=1 AND acc_id=1510 ORDER BY financial_year DESC LIMIT 1")
    assert hist == cur.fetchone()["bf_amount"]
    cur.execute("SELECT COUNT(*) AS n FROM receivables WHERE society_id=1 AND role='apartment' "
                "AND period_month >= '2026-04-01' AND status IN ('pending','partial')")
    assert cur.fetchone()["n"] > 0, "current-year pending receivables must exist too"


def test_an_event_can_be_edited(cur):
    """Regression: trg_events_updated used to fail on every UPDATE (events had no updated_at column)."""
    cur.execute("SELECT id FROM events WHERE society_id=1 LIMIT 1")
    row = cur.fetchone()
    if not row:
        pytest.skip("no events seeded")
    cur.execute("UPDATE events SET venue = venue WHERE id=%s", (row["id"],))
    assert cur.rowcount == 1
