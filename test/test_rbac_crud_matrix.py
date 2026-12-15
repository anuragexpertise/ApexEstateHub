# test/test_rbac_crud_matrix.py
"""RBAC streamlining: the new/view/edit/delete bridge over the capability matrix, and the raw-SQL writer guard.
Pure unit tests; no DB."""
from __future__ import annotations

import importlib.util
import textwrap
from pathlib import Path

import pytest

from app.security import authorization as az
from app.security.authorization import Cap

ROOT = Path(__file__).resolve().parent.parent


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── CRUD bridge ──────────────────────────────────────────────────────────────
def test_every_capability_is_classed_under_a_known_verb():
    assert set(az.CAP_VERBS) == set(az.CAPABILITIES)
    for cap, verbs in az.CAP_VERBS.items():
        assert verbs and verbs <= set(az.CRUD_VERBS), cap


def test_crud_matrix_covers_every_role_and_verb():
    m = az.crud_matrix()
    assert set(m) == set(az.DEFAULT_CAPABILITIES)
    for role, row in m.items():
        assert set(row) == set(az.CRUD_VERBS), role


def test_crud_matrix_is_derived_from_the_capability_matrix():
    """Nothing is granted in the CRUD view that capabilities_of() would not grant."""
    cm = az.capability_matrix()
    for role, row in az.crud_matrix().items():
        flat = {c for caps in row.values() for c in caps}
        baseline = set() if role == az.PLATFORM_OPERATOR else az._BASELINE
        assert flat == set(cm[role]) | baseline, role


def test_only_the_treasurer_can_delete_and_it_is_a_reversal_not_a_row_delete():
    assert az.roles_with_verb("delete") == ["treasurer"]
    assert az.CAP_VERBS[Cap.FINANCE_REVERSE] == {"delete"}


def test_read_only_roles_hold_no_new_edit_delete_or_act():
    m = az.crud_matrix()
    for role in (az.AUDITOR, az.STAFF):
        for verb in ("new", "edit", "delete", "act"):
            assert m[role][verb] == [], (role, verb)


def test_maker_and_checker_verbs_stay_apart():
    """The accountant prepares ('new'); approval and posting-as-checker are not the accountant's alone."""
    m = az.crud_matrix()
    assert Cap.FINANCE_PAYMENT_PREPARE in m["accountant"]["new"]
    assert Cap.FINANCE_PAYMENT_APPROVE not in m["accountant"]["act"]
    assert Cap.FINANCE_PAYMENT_APPROVE in m["treasurer"]["act"]
    assert Cap.FINANCE_PAYMENT_PREPARE not in m["treasurer"]["new"]


def test_platform_operator_has_no_baseline_and_no_tenant_verbs():
    row = az.crud_matrix()[az.PLATFORM_OPERATOR]
    assert Cap.NOTIFICATION_SELF_READ not in {c for caps in row.values() for c in caps}
    assert row["delete"] == [] and row["act"] == []


def test_unknown_verb_matches_no_role():
    assert az.roles_with_verb("drop") == []


# ── raw-SQL writer guard ─────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def guard():
    return _load_script("check_writer_guards")


def _write(tmp_path, body: str) -> Path:
    (tmp_path / "x_callbacks.py").write_text(textwrap.dedent(body), encoding="utf-8")
    return tmp_path


def test_repository_has_no_unguarded_raw_sql_writer(guard):
    assert guard.find_unguarded() == []


def test_guard_flags_a_writer_with_no_role_check(guard, tmp_path):
    d = _write(tmp_path, '''
        @app.callback(Output("o", "children"), Input("b", "n_clicks"))
        @require_session
        def mark_filed(n):
            db._execute("UPDATE rcm_liability SET gstr_filed = TRUE WHERE society_id = %s", (1,))
    ''')
    assert guard.find_unguarded(d) == [("x_callbacks.py", 4, "mark_filed")]


def test_guard_accepts_a_server_side_role_check(guard, tmp_path):
    d = _write(tmp_path, '''
        @app.callback(Output("o", "children"), Input("b", "n_clicks"))
        @require_session
        def mark_filed(n):
            if get_current_user_role() not in ("admin", "accountant"):
                return None
            db._execute("UPDATE rcm_liability SET gstr_filed = TRUE WHERE society_id = %s", (1,))
    ''')
    assert guard.find_unguarded(d) == []


def test_guard_accepts_a_capability_decorator(guard, tmp_path):
    d = _write(tmp_path, '''
        @app.callback(Output("o", "children"), Input("b", "n_clicks"))
        @require_session
        @require_action(Cap.FINANCE_PERIOD_CLOSE, "fy_lock")
        def lock(n):
            db._execute("INSERT INTO fy_locks VALUES (%s)", (1,))
    ''')
    assert guard.find_unguarded(d) == []


def test_guard_ignores_reads_and_non_callbacks(guard, tmp_path):
    d = _write(tmp_path, '''
        @app.callback(Output("o", "children"), Input("b", "n_clicks"))
        @require_session
        def show(n):
            return db._execute("SELECT * FROM rcm_liability", fetch_all=True)

        def helper():
            db._execute("DELETE FROM rcm_liability")
    ''')
    assert guard.find_unguarded(d) == []
