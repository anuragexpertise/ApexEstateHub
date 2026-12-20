# test/test_dpdp_breach_sql.py
"""ENIP P2-2.2: the DB half of the breach-intimation task. The functions are SQL
and cannot be executed without a Postgres server here; CI runs them against a
real database (and a live acceptance test). These structural tests guard that the
functions exist, use the real breach_register columns (not a nonexistent
board_notified_at), notify serving committee office-bearers, and are idempotent
(never double-notify)."""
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


def test_intimation_due_function_uses_real_columns(sql):
    fn = _function(sql, "fn_dpdp_breach_intimation_due")
    assert "RETURNS TABLE (breach_id BIGINT, hours_overdue NUMERIC)" in fn
    assert "FROM breach_register b" in fn
    assert "intimation_sent = FALSE" in fn
    assert "b.status IN ('open', 'investigating')" in fn
    assert "INTERVAL '72 hours'" in fn
    # must NOT reference the nonexistent board_notified_at
    assert "board_notified_at" not in fn


def test_notify_function_notifies_board_and_marks_intimation(sql):
    fn = _function(sql, "fn_dpdp_notify_breach_intimation")
    assert "RETURNS INT" in fn
    assert "FROM committee_offices c" in fn
    assert "c.status = 'active'" in fn and "c.user_id IS NOT NULL" in fn
    assert "INSERT INTO notifications" in fn
    assert "notification_type" in fn and "'dpdp_breach'" in fn
    assert "intimation_sent = TRUE, intimation_at = NOW()" in fn
    # idempotent: returns 0 without notifying when already intimated
    assert "IF v_breach.intimation_sent THEN" in fn and "RETURN 0" in fn
    # refuses inside the 72-hour window
    assert "inside the 72-hour intimation window" in fn