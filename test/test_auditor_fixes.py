"""Hermetic tests for the Auditor-portal review fixes:

1. instrument verification: valid audit JSON, one transaction
2. instrument verification and the legal check are scoped to the society's regime
3. 'Run all and store signed results' covers every society-wide check and is all-or-nothing
4. the audit_check_runs append-only guard is checked, and has a TRUNCATE guard in the schema
5. the TDS check reports the true total, not just the rows listed
"""
import json
import re
from contextlib import contextmanager
from pathlib import Path

import pytest

from app.dash_apps.pages import auditor_page
from app.services import audit_runs
from app.services import auditor_checks as ac
from app.services import document_signing as ds
from app.services import instrument_verification as iv
from app.services import signing_service

SCHEMA = (Path(__file__).resolve().parent.parent / "database" / "estatehub.sql").read_text(encoding="utf-8")


# ── fakes ─────────────────────────────────────────────────────────────────────
class FakeCur:
    def __init__(self, db):
        self.db, self._row = db, None

    def execute(self, sql, params=None):
        self.db.txn_writes.append((sql, params))
        if self.db.fail_on and self.db.fail_on in sql:
            raise RuntimeError("ERROR: boom\nCONTEXT: x")
        if "INSERT INTO audit_check_runs" in sql:
            self.db.next_id += 1
            self._row = {"id": self.db.next_id}

    def fetchone(self):
        return self._row


class FakeDB:
    """_execute answers reads by substring; _conn() is one transaction whose statements are recorded in txn_writes."""

    def __init__(self, user_role="auditor", society_regime="UP_AOA_2010", instruments=None, treasurer=False):
        self.user_role, self.society_regime, self.treasurer = user_role, society_regime, treasurer
        self.instruments = instruments if instruments is not None else {1: "UP_AOA_2010", 2: "CENTRAL", 3: "KARNATAKA_AOA"}
        self.txn_writes, self.conn_opened, self.fail_on, self.next_id = [], 0, None, 0
        self.reads = []

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        self.reads.append((sql, params))
        if "FROM users" in sql:
            return {"role": self.user_role}
        if "society_legal_regime" in sql:
            return {"regime_code": self.society_regime} if self.society_regime else None
        if "FROM legal_instrument_catalog" in sql:
            rc = self.instruments.get(params[0])
            return {"regime_code": rc} if rc else None
        if "FROM resolutions" in sql:
            return {"id": 11}
        if "NOW()" in sql:
            import datetime
            return {"t": datetime.datetime(2026, 12, 19, 10, 0, 0, 123456)}
        return None

    @contextmanager
    def _conn(self):
        self.conn_opened += 1
        yield type("C", (), {"cursor": lambda s: FakeCur(self)})()


@pytest.fixture(autouse=True)
def no_serving_offices(monkeypatch):
    monkeypatch.setattr(ds, "serving_offices", lambda *a, **k: [])


# ── 1. audit JSON + atomicity ─────────────────────────────────────────────────
@pytest.mark.parametrize("notif", ["G.O. 12/2023", "GO\\12\\2023", "Line1\nLine2", 'He said "x"', "tab\there"])
def test_verify_audit_payload_is_always_valid_json(notif):
    db = FakeDB()
    assert iv.verify(5, 9, 1, notif, "https://example.gov.in/act", "CA/2026/1", db=db) == "verified"
    audit = [w for w in db.txn_writes if "INSERT INTO audit_events" in w[0]]
    assert len(audit) == 1
    payload = json.loads(audit[0][1][-1])           # used to raise for a backslash / newline
    assert payload["notification_no"] == notif and payload["role"] == "auditor" and payload["regime"] == "UP_AOA_2010"


def test_verify_and_audit_row_share_one_transaction():
    db = FakeDB()
    iv.verify(5, 9, 1, "N-1", "https://example.gov.in/a", "CA/1", db=db)
    assert db.conn_opened == 1
    assert [("fn_verify_instrument" in s) for s, _ in db.txn_writes] == [True, False]
    assert "INSERT INTO audit_events" in db.txn_writes[1][0]


def test_verify_failure_is_a_refusal_with_the_database_reason():
    db = FakeDB()
    db.fail_on = "fn_verify_instrument"
    with pytest.raises(ds.SigningRefused) as e:
        iv.verify(5, 9, 1, "N-1", "https://example.gov.in/a", "CA/1", db=db)
    assert str(e.value) == "boom"                     # first line only, "ERROR:" stripped
    assert not any("INSERT INTO audit_events" in s for s, _ in db.txn_writes)   # never reached: nothing half-written


def test_audit_insert_failure_surfaces_inside_the_same_transaction():
    db = FakeDB()
    db.fail_on = "INSERT INTO audit_events"
    with pytest.raises(ds.SigningRefused):
        iv.verify(5, 9, 1, "N-1", "https://example.gov.in/a", "CA/1", db=db)
    assert db.conn_opened == 1                        # the real _conn() rolls the verification back with it


def test_non_verifier_is_refused_before_anything_is_read_or_written():
    db = FakeDB(user_role="accountant")
    with pytest.raises(ds.SigningRefused):
        iv.verify(5, 9, 1, "N", "https://x.in", "O", db=db)
    assert db.conn_opened == 0


# ── 2. regime scoping ─────────────────────────────────────────────────────────
def test_instrument_of_another_regime_is_refused_and_nothing_written():
    db = FakeDB(society_regime="UP_AOA_2010")
    with pytest.raises(ds.SigningRefused, match="regime"):
        iv.verify(5, 9, 3, "N", "https://x.in", "O", db=db)
    assert db.conn_opened == 0 and db.txn_writes == []


@pytest.mark.parametrize("inst_id", [1, 2])            # own regime, and CENTRAL
def test_own_regime_and_central_instruments_can_be_verified(inst_id):
    db = FakeDB(society_regime="UP_AOA_2010")
    assert iv.verify(5, 9, inst_id, "N", "https://x.in", "O", db=db) == "verified"


def test_society_without_a_regime_row_defaults_to_up_aoa_2010():
    db = FakeDB(society_regime=None)
    assert iv.regimes_for_society(5, db) == {"CENTRAL", "UP_AOA_2010"}
    with pytest.raises(ds.SigningRefused):
        iv.verify(5, 9, 3, "N", "https://x.in", "O", db=db)


def test_unknown_or_junk_instrument_is_refused():
    db = FakeDB()
    with pytest.raises(ds.SigningRefused, match="not found"):
        iv.verify(5, 9, 999, "N", "https://x.in", "O", db=db)
    with pytest.raises(ds.SigningRefused, match="Select"):
        iv.verify(5, 9, "abc", "N", "https://x.in", "O", db=db)


class _Rec:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        self.calls.append((sql, params))
        return []


def test_legal_check_is_scoped_to_the_society_regime(monkeypatch):
    r = _Rec()
    monkeypatch.setattr(ac, "db", r)
    res = ac.run("legal", 42)
    sql, params = r.calls[0]
    assert "society_legal_regime" in sql and "'CENTRAL'" in sql and params == (42,)
    assert res["status"] == "info" and sql.lstrip().upper().startswith("SELECT")


def test_instrument_card_offers_only_the_scoped_instruments(monkeypatch):
    import database.db_manager as dm
    r = _Rec()
    r.execute = lambda sql, params=None, **k: r.calls.append((sql, params)) or []
    r._execute = r.execute
    monkeypatch.setattr(dm, "db", r)
    auditor_page._instrument_verify_card(42)
    sql, params = r.calls[0]
    assert "society_legal_regime" in sql and params == (42,)


# ── 3. signed runs: coverage + all-or-nothing ─────────────────────────────────
def test_signed_run_covers_every_society_wide_check_on_the_page():
    page_keys = {c[0] for c in auditor_page.CHECKS}
    needs_input = {"cashbook", "receipt_chain_one", "resolution"}
    assert page_keys - needs_input - {"cashbook"} <= set(audit_runs.CHECKS)
    assert set(ac.SIMPLE_CHECKS) <= set(audit_runs.CHECKS)
    assert {"tieout", "cashbook", "resolution", "msme_creditors", "tds_completeness"} <= set(audit_runs.CHECKS)
    assert len(set(audit_runs.CHECKS)) == len(audit_runs.CHECKS)


def _stub_checks(monkeypatch, sign=None):
    monkeypatch.setattr(ac, "run", lambda key, sid, **k: {"status": "pass", "note": key, "total": 0, "columns": [], "rows": []})
    monkeypatch.setattr(signing_service, "sign", sign or (lambda *a, **k: {
        "signature": "sig", "key_version": 1, "key_id": "k1", "algorithm": "HMAC-SHA256"}))


def test_run_all_stores_every_check_in_one_transaction(monkeypatch):
    _stub_checks(monkeypatch)
    db = FakeDB()
    out = audit_runs.run_all(5, 9, db=db)
    assert db.conn_opened == 1
    assert len(out["results"]) == len(audit_runs.CHECKS)
    inserts = [p for s, p in db.txn_writes if "INSERT INTO audit_check_runs" in s]
    assert len(inserts) == len(audit_runs.CHECKS)
    assert {p[1] for p in inserts} == {out["batch_id"]}          # one batch id
    assert {p[3] for p in inserts} == {inserts[0][3]}            # one run time, the one inside every signature
    assert [p[2] for p in inserts] == list(audit_runs.CHECKS)


def test_a_signing_failure_stores_nothing(monkeypatch):
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 5:
            raise signing_service.SigningError("Society 5 has no active SIGNING_LEDGER key.")
        return {"signature": "s", "key_version": 1, "key_id": "k", "algorithm": "A"}
    _stub_checks(monkeypatch, sign=flaky)
    db = FakeDB()
    with pytest.raises(audit_runs.AuditRunRefused, match="Nothing was stored"):
        audit_runs.run_all(5, 9, db=db)
    assert db.conn_opened == 0 and db.txn_writes == []           # no partial batch in the append-only table


def test_insert_failure_aborts_the_single_transaction(monkeypatch):
    _stub_checks(monkeypatch)
    db = FakeDB()
    db.fail_on = "INSERT INTO audit_check_runs"
    with pytest.raises(RuntimeError):
        audit_runs.run_all(5, 9, db=db)
    assert db.conn_opened == 1                                   # the real _conn() rolls the whole batch back


def test_only_auditor_or_admin_can_run_all(monkeypatch):
    _stub_checks(monkeypatch)
    with pytest.raises(audit_runs.AuditRunRefused):
        audit_runs.run_all(5, 9, db=FakeDB(user_role="staff"))


# ── 4. tamper guards ──────────────────────────────────────────────────────────
def _trigger_table(name):
    m = re.search(r"CREATE TRIGGER\s+" + re.escape(name) + r"\b(.{0,200}?)\bON\s+(\w+)", SCHEMA, re.S)
    return m.group(2) if m else None


def test_every_checked_tamper_guard_exists_in_the_schema_on_the_named_table():
    for table, trigger, _ in ac.TAMPER_GUARDS:
        assert _trigger_table(trigger) == table, f"{trigger} is not created ON {table} in estatehub.sql"


def test_stored_audit_results_are_guarded_against_update_delete_and_truncate():
    guards = {(t, g) for t, g, _ in ac.TAMPER_GUARDS}
    assert ("audit_check_runs", "trg_audit_check_runs_append_only") in guards
    assert ("audit_check_runs", "trg_audit_check_runs_no_truncate") in guards
    m = re.search(r"CREATE TRIGGER trg_audit_check_runs_no_truncate\s+BEFORE TRUNCATE ON audit_check_runs\s+"
                  r"FOR EACH STATEMENT EXECUTE FUNCTION trg_no_truncate\(\)", SCHEMA)
    assert m, "audit_check_runs has no TRUNCATE guard"
    assert SCHEMA.index("FUNCTION trg_no_truncate()") < m.start()      # the function is defined before it is used


def test_missing_audit_results_guard_is_reported(monkeypatch):
    r = _Rec()
    present = [{"tgname": t, "table_name": tbl, "tgenabled": "O"} for tbl, t, _ in ac.TAMPER_GUARDS
               if t != "trg_audit_check_runs_no_truncate"]
    r.execute = lambda sql, params=None, **k: present
    monkeypatch.setattr(ac, "db", r)
    res = ac.run("tamper_guards", 1)
    assert res["status"] == "finding"
    assert [row for row in res["rows"] if row[1] == "trg_audit_check_runs_no_truncate"][0][3] == "MISSING"


# ── 5. TDS total ──────────────────────────────────────────────────────────────
def _tds_rows(n, total):
    return [{"id": i, "expense_date": "2026-05-01", "vendor": "V", "amount": 1000, "tds_section": "194C",
             "tds_deducted": 0, "total_rows": total} for i in range(n)]


def test_tds_total_is_the_true_count_not_the_rows_listed(monkeypatch):
    r = _Rec()
    r.execute = lambda sql, params=None, **k: r.calls.append((sql, params)) or _tds_rows(3, 120)
    monkeypatch.setattr(ac, "db", r)
    res = ac.run("tds_completeness", 1)
    assert res["status"] == "finding" and len(res["rows"]) == 3 and res["total"] == 120
    assert "120 confirmed" in res["note"] and "latest 3 are listed" in res["note"]
    assert "total_rows" not in res["columns"]
    sql, params = r.calls[0]
    assert "COUNT(*) OVER ()" in sql and "LIMIT 50" not in sql and params == (1, ac.MAX_ROWS)


def test_tds_truncation_is_visible_on_the_page(monkeypatch):
    r = _Rec()
    r.execute = lambda sql, params=None, **k: _tds_rows(3, 120)
    monkeypatch.setattr(ac, "db", r)
    html = str(auditor_page.render_result(ac.run("tds_completeness", 1)))
    assert "Showing 3 of 120 rows." in html


def test_tds_without_window_count_falls_back_to_rows_and_empty_is_pass(monkeypatch):
    r = _Rec()
    r.execute = lambda sql, params=None, **k: [{k: v for k, v in row.items() if k != "total_rows"} for row in _tds_rows(2, 2)]
    monkeypatch.setattr(ac, "db", r)
    res = ac.run("tds_completeness", 1)
    assert res["total"] == 2 and "latest" not in res["note"]
    r.execute = lambda sql, params=None, **k: []
    res = ac.run("tds_completeness", 1)
    assert res["status"] == "pass" and res["total"] == 0
