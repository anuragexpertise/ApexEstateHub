"""Historical Upload (Historical Upload.md): template round-trip, date rule, staging,
Annex C history controls, step validator, and SQL schema static checks.

Hermetic: no live database. The service is driven through a FakeDB that pattern-matches the
queries history_import_service issues; evidence filing is stubbed at pi.file_pair.
"""
import io
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from app.services import bf_controls as bc
from app.services import history_import_service as hist
from app.services import onboarding_service as ob
from app.services.xlsx_templates import (
    HISTORY_TEMPLATE_VERSION,
    build_history_statement_template,
)

ROOT = Path(__file__).resolve().parent.parent

ACCOUNTS = [
    {"id": 1311, "name": "SBI", "drcr_account": "Dr", "tab_name": "SBI", "is_active": True},
    {"id": 1330, "name": "Cash-in-hand", "drcr_account": "Dr", "tab_name": "CiH", "is_active": True},
    {"id": 4101, "name": "Maintenance Income", "drcr_account": "Cr", "tab_name": "Inc", "is_active": True},
    {"id": 5201, "name": "Repairs Expense", "drcr_account": "Dr", "tab_name": "Exp", "is_active": True},
]
BY_ID = {a["id"]: a for a in ACCOUNTS}


def _workbook(rows=(), closing=10500, opening=10000, version=HISTORY_TEMPLATE_VERSION, cash_rows=()):
    data = build_history_statement_template(
        ACCOUNTS, bank_acc_id=1311, period_from="2025-10-01", period_to="2025-10-31",
        opening_balance=opening, closing_balance=closing, cash_acc_id=1330,
        cash_opening_balance=500, cash_closing_balance=650)
    wb = load_workbook(io.BytesIO(data))
    if version != HISTORY_TEMPLATE_VERSION:
        for row in wb["Header"].iter_rows(min_row=2):
            if row[0].value == "template_version":
                row[1].value = version
    ws = wb["Transactions"]
    for r in rows:
        ws.append(list(r))
    cws = wb["Cash"]
    for r in cash_rows:
        cws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


GOOD_ROWS = [
    ["2025-10-05", "Maintenance collected", None, 2000, "UTR1", 12000, 4101, "receipt", "apartment", "A-1"],
    ["2025-10-06", "Plumber payment", 1500, None, "CHQ9", 10500, 5201, "expense", "vendor", "FixCo"],
]


# ── Template + parser ─────────────────────────────────────────────────────────────

def test_template_round_trip_and_sample_skipped():
    parsed = hist.parse_history_workbook(_workbook(GOOD_ROWS), BY_ID)
    assert parsed["errors"] == []
    assert len(parsed["bank_rows"]) == 2          # the SAMPLE row is not staged
    assert parsed["bank_rows"][0]["entry_type"] == "receipt"
    assert parsed["bank_rows"][0]["entity_ref"] == "A-1"
    assert parsed["header"]["bank_acc_id"] == 1311
    assert parsed["header"]["period_to"] == date(2025, 10, 31)


def test_parse_rejects_both_sides_and_bad_counter():
    bad = [["2025-10-05", "Both sides", 100, 100, None, None, 4101, "journal", "other", None],
           ["2025-10-06", "Unknown account", None, 50, None, None, 9999, "journal", "other", None]]
    parsed = hist.parse_history_workbook(_workbook(bad, closing=10050), BY_ID)
    joined = " ".join(parsed["errors"])
    assert "exactly one of debit / credit" in joined
    assert "not an account of this society" in joined


def test_parse_rejects_receipt_on_debit_side_and_version():
    bad = [["2025-10-06", "Wrong side", 1500, None, None, 8500, 4101, "receipt", "other", None]]
    parsed = hist.parse_history_workbook(_workbook(bad, closing=8500, version="99"), BY_ID)
    joined = " ".join(parsed["errors"])
    assert "template_version must be" in joined
    assert "must be a credit" in joined


def test_parse_rejects_continuity_and_balance_mismatch():
    rows = [["2025-10-05", "In", None, 2000, "U1", 99999, 4101, "journal", "other", None]]
    parsed = hist.parse_history_workbook(_workbook(rows, closing=50000), BY_ID)
    joined = " ".join(parsed["errors"])
    assert "does not follow from the previous row" in joined
    assert "header closing balance is 50000" in joined


def test_error_report_bytes():
    data = hist.error_report_bytes(["e1", "e2"])
    wb = load_workbook(io.BytesIO(data))
    ws = wb["Errors"]
    assert ws.cell(row=2, column=1).value == "e1"


# ── Date rule + pure controls ─────────────────────────────────────────────────────

def test_date_rule_three_branches():
    calc = date(2025, 10, 1)
    assert hist.date_rule(calc, date(2025, 10, 1))["required"] is False
    gap = hist.date_rule(calc, None, date(2026, 3, 31))
    assert gap["required"] is True and gap["period_to_excl"] == date(2026, 3, 31)
    moved = hist.date_rule(date(2026, 1, 1), date(2025, 10, 1))
    assert moved["move_calc_start"] is True


def test_line_hash_stable_and_sensitive():
    h1 = hist.line_hash(1, 1311, date(2025, 10, 5), Decimal(2000), "UTR1", "Maintenance")
    h2 = hist.line_hash(1, 1311, date(2025, 10, 5), Decimal(2000), "utr1", "  Maintenance ")
    h3 = hist.line_hash(1, 1311, date(2025, 10, 5), Decimal(2001), "UTR1", "Maintenance")
    assert h1 == h2 and h1 != h3 and len(h1) == 64


def test_history_coverage_and_tie_out_pure():
    batches = [{"bank_acc_id": 1311, "period_from": date(2025, 10, 1), "period_to": date(2025, 10, 31)},
               {"bank_acc_id": 1311, "period_from": date(2025, 11, 1), "period_to": date(2025, 11, 30)}]
    cov = bc.history_coverage(batches, [1311], date(2025, 10, 1), date(2025, 12, 1))
    assert cov["ok"] and cov["gaps"] == []
    cov2 = bc.history_coverage(batches, [1311, 1330], date(2025, 10, 1), date(2025, 12, 15))
    assert not cov2["ok"] and len(cov2["gaps"]) == 2
    ok, _computed, diff = bc.account_tie_out(
        Decimal(1000), [{"credit": Decimal(250), "debit": None}], Decimal(1250))
    assert ok and diff == 0
    ok2, _, diff2 = bc.account_tie_out(
        Decimal(1000), [{"credit": Decimal(250), "debit": None}], Decimal(1200))
    assert not ok2 and diff2 == 50


def test_history_controls_gate_verdicts():
    off = bc.history_controls(required=False, coverage=None, tie_outs=[], unreviewed_count=0)
    assert all(c["passed"] for c in off.values())
    on = bc.history_controls(
        required=True,
        coverage={"ok": False, "gaps": ["Account 1311: hole"]},
        tie_outs=[{"acc_id": 1311, "difference": Decimal(5)}],
        unreviewed_count=3)
    assert not on["history_coverage"]["passed"]
    assert not on["history_tie_out"]["passed"]
    assert not on["history_reviewed"]["passed"]
    assert all(c["blocking"] for c in on.values())


# ── Staging through a FakeDB ──────────────────────────────────────────────────────

class FakeDB:
    """Pattern-matches the queries history_import_service issues; records writes."""

    def __init__(self, *, existing_hashes=(), batches=(), lines=()):
        self.writes = []
        self.existing_hashes = list(existing_hashes)
        self.batches = list(batches)
        self.lines = list(lines)

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        s = " ".join(str(sql).split())
        if s.startswith(("INSERT INTO onboarding_history_batches", "INSERT INTO bank_statement_lines",
                         "UPDATE onboarding_history_batches", "UPDATE onboarding_declarations",
                         "INSERT INTO audit_events", "UPDATE bank_statement_lines")):
            self.writes.append((s, params))
            return {"id": 9000 + len(self.writes)}
        if "FROM users" in s:
            return {"x": 1}
        if "FROM accounts WHERE society_id" in s and "tab_name" in s and "ANY" in s:
            return [a for a in ACCOUNTS if a["id"] in (1311, 1330)]
        if "FROM accounts WHERE society_id" in s:
            return list(ACCOUNTS)
        if "FROM accounts WHERE id=" in s:
            acc_id = params[0]
            return next(({"id": a["id"], "is_active": True} for a in ACCOUNTS if a["id"] == acc_id), None)
        if "calc_start_date FROM societies" in s:
            return {"calc_start_date": date(2025, 10, 1)}
        if "primary_bank_account_id AS pid" in s:
            return {"pid": 1311}
        if "FROM apartments" in s:
            return {"id": 501} if params[1] == "A-1" else None
        if "FROM vendors" in s:
            return {"id": 601} if params[1] == "FixCo" else None
        if "l.line_hash FROM bank_statement_lines" in s:
            return [{"line_hash": h} for h in self.existing_hashes]
        if "FROM onboarding_history_batches" in s:
            return list(self.batches)
        if "FROM bank_statement_lines l" in s:
            if fetch_one:
                return next((r for r in self.lines if r["id"] == params[0]), None)
            return list(self.lines)
        return [] if fetch_all else None


def _patched(monkeypatch, fake: FakeDB):
    draft = {"accounts": {"calc_start": "2025-10-01"},
             "brought_forward": {"fy": 2025, "as_on_date": "2025-10-01", "rows": [], "receivables": []}}
    monkeypatch.setattr(hist, "db", fake)
    monkeypatch.setattr(ob, "annexes_sealed", lambda sid: False)
    monkeypatch.setattr(ob, "load_draft", lambda sid: draft)
    monkeypatch.setattr(ob, "declaration", lambda sid: {"draft": draft})
    monkeypatch.setattr(ob, "_audit", lambda *a, **k: None)
    monkeypatch.setattr(hist.pi, "file_pair", lambda *a, **k: {"id": 77, "xlsx_sha256": "x" * 64})
    return fake


def test_stage_upload_happy_path(monkeypatch):
    fake = _patched(monkeypatch, FakeDB())
    msg = hist.stage_upload(1, 9, "Historical Statement.xlsx", _workbook(GOOD_ROWS),
                            "statement.pdf", b"%PDF-fake", control_date=date(2025, 11, 1))
    assert "staged" in msg
    batch_inserts = [w for w in fake.writes if w[0].startswith("INSERT INTO onboarding_history_batches")]
    line_inserts = [w for w in fake.writes if w[0].startswith("INSERT INTO bank_statement_lines")]
    assert len(batch_inserts) == 1 and len(line_inserts) == 2
    statuses = [w[1][10] for w in line_inserts]      # review_status param position
    assert statuses == ["assigned", "assigned"]
    entity_ids = [w[1][14] for w in line_inserts]    # entity_id resolved from flat/vendor refs
    assert entity_ids == [501, 601]
    assert any(w[0].startswith("UPDATE onboarding_declarations") for w in fake.writes)  # control date persisted


def test_stage_upload_rejects_duplicate_hash(monkeypatch):
    rows = GOOD_ROWS
    h = hist.line_hash(1, 1311, date(2025, 10, 5), Decimal(2000), "UTR1", "Maintenance collected")
    fake = _patched(monkeypatch, FakeDB(existing_hashes=[h]))
    with pytest.raises(ob.OnboardingError, match="already staged"):
        hist.stage_upload(1, 9, "Historical Statement.xlsx", _workbook(rows),
                          "statement.pdf", b"%PDF-fake", control_date=date(2025, 11, 1))
    assert not [w for w in fake.writes if "INSERT INTO bank_statement_lines" in w[0]]


def test_stage_upload_rejects_unresolvable_flat(monkeypatch):
    _patched(monkeypatch, FakeDB())
    rows = [["2025-10-05", "Maintenance collected", None, 2000, "UTR1", 12000, 4101, "receipt", "apartment", "Z-9"]]
    with pytest.raises(ob.OnboardingError, match="flat 'Z-9'"):
        hist.stage_upload(1, 9, "Historical Statement.xlsx", _workbook(rows, closing=12000),
                          "statement.pdf", b"%PDF-fake", control_date=date(2025, 11, 1))


def test_review_lines_assign_accept_reject(monkeypatch):
    fake = _patched(monkeypatch, FakeDB())
    fake.lines = [{"id": 5, "counter_acc_id": None, "review_status": "pending", "posted_journal_id": None}]
    # list_lines join query returns our canned rows through the FakeDB pattern above.
    done = hist.review_lines(1, 9, [{"id": 5, "action": "assign", "counter_acc_id": 5201}])
    assert done == 1
    assert any("review_status='assigned'" in w[0] for w in fake.writes)


# ── Annex C gate + step validator ─────────────────────────────────────────────────

def _annex_setup(monkeypatch, fake):
    accs = [
        {"id": 1311, "name": "SBI", "tab_name": "SBI", "drcr_account": "Dr"},
        {"id": 4103, "name": "Corpus", "tab_name": "CorpusFund", "drcr_account": "Cr"},
    ]
    monkeypatch.setattr(ob, "_rows", lambda sql, params=None: accs)
    monkeypatch.setattr(ob, "_row", lambda sql, params=None: {"calc_start_date": date(2025, 10, 1)})
    monkeypatch.setattr(hist, "db", fake)
    monkeypatch.setattr(hist.pi, "file_pair", lambda *a, **k: {"id": 77})
    return accs


def _decl_with_history(control="2026-03-31"):
    rows = [{"acc_id": 1311, "bf_amount": "1000"}, {"acc_id": 4103, "bf_amount": "1000"}]
    return {"bf": {"fy": 2025, "rows": rows}, "annex_c_inputs": {},
            "draft": {"brought_forward": {"fy": 2025, "as_on_date": "2025-10-01",
                                          "history_to_date": control, "rows": rows, "receivables": []}}}


def test_annex_c_blocks_when_gap_uncovered(monkeypatch):
    _annex_setup(monkeypatch, FakeDB())
    content, ctl = ob._annex_c(1, _decl_with_history())
    assert content["history"]["required"] is True
    assert content["history"]["control_date"] == "2026-03-31"
    assert ctl["history_coverage"]["passed"] is False and ctl["history_coverage"]["blocking"] is True


def test_annex_c_no_gap_passes_through(monkeypatch):
    _annex_setup(monkeypatch, FakeDB())
    d = _decl_with_history()
    d["draft"]["brought_forward"].pop("history_to_date")
    _content, ctl = ob._annex_c(1, d)
    assert ctl["history_coverage"]["passed"] is True
    assert ctl["history_tie_out"]["passed"] is True


def test_validate_step_date_rule(monkeypatch):
    monkeypatch.setattr(ob, "_row", lambda sql, params=None: {"calc_start_date": date(2025, 10, 1)})

    def errors(**over):
        step = {"fy": 2025, "as_on_date": "2025-04-01", "history_to_date": "2026-03-31",
                "confirm_move_calc_start": False, "rows": [], "receivables": []}
        step.update(over)
        return ob.validate_step("brought_forward", {"brought_forward": step}, 1)

    assert any("before the calculation start" in e for e in errors())
    assert not any("before the calculation start" in e for e in errors(confirm_move_calc_start=True))
    assert any("control date must be after" in e for e in errors(history_to_date="2025-09-30"))
    assert any("must be as at the calculation start" in e
               for e in errors(as_on_date="2025-04-01", confirm_move_calc_start=True))


# ── SQL schema static checks ──────────────────────────────────────────────────────

def test_sql_schema_and_migration_carry_history_feature():
    estate = (ROOT / "database/estatehub.sql").read_text()
    alter = (ROOT / "database/alter_003_history_import.sql").read_text()
    for text in (estate, alter):
        assert "CREATE TABLE onboarding_history_batches" in text or "CREATE TABLE IF NOT EXISTS onboarding_history_batches" in text
        assert "fn_post_historical_journals" in text
        assert "fn_history_gap_clear" in text
        assert "fn_history_tie_out" in text
    # Activation wiring (estatehub.sql is the install source of truth).
    fn = estate[estate.index("CREATE OR REPLACE FUNCTION fn_activate_society("):]
    fn = fn[:fn.index("\n$$;\n")]
    assert "fn_history_gap_clear(p_society_id, v_calc_start, v_control_date)" in fn
    assert "fn_post_historical_journals(p_society_id, p_actor_id)" in fn
    assert "Seeded at activation from historical import" in fn
    assert estate.count("CREATE TABLE bank_statement_lines") == 1
    assert estate.count("$$") % 2 == 0  # balanced dollar-quoted bodies


# ── Gate consistency and panel summary ────────────────────────────────────────────

def test_gate_no_longer_exempts_auto_matched_without_counter():
    """An auto_matched line with no counter account used to pass fn_history_gap_clear but make
    fn_post_historical_journals raise at activation. Every copy of the gate must now require a counter."""
    for rel in ("database/estatehub.sql", "database/alter_003_history_import.sql",
                "alter_upsert_current_schema.sql"):
        text = (ROOT / rel).read_text()
        assert "<> 'auto_matched'" not in text, rel
        assert "l.counter_acc_id IS NULL AND l.review_status <> 'rejected'" in text, rel


def test_unreviewed_counts_auto_matched_without_counter(monkeypatch):
    lines = [
        {"id": 1, "bank_acc_id": 1311, "batch_status": "staged", "review_status": "auto_matched",
         "counter_acc_id": None, "credit": Decimal(100), "debit": None},
    ]
    batches = [{"id": 1, "batch_id": "b1", "bank_acc_id": 1311, "source": "bank",
                "period_from": date(2025, 10, 1), "period_to": date(2025, 10, 31),
                "opening_balance": Decimal(0), "closing_balance": Decimal(100), "status": "staged"}]
    _annex_setup(monkeypatch, FakeDB(batches=batches, lines=lines))
    ctl = hist.controls_for(1, date(2025, 10, 1), date(2025, 11, 1), [])
    assert ctl["history_reviewed"]["passed"] is False


def test_panel_summary_coverage_and_tie_out(monkeypatch):
    lines = [
        {"id": 1, "bank_acc_id": 1311, "batch_status": "staged", "review_status": "assigned",
         "counter_acc_id": 4101, "credit": Decimal(2000), "debit": None},
        {"id": 2, "bank_acc_id": 1311, "batch_status": "staged", "review_status": "assigned",
         "counter_acc_id": 5201, "credit": None, "debit": Decimal(1500)},
    ]
    batches = [{"id": 1, "batch_id": "b1", "bank_acc_id": 1311, "source": "bank",
                "period_from": date(2025, 10, 1), "period_to": date(2025, 10, 31),
                "opening_balance": Decimal(10000), "closing_balance": Decimal(10500), "status": "staged"}]
    _annex_setup(monkeypatch, FakeDB(batches=batches, lines=lines))
    bf = [{"acc_id": 1311, "bf_amount": "10000", "side": "Dr"}]
    s = hist.panel_summary(1, date(2025, 10, 1), date(2025, 11, 1), bf)
    acc = next(a for a in s["accounts"] if a["acc_id"] == 1311)
    assert acc["coverage_pct"] == 100
    assert acc["opening"] == Decimal(10000) and acc["movements"] == Decimal(500)
    assert acc["closing"] == Decimal(10500) and acc["difference"] == 0
    assert s["unreviewed"] == 0 and s["ok"] is True


def test_panel_summary_partial_coverage_and_none_without_gap(monkeypatch):
    batches = [{"id": 1, "batch_id": "b1", "bank_acc_id": 1311, "source": "bank",
                "period_from": date(2025, 10, 1), "period_to": date(2025, 10, 15),
                "opening_balance": Decimal(0), "closing_balance": Decimal(0), "status": "staged"}]
    _annex_setup(monkeypatch, FakeDB(batches=batches))
    s = hist.panel_summary(1, date(2025, 10, 1), date(2025, 11, 1), [])
    acc = next(a for a in s["accounts"] if a["acc_id"] == 1311)
    assert 0 < acc["coverage_pct"] < 100 and s["ok"] is False and s["gaps"]
    assert hist.panel_summary(1, date(2025, 10, 1), date(2025, 10, 1), []) is None
