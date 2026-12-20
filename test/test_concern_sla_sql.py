# test/test_concern_sla_sql.py
"""ENIP P3.2: the DB backstop for the concern SLA sweep. The function is SQL and
cannot be executed without a Postgres server here (CI runs it live); these
structural tests guard that it exists, uses the real concerns.status values
(open/assigned only — resolved/closed are excluded) and the default window, and
does not invent a priority column."""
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


def test_concern_sla_overdue_uses_real_statuses_and_default_window(sql):
    fn = _function(sql, "fn_concern_sla_overdue")
    assert "RETURNS TABLE (concern_id INT, age_hours NUMERIC, days_open INT)" in fn
    assert "FROM concerns c" in fn
    assert "c.status IN ('open', 'assigned')" in fn
    assert "resolved" not in fn and "closed" not in fn  # resolved/closed must not be overdue
    assert "INTERVAL '48 hours'" in fn           # the DEFAULT (normal) window
    # no invented priority column
    assert "priority" not in fn.lower()