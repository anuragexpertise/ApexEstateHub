"""ENIP P1.2 regression guard (no database needed). The hold gate shipped unable to run: security_staff has `active`
(not `is_active`) and the loop bodies used the FROM aliases e/ma instead of the loop record r. PL/pgSQL only resolves
those at call time, so the schema loaded cleanly and nothing noticed. The behavioural proof is in
test/test_enip_followups_live.py; this keeps the specific mistakes from returning in CI without a database."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

SQL = (Path(__file__).resolve().parent.parent / "database" / "estatehub.sql").read_text()


def _fn(name: str) -> str:
    a = SQL.index(f"CREATE OR REPLACE FUNCTION {name}(")
    return SQL[a:SQL.index("$$;", SQL.index("$$", a) + 2) + 3]


@pytest.mark.parametrize("name", ["fn_labour_compliance_check", "fn_labour_invoice_hold_gate"])
def test_security_staff_uses_its_real_active_column(name):
    assert "ss.is_active" not in _fn(name)
    assert "ss.active" in _fn(name)


def test_compliance_loops_read_the_loop_record_not_the_from_aliases():
    body = _fn("fn_labour_compliance_check")
    loop_bodies = body.split("LOOP")[1:]
    assert len(loop_bodies) >= 2
    assert not re.search(r"=\s*e\.name\b", body) and not re.search(r"=\s*ma\.agency_name\b", body)
    assert "= r.name" in body and "= r.agency_name" in body


def test_no_entities_row_is_decided_by_a_flag_not_by_FOUND():
    body = _fn("fn_labour_compliance_check")
    assert "IF NOT FOUND" not in body and "IF NOT v_any" in body


def test_security_staff_and_employees_are_covered_by_the_gate():
    gate = _fn("fn_labour_invoice_hold_gate")
    assert "FROM security_staff ss" in gate and "FROM employees e" in gate and "FROM manpower_agencies ma" in gate
