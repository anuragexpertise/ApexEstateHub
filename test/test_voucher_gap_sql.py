# test/test_voucher_gap_sql.py
"""ENIP P1-1.3 — the per-society voucher series is gapless on INSERT and exposes a
gap report. These are structural regression tests on database/estatehub.sql (the
function bodies are SQL and cannot be executed without a Postgres server here; CI
runs the live acceptance test against a real database).

Asserts:
  * society_voucher_seq + the source-voucher trigger assign the next number per
    journal and reuse it for every leg (gapless assignment);
  * fn_voucher_gap_report exists, reads the sequence and the ledger, and detects
    both a hole (removed journal) and a number above the high-water mark (out of
    sync);
  * the existing fn_verify_ledger_chain (ledger_seq gap detector) is still present.
"""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def sql() -> str:
    return (ROOT / "database" / "estatehub.sql").read_text()


def _function(sql: str, name: str) -> str:
    start = sql.index(f"CREATE OR REPLACE FUNCTION {name}(")
    end = sql.index("$$;", start) + len("$$;")
    return sql[start:end]


def test_voucher_sequence_is_gapless_on_insert(sql):
    # The trigger takes the next number from the society sequence for a new
    # journal and reuses it for the remaining legs (voucher_no shared by journal).
    assert "CREATE TABLE society_voucher_seq" in sql
    trig = _function(sql, "trg_transactions_source_voucher")
    assert "ON CONFLICT (society_id) DO UPDATE SET last_no = society_voucher_seq.last_no + 1" in trig
    assert "RETURNING last_no INTO v_no" in trig
    # it reuses the journal's existing number rather than issuing a new one
    assert "WHERE society_id = NEW.society_id AND journal_id = NEW.journal_id" in trig


def test_gap_report_detects_hole_and_out_of_sync(sql):
    fn = _function(sql, "fn_voucher_gap_report")
    assert "RETURNS TABLE (society_id INT, voucher_no INT, problem TEXT)" in fn
    assert "society_voucher_seq" in fn and "FROM transactions" in fn
    # a hole: a number in [1, last_no] with no transaction
    assert "generate_series" in fn
    assert "voucher number gap (a journal was removed)" in fn
    # out of sync: a number above the sequence high-water mark
    assert "voucher number above the sequence high-water mark" in fn
    assert "u.voucher_no > s.max_no" in fn


def test_ledger_gap_detector_still_present(sql):
    fn = _function(sql, "fn_verify_ledger_chain")
    assert "sequence gap (a row was removed)" in fn
    assert "link to previous row broken" in fn