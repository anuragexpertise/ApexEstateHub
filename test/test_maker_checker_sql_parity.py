# test/test_maker_checker_sql_parity.py
"""fn_mc_rules() in database/estatehub.sql must equal app/security/maker_checker.RULES, row for row. No database needed:
the SQL file is parsed. Change a rule in both places, or this fails (the live parity test checks the same against a server)."""
from __future__ import annotations

import re
from pathlib import Path

from app.security import maker_checker as mc

SQL = (Path(__file__).resolve().parent.parent / "database" / "estatehub.sql").read_text(encoding="utf-8")
ROW = re.compile(r"\(\s*'(\w+)',\s*'(\w+)',\s*'(\w+)',\s*'(\w+)',\s*ARRAY\[([^\]]*)\]::TEXT\[\],\s*(\d+)\s*\)")


def _sql_rows():
    a = SQL.index("CREATE OR REPLACE FUNCTION fn_mc_rules()")
    b = SQL.index(") AS t (domain, activity, action, maker_class, checker_classes, signees)", a)
    out = set()
    for d, act, action, maker, checkers, n in ROW.findall(SQL[a:b]):
        out.add((d, act, action, maker, frozenset(re.findall(r"'(\w+)'", checkers)), int(n)))
    return out


def _py_rows():
    return {(r.domain, r.activity, r.action, m, frozenset(r.checkers), r.signees) for r in mc.RULES for m in r.makers}


def test_sql_rule_table_equals_the_python_table():
    sql, py = _sql_rows(), _py_rows()
    assert sql == py, f"only in SQL: {sorted(map(str, sql - py))}\nonly in Python: {sorted(map(str, py - sql))}"


def test_no_leftover_system_auto_class():
    assert "system_auto" not in SQL


def test_the_hooks_are_in_place():
    for needle in ("v_mc_err := fn_mc_gate_expense(", "fn_mc_check_error(p_society_id, p_creator, p_verifier",
                   "CREATE TRIGGER trg_receipts_zz_mc_reversal", "CREATE TRIGGER trg_expenses_zz_mc_reversal"):
        assert needle in SQL, needle


def test_application_code_never_switches_the_maintenance_flag_on():
    """The bypass is for DBAs, migrations and test fixtures. If app/ ever mentions it, the approval flow can be skipped."""
    root = Path(__file__).resolve().parent.parent / "app"
    hits = [str(p) for p in root.rglob("*.py") if "mc_maintenance" in p.read_text(encoding="utf-8", errors="ignore")]
    assert hits == []
