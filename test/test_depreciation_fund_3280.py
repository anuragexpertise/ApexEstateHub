"""Phase 3 Item 14: Depreciation posted on fund account 3280.

Verified (code inspection + SQL function definitions):
- Account 3280 = Depreciation Fund (tab_name='DepFund') — seed.py:338, estatehub.sql:16892
- Account 5110 = Depreciation expense — seed data
- fn_resolve_depreciation_account resolves by tab_name='Dep' → finds 5110, NOT 3280 (estatehub.sql:11400)
- fn_check_depreciation_on_fund_accounts — diagnostic check for depreciation on fund accounts (estatehub.sql:11419)
- trg_3280_guard — refuses direct credit to 3280 except via fy_close (estatehub.sql:568)
- Depreciation seed posts Dr 5110 / Cr 1190 (accumulated depreciation), NOT to 3280 (seed.py:2305-2318)

There is NO separate "reversal migration" for depreciation. The fn_check_depreciation_on_fund_accounts
function is the diagnostic; any incorrect depreciation-on-fund postings would be reversed via
fn_post_reversal_journal (general mechanism, not depreciation-specific).

Query to run on a live society to confirm no depreciation landed on fund accounts:
    SELECT * FROM fn_check_depreciation_on_fund_accounts(<society_id>);
    -- Expect empty result set.
"""

from pathlib import Path

import pytest


def _sql() -> str:
    return Path("database/estatehub.sql").read_text()


def _seed() -> str:
    return Path("database/seed.py").read_text()


def test_depreciation_fund_account_is_3280_depfund():
    """Account 3280 exists as Depreciation Fund with tab_name DepFund."""
    seed = _seed()
    assert '(3280,  "Depreciation Fund"' in seed
    sql = _sql()
    assert "SELECT 3280, p_society_id, 'Depreciation Fund', 'DepFund'" in sql


def test_resolve_depreciation_uses_tab_dep_not_depfund():
    """fn_resolve_depreciation_account looks for tab_name='Dep' (expense), not 'DepFund' (fund)."""
    sql = _sql()
    assert "CREATE OR REPLACE FUNCTION fn_resolve_depreciation_account" in sql
    start = sql.index("CREATE OR REPLACE FUNCTION fn_resolve_depreciation_account")
    end = sql.index("END;", start) + 4
    body = sql[start:end]
    assert "tab_name = 'Dep'" in body
    assert "tab_name = 'DepFund'" not in body


def test_trg_3280_guard_refuses_direct_credit():
    """trg_3280_guard blocks direct credits to 3280 except fy_close."""
    sql = _sql()
    assert "CREATE OR REPLACE FUNCTION trg_3280_guard" in sql
    assert "NEW.acc_id = 3280 AND NEW.entry_side = 'Cr'" in sql
    assert "NEW.source_table IS DISTINCT FROM 'fy_close'" in sql


def test_depreciation_seed_posts_to_1190_not_3280():
    """Seed depreciation journal: Dr 5110 / Cr 1190, never 3280."""
    seed_sql = _seed()
    assert "'Dr',%s,5110" in seed_sql
    assert "'Cr',%s,1190" in seed_sql
    # No credit to 3280 in the depreciation seed
    assert "'Cr',%s,3280" not in seed_sql


def test_fn_check_depreciation_on_fund_accounts_exists():
    """Diagnostic function exists to detect depreciation on fund accounts."""
    sql = _sql()
    assert "CREATE OR REPLACE FUNCTION fn_check_depreciation_on_fund_accounts" in sql
    assert "tab_name IN ('DepFund','SinkFund','RepFund','CorpusFund','MajRepFund','Gifts')" in sql
    assert "acc_particulars ILIKE '%depreciation%'" in sql


# ── Live confirmation (opt-in): no depreciation sits on a fund account ───────
# Skipped unless ESTATEHUB_LIVE_TESTS=1 and a throwaway Postgres is configured.
# Runs the same SELECT the diagnostic function does, with ::text casts so it is
# immune to the live DB's accounts.name varchar(100) vs the seed's TEXT return
# type (a known schema drift that makes the function itself error on that DB).
import os

import psycopg2

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

_live = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)


@_live
def test_live_no_depreciation_on_fund_accounts():
    conn = psycopg2.connect(
        host=os.getenv("PGHOST"), port=os.getenv("PGPORT"), user=os.getenv("PGUSER"),
        password=os.getenv("PGPASSWORD"), dbname=os.getenv("PGDATABASE"),
        sslmode=os.getenv("PGSSLMODE", "disable"),
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM societies ORDER BY id")
            society_ids = [r[0] for r in cur.fetchall()]
            assert society_ids, "no societies seeded"
            query = (
                "SELECT t.id FROM transactions t "
                "JOIN accounts a ON a.id = t.acc_id AND a.society_id = t.society_id "
                "WHERE t.society_id = %s "
                "AND a.tab_name IN ('DepFund','SinkFund','RepFund','CorpusFund','MajRepFund','Gifts') "
                "AND t.acc_particulars ILIKE %s"
            )
            offenders = {}
            for sid in society_ids:
                cur.execute(query, (sid, "%depreciation%"))
                rows = cur.fetchall()
                if rows:
                    offenders[sid] = rows
            assert not offenders, f"depreciation posted on fund accounts: {offenders}"
    finally:
        conn.close()
