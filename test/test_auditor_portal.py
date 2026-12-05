"""Hermetic tests for the Auditor portal: check logic, scoping, and the role gate."""
from datetime import date

import pytest
from dash.exceptions import PreventUpdate

from app.services import auditor_checks as ac


class _Rec:
    """Records every query; returns canned rows chosen by a substring of the SQL."""
    def __init__(self, canned):
        self.canned, self.calls = canned, []

    def execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        self.calls.append((sql, params))
        for needle, rows in self.canned.items():
            if needle in sql:
                return rows
        return []


@pytest.fixture
def rec(monkeypatch):
    def make(canned):
        r = _Rec(canned)
        monkeypatch.setattr(ac, "db", r)
        return r
    return make


def test_empty_result_is_pass_and_rows_are_finding(rec):
    rec({})
    assert ac.run("ledger_chain", 7)["status"] == "pass"
    rec({"fn_verify_ledger_chain": [{"society_id": 7, "ledger_seq": 3, "transaction_id": 9, "problem": "x"}]})
    res = ac.run("ledger_chain", 7)
    assert res["status"] == "finding" and res["total"] == 1 and res["rows"][0][3] == "x"


def test_society_is_always_a_bound_parameter(rec):
    r = rec({})
    for key in ("ledger_chain", "integrity", "cash_vouchers", "receipt_chains", "anchors"):
        ac.run(key, 42)
    assert r.calls and all(p and p[0] == 42 for _, p in r.calls)


def test_checks_only_ever_select(rec):
    r = rec({})
    for key in ac.SIMPLE_CHECKS:
        ac.run(key, 1)
    ac.run("cashbook", 1, day="2026-10-01")
    ac.run("receipt_chain_one", 1, acc_id=5)
    assert all(sql.lstrip().upper().startswith("SELECT") for sql, _ in r.calls)


def test_cashbook_agrees_vs_differs(rec):
    rec({"fn_cashbook_reconciliation": [{"status": "agrees"}]})
    assert ac.run("cashbook", 1, day="2026-10-01")["status"] == "pass"
    rec({"fn_cashbook_reconciliation": [{"status": "DIFFERS: cash in hand does not match the books"}]})
    assert ac.run("cashbook", 1, day=date(2026, 10, 1))["status"] == "finding"


def test_broken_receipt_chain_is_a_finding(rec):
    rec({"fn_verify_all_receipt_chains": [{"account_id": 1, "is_valid": True}, {"account_id": 2, "is_valid": False}]})
    assert ac.run("receipt_chains", 1)["status"] == "finding"


def test_tamper_guards_flag_missing_and_disabled(rec):
    ok = [{"tgname": t, "table_name": tbl, "tgenabled": "O"} for tbl, t, _ in ac.TAMPER_GUARDS]
    rec({"pg_trigger": ok})
    assert ac.run("tamper_guards", 1)["status"] == "pass"
    ok[0] = dict(ok[0], tgenabled="D")
    rec({"pg_trigger": ok})
    assert ac.run("tamper_guards", 1)["status"] == "finding"
    rec({"pg_trigger": ok[1:]})
    assert ac.run("tamper_guards", 1)["status"] == "finding"


def test_resolution_of_another_society_is_refused(rec):
    r = rec({})  # ownership lookup returns nothing
    res = ac.run("resolution", 1, resolution_id=99)
    assert res["status"] == "error"
    assert not any("fn_resolution_vote_summary" in sql for sql, _ in r.calls)


def test_missing_inputs_skip_and_unknown_check_errors(rec):
    rec({})
    assert ac.run("receipt_chain_one", 1, acc_id="")["status"] == "skipped"
    assert ac.run("resolution", 1, resolution_id=None)["status"] == "skipped"
    assert ac.run("drop_table", 1)["status"] == "error"


def test_db_failure_becomes_error_result(monkeypatch):
    class Boom:
        def execute(self, *a, **k):
            raise RuntimeError("function does not exist")
    monkeypatch.setattr(ac, "db", Boom())
    res = ac.run("integrity", 1)
    assert res["status"] == "error" and "function does not exist" in res["note"]


# ── role gate ────────────────────────────────────────────────────────────────
def _callbacks(monkeypatch, role, sid=5, uid=1):
    from app.dash_apps.callbacks import auditor_callbacks as cb
    monkeypatch.setattr(cb, "get_current_user_role", lambda: role)
    monkeypatch.setattr(cb, "get_current_society_id", lambda: sid)
    import app.security.guards as g
    monkeypatch.setattr(g, "get_current_user_id", lambda: uid)

    class App:
        fns = {}

        def callback(self, *a, **k):
            return lambda f: (self.fns.__setitem__(f.__name__, f), f)[1]
    app = App()
    cb.register_auditor_callbacks(app)
    return cb, app.fns


def test_only_auditor_role_gets_data(monkeypatch):
    cb, _ = _callbacks(monkeypatch, "admin")
    assert cb._scope() is None
    cb, _ = _callbacks(monkeypatch, "auditor", sid=5)
    assert cb._scope() == 5


def test_no_session_is_a_silent_no_op(monkeypatch):
    _, fns = _callbacks(monkeypatch, "auditor", uid=None)
    with pytest.raises(PreventUpdate):
        fns["run_checks"]([None] * 10, 1, None, None, None)


# ── MSME creditor screening (item 15) ────────────────────────────────────────
class _MsmeRec:
    """Canned rows for msme_creditors: vendors, payables, expenses, vendor_aging."""
    def __init__(self, canned):
        self.canned, self.calls = canned, []

    def execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        self.calls.append((sql, params))
        s = sql.upper()
        if "FN_CREDITORS_SPLIT" in s:
            return self.canned.get("fn_creditors_split", [{"mse_dues": 0, "other_dues": 0, "total_dues": 0}])
        if "FROM VENDORS" in s:
            return self.canned.get("vendors", [])
        if "FROM PAYABLES" in s:
            return self.canned.get("payables", [])
        if "FROM EXPENSES" in s:
            return self.canned.get("expenses", [])
        if "FN_VENDOR_AGING" in s:
            return self.canned.get("vendor_aging", {"bucket_46_90": 0, "bucket_90_plus": 0})
        return []


@pytest.fixture
def msme_rec(monkeypatch):
    def make(canned):
        r = _MsmeRec(canned)
        monkeypatch.setattr(ac, "db", r)
        return r
    return make


def test_msme_creditors_pass_when_no_vendors(msme_rec):
    msme_rec({"fn_creditors_split": [{"mse_dues": 10000, "other_dues": 20000, "total_dues": 30000}]})
    res = ac.run("msme_creditors", 1)
    assert res["status"] == "pass"
    assert res["rows"] == []


def test_msme_creditors_flags_msme_past45(msme_rec, monkeypatch):
    orig = ac.vendor_aging
    ac.vendor_aging = lambda sid, vid: {"bucket_46_90": 5000, "bucket_90_plus": 2000}
    try:
        msme_rec({
            "fn_creditors_split": [{"mse_dues": 10000, "other_dues": 20000, "total_dues": 30000}],
            "vendors": [{"id": 1, "name": "MicroVendor", "msme_registered": True, "outstanding": 7000}],
            "payables": [],
            "expenses": [],
        })
        res = ac.run("msme_creditors", 1)
        assert res["status"] == "finding"
        assert len(res["rows"]) == 1
        assert res["columns"][0] == "vendor"
        assert res["rows"][0][0] == "MicroVendor"
        assert res["rows"][0][1] == "Yes"
        assert res["rows"][0][6] == "YES"
    finally:
        ac.vendor_aging = orig


def test_msme_creditors_pass_when_msme_current(msme_rec, monkeypatch):
    orig = ac.vendor_aging
    ac.vendor_aging = lambda sid, vid: {"bucket_46_90": 0, "bucket_90_plus": 0}
    try:
        msme_rec({
            "fn_creditors_split": [{"mse_dues": 10000, "other_dues": 20000, "total_dues": 30000}],
            "vendors": [{"id": 1, "name": "MicroVendor", "msme_registered": True, "outstanding": 7000}],
            "payables": [],
            "expenses": [],
        })
        res = ac.run("msme_creditors", 1)
        assert res["status"] == "pass"
        assert len(res["rows"]) == 1
        assert res["rows"][0][6] == "no"
    finally:
        ac.vendor_aging = orig


# ── TDS completeness (item 15) ───────────────────────────────────────────────
class _TdsRec:
    def __init__(self, canned):
        self.canned, self.calls = canned, []

    def execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        self.calls.append((sql, params))
        s = sql.upper()
        if "FROM EXPENSES" in s and "VENDORS" in s:
            return self.canned.get("expenses_vendors", [])
        return []


@pytest.fixture
def tds_rec(monkeypatch):
    def make(canned):
        r = _TdsRec(canned)
        monkeypatch.setattr(ac, "db", r)
        return r
    return make


def test_tds_completeness_pass(tds_rec):
    tds_rec({"expenses_vendors": []})
    res = ac.run("tds_completeness", 1)
    assert res["status"] == "pass"
    assert res["rows"] == []


def test_tds_completeness_finding(tds_rec):
    tds_rec({
        "expenses_vendors": [
            {"id": 1, "expense_date": "2026-05-01", "vendor": "Vendor X", "amount": 10000,
             "tds_section": "194C", "tds_deducted": 0},
        ],
    })
    res = ac.run("tds_completeness", 1)
    assert res["status"] == "finding"
    assert len(res["rows"]) == 1
    assert res["columns"][4] == "tds_section"
    assert res["rows"][0][4] == "194C"
    assert res["columns"][1] == "expense_date"


def test_tds_completeness_sql_uses_real_expense_columns_and_tds_pct_rule(tds_rec):
    """Guards the two column names that once broke the check on a real schema (trx_date, tds_amount):
    expenses has expense_date and tds_pct, and "deducted" means tds_pct > 0."""
    r = tds_rec({"expenses_vendors": []})
    ac.run("tds_completeness", 1)
    sql = r.calls[0][0]
    assert "trx_date" not in sql and "tds_amount" not in sql
    assert "e.expense_date" in sql
    assert "COALESCE(e.tds_pct, 0) <= 0" in sql
