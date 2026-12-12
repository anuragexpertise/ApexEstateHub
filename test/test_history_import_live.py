"""Historical Upload (Historical Upload.md) proved against a REAL Postgres: stage -> review -> seal ->
sign -> activate, plus the negative cases the hermetic suite cannot prove (SQL rollback, double activation,
cross-society access, concurrent review).

Scenario: the society's calculation start is 1 Apr 2025 and its Brought Forward control date is 1 Apr 2026,
so one full financial year of SBI bank statement history must be staged, reviewed and tied out before the
annexes can be sealed. Opening balances are as at calc_start; activation posts the history as balanced
journals, seeds the FY 2026 opening from the closing, and asserts the ledger bank balance at the control
date equals the signed statement closing.

    ESTATEHUB_LIVE_TESTS=1 PGHOST=localhost PGDATABASE=... PGUSER=... PGPASSWORD=... PGSSLMODE=disable \
        SECRET_VAULT_KEY=... pytest test/test_history_import_live.py

The tests leave their societies behind (ledger and audit tables are append-only): use a throwaway database.
"""
import base64
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from openpyxl import load_workbook

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

pytestmark = [pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON), pytest.mark.postgres_integration]

PDF = b"%PDF-1.4\n% signed minutes of the general body meeting\n"
STATEMENT_PDF = b"%PDF-1.4\n% signed bank statement 2025-26\n"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")  # 1x1 signature image
MASTER_ID = 1

CALC_START = date(2025, 4, 1)
CONTROL = date(2026, 4, 1)
FY0 = 2025
OPENING_SBI = Decimal("100000.00")

# (txn_date, description, debit, credit, reference, counter tab_name)
HISTORY = [
    ("2025-04-10", "Maintenance collected", None, "5000.00", "UTR-A1", "IncOther"),
    ("2025-09-15", "Plumber payment", "1200.00", None, "CHQ-0091", "RM"),
    ("2026-01-20", "Society maintenance charge", None, "3000.00", "UTR-B7", "SocM"),
    ("2026-03-31", "Electricity bill", "800.00", None, "CHQ-0107", "Elec"),
]
CLOSING_SBI = Decimal("106000.00")  # 100000 + 5000 - 1200 + 3000 - 800


@pytest.fixture(scope="module")
def env():
    os.environ["OPERATOR_LEGAL_NAME"] = "EstateHub LLP"
    os.environ["OPERATOR_ADDRESS"] = "Agra, UP, India"
    from database.db_manager import db
    from app.services import document_signing as ds
    from app.services import history_import_service as hist
    from app.services import onboarding_service as ob
    from app.services import society_service as ss
    p = patch.object(ds, "_confirm_password", lambda user_id, password: None)
    p.start()
    yield {"db": db, "ds": ds, "hist": hist, "ob": ob, "ss": ss}
    p.stop()


def _new_society(env, tag):
    from database.seed import seed_accounts
    db, ss = env["db"], env["ss"]
    uniq = f"{tag}{os.getpid()}"
    sid = ss.create_society_checked({
        "name": f"HistLive {uniq}", "address": "Gomti Nagar, Lucknow", "pan": "ABCDE1234F",
        "reg_num": f"REG/{uniq}", "reg_cert_hash": "a" * 64, "reg_cert_file": "cert.pdf", "state": "UP",
        "constitution": "AOA", "plan": "Free", "validity": str(date.today() + timedelta(days=365)),
        "admin_email": f"adm{uniq}@histlive.example", "admin_password": "Admin@12345", "created_by": MASTER_ID})
    admin = db._execute("SELECT id FROM users WHERE society_id=%s AND role='admin'", (sid,), fetch_one=True)["id"]
    with db._conn() as conn:
        seed_accounts(conn.cursor(), conn, sid, commit=False)
    acc = {r["tab_name"]: r["id"] for r in db._execute(
        "SELECT id, tab_name FROM accounts WHERE society_id=%s", (sid,), fetch_all=True)}
    return {"sid": sid, "admin": admin, "acc": acc, "uniq": uniq}


def _seat_committee(env, w):
    ob = env["ob"]
    for office, flat in (("president", "A-101"), ("secretary", "A-102"), ("treasurer", "A-103")):
        ob.seat_founding_officer(w["admin"], w["sid"], office, flat, f"{office.title()} Person",
                                 f"{office}{w['uniq']}@histlive.example", "9876543210", "Temp@12345",
                                 f"GBM 1-Apr-2025 Res {flat}", "minutes.pdf", PDF, "signature.png", PNG, 1200)


def _write_draft(env, w, control=CONTROL):
    """Setup draft with opening balances AS AT calc_start (SBI 100000 = sinking 40000 + capital 60000)."""
    db, ob = env["db"], env["ob"]
    from app.services.signing_service import ensure_society_keys
    ensure_society_keys(w["sid"], w["admin"])
    acc = w["acc"]
    bf = [{"acc_id": acc["SBI"], "bf_amount": str(OPENING_SBI), "remarks": "bank"},
          {"acc_id": acc["SinkFund"], "bf_amount": "40000.00", "remarks": "sinking"},
          {"acc_id": acc["CapAc"], "bf_amount": "60000.00", "remarks": "capital"}]
    res = db._execute(
        "SELECT fn_complete_society_setup(%s,'x',NULL,'Gomti Nagar',NULL,NULL,NULL,NULL,NULL,%s,'Sec','9','s@x.com',NULL,"
        "'[]'::jsonb,NULL,NULL,0,0,'per_sqft',10,0,0,0,0,0,%s,%s::jsonb,%s, p_state := 'UP', p_draft := TRUE) AS r",
        (w["sid"], CALC_START, FY0, json.dumps(bf), w["admin"]), fetch_one=True)["r"]
    assert res == "OK"
    db._execute("UPDATE societies SET calc_start_date=%s, primary_bank_account_id=%s WHERE id=%s",
                (CALC_START, acc["SBI"], w["sid"]))
    draft = {"brought_forward": {"fy": FY0, "as_on_date": CALC_START.isoformat(), "rows": bf, "receivables": []}}
    if control is not None:
        draft["brought_forward"]["history_to_date"] = control.isoformat()
    db._execute(
        "INSERT INTO onboarding_declarations (society_id, declaration_json, status, submitted_at) "
        "VALUES (%s,%s::jsonb,'submitted',NOW()) ON CONFLICT (society_id) DO UPDATE SET "
        "declaration_json=EXCLUDED.declaration_json",
        (w["sid"], json.dumps({"bf": {"fy": FY0, "rows": bf}, "draft": draft})))
    assert ob.state_of(w["sid"]) == "setup draft"


def _history_workbook(env, w, *, closing=CLOSING_SBI, rows=HISTORY, counters=True):
    from app.services.xlsx_templates import build_history_statement_template
    db = env["db"]
    accounts = db._execute("SELECT id, name, drcr_account, tab_name, is_active FROM accounts WHERE society_id=%s",
                           (w["sid"],), fetch_all=True)
    data = build_history_statement_template(
        accounts, bank_acc_id=w["acc"]["SBI"], period_from=CALC_START.isoformat(),
        period_to=(CONTROL - timedelta(days=1)).isoformat(), opening_balance=float(OPENING_SBI),
        closing_balance=float(closing))
    wb = load_workbook(io.BytesIO(data))
    ws = wb["Transactions"]
    running = OPENING_SBI
    for d, desc, debit, credit, ref, tab in rows:
        running += Decimal(credit or 0) - Decimal(debit or 0)
        ws.append([d, desc, float(debit) if debit else None, float(credit) if credit else None, ref,
                   float(running), w["acc"][tab] if counters else None, "journal", None, None])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _stage(env, w, **kw):
    return env["hist"].stage_upload(w["sid"], w["admin"], "Historical Statement.xlsx",
                                    _history_workbook(env, w, **kw), "statement.pdf", STATEMENT_PDF,
                                    control_date=CONTROL)


def _prepare_sealing(env, w):
    """Everything sealing needs except the history itself."""
    db, ob = env["db"], env["ob"]
    ob.set_grievance_officer(w["sid"], "G. Officer", "grievance@example.com", None, actor_id=w["admin"])
    db._execute("INSERT INTO onboarding_evidence (society_id, purpose, filename, stored_name, sha256, size_bytes, uploaded_by) "
                "VALUES (%s,'registration_certificate','reg.pdf','x.pdf',%s,10,%s)", (w["sid"], "e" * 64, w["admin"]))
    ob.confirm_operator(w["sid"], w["admin"], "EstateHub LLP", "Agra, UP, India")
    db._execute("UPDATE legal_instrument_catalog SET verification='verified', source_url=COALESCE(source_url,'https://example.org/test'), "
                "notification_no=COALESCE(notification_no,'TEST'), last_verified_on=CURRENT_DATE, verified_by=%s, verifier_role='master', "
                "opinion_ref='test-fixture' WHERE verification IS DISTINCT FROM 'verified'", (w["admin"],))


def _review_all(env, w):
    """Every staged line already carries its counter from the workbook, so accept them explicitly."""
    hist = env["hist"]
    updates = [{"id": r["id"], "action": "accept", "counter_acc_id": r["counter_acc_id"]}
               for r in hist.list_lines(w["sid"]) if r["batch_status"] in ("staged", "reviewed")
               and r["review_status"] != "rejected"]
    return hist.review_lines(w["sid"], w["admin"], updates)


def _sign_and_activate(env, w):
    ds, db, ob = env["ds"], env["db"], env["ob"]
    from app.dash_apps.callbacks.drilldown_callbacks import _get_or_create_agreement
    ag = _get_or_create_agreement(db, w["sid"])["id"]
    off = ob.seated_officers(w["sid"])
    for o in ("president", "secretary", "treasurer"):
        ds.sign("agreement", ag, off[o]["user_id"], "pw")
    return ds.sign("agreement", ag, MASTER_ID, "pw")


def _count(db, sql, args):
    return db._execute(sql, args, fetch_one=True)["n"]


def _journal_lines(db, sid):
    return db._execute("SELECT * FROM transactions WHERE society_id=%s AND source_table='bank_statement_lines'",
                       (sid,), fetch_all=True)


# ── One society taken end to end ──────────────────────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def happy(env):
    w = _new_society(env, "happy")
    _seat_committee(env, w)
    _write_draft(env, w)
    _prepare_sealing(env, w)
    return w


def test_01_gap_blocks_sealing_until_history_is_staged(env, happy):
    ob, db, w = env["ob"], env["db"], happy
    ob.build_annexes(w["sid"], w["admin"])
    c = db._execute("SELECT blocking, controls_json FROM onboarding_annexes WHERE society_id=%s AND annex_code='C'",
                    (w["sid"],), fetch_one=True)
    assert c["blocking"]
    assert not c["controls_json"]["history_coverage"]["passed"]
    with pytest.raises(ob.OnboardingError, match="Fix the failing controls"):
        ob.seal_annexes(w["sid"], w["admin"])


def test_02_staging_a_workbook_that_does_not_tie_out_is_refused(env, happy):
    with pytest.raises(env["ob"].OnboardingError, match="closing balance"):
        _stage(env, happy, closing=Decimal("999999.00"))
    assert _count(env["db"], "SELECT COUNT(*) AS n FROM bank_statement_lines WHERE society_id=%s AND onboarding_history",
                  (happy["sid"],)) == 0


def test_03_stage_the_statement(env, happy):
    db, w = env["db"], happy
    msg = _stage(env, w)
    assert "staged" in msg
    lines = env["hist"].list_lines(w["sid"])
    assert len(lines) == len(HISTORY) and all(r["posted_journal_id"] is None for r in lines)
    assert db._execute("SELECT status FROM onboarding_history_batches WHERE society_id=%s", (w["sid"],),
                       fetch_one=True)["status"] == "staged"
    # staging posts nothing: the ledger is still locked
    assert _count(db, "SELECT COUNT(*) AS n FROM transactions WHERE society_id=%s", (w["sid"],)) == 0


def test_04_panel_summary_shows_full_coverage_and_a_zero_difference(env, happy):
    hist, ob, w = env["hist"], env["ob"], happy
    rows = ob.load_draft(w["sid"])["brought_forward"]["rows"]
    s = hist.panel_summary(w["sid"], CALC_START, CONTROL, rows)
    acc = next(a for a in s["accounts"] if a["acc_id"] == w["acc"]["SBI"])
    assert acc["coverage_pct"] == 100 and acc["difference"] == 0
    assert acc["opening"] == OPENING_SBI and acc["closing"] == CLOSING_SBI


def test_05_assign_action_updates_the_counter_account(env, happy):
    """Regression: the assign branch used to pass four parameters to three placeholders."""
    hist, w = env["hist"], happy
    line = hist.list_lines(w["sid"])[0]
    assert hist.review_lines(w["sid"], w["admin"],
                             [{"id": line["id"], "action": "assign", "counter_acc_id": w["acc"]["Misc"]}]) == 1
    row = [r for r in hist.list_lines(w["sid"]) if r["id"] == line["id"]][0]
    assert row["counter_acc_id"] == w["acc"]["Misc"] and row["review_status"] == "assigned"
    hist.review_lines(w["sid"], w["admin"],
                      [{"id": line["id"], "action": "assign", "counter_acc_id": w["acc"]["IncOther"]}])


def test_06_reject_then_unreviewed_gate_counts_nothing_but_tie_out_breaks(env, happy):
    hist, ob, db, w = env["hist"], env["ob"], env["db"], happy
    line = hist.list_lines(w["sid"])[0]
    hist.review_lines(w["sid"], w["admin"], [{"id": line["id"], "action": "reject"}])
    ob.build_annexes(w["sid"], w["admin"])
    ctl = db._execute("SELECT controls_json FROM onboarding_annexes WHERE society_id=%s AND annex_code='C'",
                      (w["sid"],), fetch_one=True)["controls_json"]
    assert not ctl["history_tie_out"]["passed"]           # a rejected line drops out of the movement total
    hist.review_lines(w["sid"], w["admin"],
                      [{"id": line["id"], "action": "accept", "counter_acc_id": w["acc"]["IncOther"]}])


def test_07_reviewed_history_lets_the_annexes_seal(env, happy):
    ob, db, w = env["ob"], env["db"], happy
    assert _review_all(env, w) == len(HISTORY)
    ob.build_annexes(w["sid"], w["admin"])
    ctl = db._execute("SELECT blocking, controls_json FROM onboarding_annexes WHERE society_id=%s AND annex_code='C'",
                      (w["sid"],), fetch_one=True)
    assert all(ctl["controls_json"][k]["passed"] for k in ("history_coverage", "history_tie_out", "history_reviewed"))
    st = ob.seal_annexes(w["sid"], w["admin"])
    assert {k: v["status"] for k, v in st.items()} == {"A": "sealed", "B": "sealed", "C": "sealed", "D": "sealed", "E": "sealed"}
    sealed_c = db._execute("SELECT content FROM onboarding_annexes WHERE society_id=%s AND annex_code='C' AND status='sealed'",
                           (w["sid"],), fetch_one=True)["content"]
    assert sealed_c["history"]["required"] and sealed_c["history"]["control_date"] == CONTROL.isoformat()


def test_08_history_cannot_be_edited_after_sealing(env, happy):
    hist, ob, w = env["hist"], env["ob"], happy
    line = hist.list_lines(w["sid"])[0]
    with pytest.raises(ob.OnboardingError, match="sealed"):
        hist.review_lines(w["sid"], w["admin"], [{"id": line["id"], "action": "reject"}])
    with pytest.raises(ob.OnboardingError, match="sealed"):
        _stage(env, w)


def test_09_activation_rolls_back_completely_when_the_tie_out_breaks(env, happy):
    """Corrupt a batch closing after sealing: the SQL re-check must refuse and leave nothing behind."""
    db, ob, w = env["db"], env["ob"], happy
    db._execute("UPDATE onboarding_history_batches SET closing_balance=closing_balance+1 WHERE society_id=%s", (w["sid"],))
    st = _sign_and_activate(env, w)
    assert not st["sealed"] or not st["activation"]["ok"]
    assert "Historical import is incomplete" in json.dumps(st["activation"])
    assert ob.state_of(w["sid"]) == "setup draft"
    assert _count(db, "SELECT COUNT(*) AS n FROM transactions WHERE society_id=%s", (w["sid"],)) == 0
    assert _count(db, "SELECT COUNT(*) AS n FROM bank_statement_lines WHERE society_id=%s AND posted_journal_id IS NOT NULL",
                  (w["sid"],)) == 0
    assert _count(db, "SELECT COUNT(*) AS n FROM brought_forward WHERE society_id=%s", (w["sid"],)) == 0
    db._execute("UPDATE onboarding_history_batches SET closing_balance=closing_balance-1 WHERE society_id=%s", (w["sid"],))


def test_10_activation_posts_balanced_journals_and_seeds_the_next_year(env, happy):
    db, ob, ds, w = env["db"], env["ob"], env["ds"], happy
    res = ob.try_activate(w["sid"], MASTER_ID)
    assert res["ok"], res
    assert ob.state_of(w["sid"]) == "active"
    txns = _journal_lines(db, w["sid"])
    assert len(txns) == 2 * len(HISTORY)
    by_journal = {}
    for t in txns:
        by_journal.setdefault(t["journal_id"], []).append(t)
    assert len(by_journal) == len(HISTORY)
    for legs in by_journal.values():
        assert sorted(x["entry_side"] for x in legs) == ["Cr", "Dr"]
        assert legs[0]["amount"] == legs[1]["amount"]
    # every line is claimed exactly once and the batch is closed out
    assert _count(db, "SELECT COUNT(*) AS n FROM bank_statement_lines WHERE society_id=%s AND onboarding_history AND posted_journal_id IS NOT NULL",
                  (w["sid"],)) == len(HISTORY)
    assert db._execute("SELECT status FROM onboarding_history_batches WHERE society_id=%s", (w["sid"],),
                       fetch_one=True)["status"] == "posted"
    # SBI ledger balance at the control date = statement closing
    sbi = w["acc"]["SBI"]
    opening = db._execute("SELECT bf_amount FROM brought_forward WHERE society_id=%s AND financial_year=%s AND acc_id=%s",
                          (w["sid"], FY0, sbi), fetch_one=True)["bf_amount"]
    moved = sum((t["amount"] if t["entry_side"] == "Dr" else -t["amount"]) for t in txns if t["acc_id"] == sbi)
    assert opening + moved == CLOSING_SBI
    # next financial year opens with the closing
    bf = db._execute("SELECT drcr_bf, bf_amount FROM brought_forward WHERE society_id=%s AND financial_year=%s AND acc_id=%s",
                     (w["sid"], FY0 + 1, sbi), fetch_one=True)
    assert bf and bf["drcr_bf"] == "Dr" and bf["bf_amount"] == CLOSING_SBI
    # Income and expense accounts do NOT carry forward: their net result (5000 + 3000 - 1200 - 800 = 6000
    # surplus) closes into Accumulated Surplus, and the new year's opening position balances.
    rows = db._execute(
        "SELECT a.tab_name, bf.drcr_bf, bf.bf_amount FROM brought_forward bf "
        "JOIN accounts a ON a.id = bf.acc_id AND a.society_id = bf.society_id "
        "WHERE bf.society_id=%s AND bf.financial_year=%s", (w["sid"], FY0 + 1), fetch_all=True)
    tabs = {r["tab_name"]: r for r in rows}
    assert not {"IncOther", "SocM", "RM", "Elec"} & set(tabs), "nominal accounts were carried forward"
    assert tabs["ACS"]["drcr_bf"] == "Cr" and tabs["ACS"]["bf_amount"] == Decimal("6000.00")
    assert sum(r["bf_amount"] for r in rows if r["drcr_bf"] == "Dr") == sum(r["bf_amount"] for r in rows if r["drcr_bf"] == "Cr")
    assert db._execute("SELECT 1 AS x FROM audit_events WHERE society_id=%s AND action='SOCIETY_ACTIVATED' "
                       "AND (after_value->>'historical_journals')::int=%s", (w["sid"], len(HISTORY)), fetch_one=True)


def test_11_the_ledger_hash_chain_verifies_after_back_dated_posting(env, happy):
    db, w = env["db"], happy
    problems = db._execute("SELECT * FROM fn_verify_ledger_chain(%s)", (w["sid"],), fetch_all=True)
    assert problems == []
    seqs = [r["ledger_seq"] for r in db._execute(
        "SELECT ledger_seq FROM transactions WHERE society_id=%s ORDER BY ledger_seq", (w["sid"],), fetch_all=True)]
    assert seqs == sorted(seqs) and len(seqs) == len(set(seqs))


def test_12_activating_twice_does_not_double_post(env, happy):
    db, w = env["db"], happy
    before = _count(db, "SELECT COUNT(*) AS n FROM transactions WHERE society_id=%s", (w["sid"],))
    assert db._execute("SELECT fn_activate_society(%s,%s) AS r", (w["sid"], MASTER_ID), fetch_one=True)["r"] == "ALREADY_ACTIVE"
    assert _count(db, "SELECT COUNT(*) AS n FROM transactions WHERE society_id=%s", (w["sid"],)) == before


# ── Negative cases on separate societies ──────────────────────────────────────────────────────────────────────
def test_20_sql_refuses_activation_when_a_declared_gap_has_no_history(env):
    """Defence in depth: annexes forced to 'sealed' with a control date but no staged batches."""
    db, ob = env["db"], env["ob"]
    w = _new_society(env, "gap")
    _seat_committee(env, w)
    _write_draft(env, w)
    content = {"financial_year": FY0, "as_at_date": CALC_START.isoformat(), "arrears_by_flat": [],
               "opening_balances": [{"acc_id": w["acc"]["SBI"], "amount": "100000", "remarks": "b"},
                                    {"acc_id": w["acc"]["SinkFund"], "amount": "40000", "remarks": "s"},
                                    {"acc_id": w["acc"]["CapAc"], "amount": "60000", "remarks": "c"}],
               "history": {"required": True, "control_date": CONTROL.isoformat()}}
    for code in "ABDE":
        db._execute("INSERT INTO onboarding_annexes (society_id, annex_code, content, content_hash, status) VALUES (%s,%s,'{}',%s,'sealed')",
                    (w["sid"], code, code.lower()))
    db._execute("INSERT INTO onboarding_annexes (society_id, annex_code, content, content_hash, status) VALUES (%s,'C',%s::jsonb,'c','sealed')",
                (w["sid"], json.dumps(content)))
    ag = db._execute("INSERT INTO society_agreements (society_id, body_text) VALUES (%s,'t') RETURNING id", (w["sid"],), fetch_one=True)["id"]
    db._execute("INSERT INTO signed_records (society_id, subject_kind, subject_id, purpose, item_hash, signature, key_version, key_id, algorithm, signers) "
                "VALUES (%s,'agreement',%s,'SIGNING_AGREEMENT','h','s',1,'k','HMAC-SHA256','[]'::jsonb)", (w["sid"], ag))
    off = ob.seated_officers(w["sid"])
    for o in ("president", "secretary", "treasurer"):
        db._execute("INSERT INTO document_signatures (society_id, subject_kind, subject_id, user_id, office_code, item_hash) VALUES (%s,'agreement',%s,%s,%s,'h')",
                    (w["sid"], ag, off[o]["user_id"], o))
    db._execute("INSERT INTO document_signatures (society_id, subject_kind, subject_id, user_id, office_code, item_hash) VALUES (%s,'agreement',%s,%s,'platform','h')",
                (w["sid"], ag, MASTER_ID))
    res = ob.try_activate(w["sid"], MASTER_ID)
    assert not res["ok"] and "Historical import is incomplete" in res["error"]
    assert ob.state_of(w["sid"]) == "setup draft"
    assert _count(db, "SELECT COUNT(*) AS n FROM transactions WHERE society_id=%s", (w["sid"],)) == 0


def test_21_another_societys_admin_cannot_touch_these_lines_or_accounts(env, happy):
    hist, ob = env["hist"], env["ob"]
    other = _new_society(env, "other")
    victim_line = env["db"]._execute(
        "SELECT id FROM bank_statement_lines WHERE society_id=%s AND onboarding_history LIMIT 1", (happy["sid"],), fetch_one=True)["id"]
    with pytest.raises(ob.OnboardingError, match="not found among this society's staged"):
        hist.review_lines(other["sid"], other["admin"], [{"id": victim_line, "action": "reject"}])
    # and the line was not changed
    assert env["db"]._execute("SELECT review_status FROM bank_statement_lines WHERE id=%s", (victim_line,),
                              fetch_one=True)["review_status"] != "rejected"
    # a workbook naming a bank account that is not this society's is refused at parse time.
    # (Seeded account ids repeat across societies; isolation is the composite (society_id, id) key,
    # so the test uses an id that exists nowhere.)
    _write_draft(env, other)
    wb = load_workbook(io.BytesIO(_history_workbook(env, other)))
    for row in wb["Header"].iter_rows(min_row=2):
        if row[0].value == "bank_acc_id":
            row[1].value = 999999
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(ob.OnboardingError, match="not an account of this society"):
        hist.stage_upload(other["sid"], other["admin"], "x.xlsx", buf.getvalue(), "s.pdf", STATEMENT_PDF, control_date=CONTROL)
    assert _count(env["db"], "SELECT COUNT(*) AS n FROM bank_statement_lines WHERE society_id=%s", (other["sid"],)) == 0
    # a non-admin of the right society is refused
    with pytest.raises(ob.OnboardingError, match="administrator"):
        hist.review_lines(other["sid"], 999999999, [])


def test_22_two_admin_sessions_editing_the_review_grid_concurrently(env):
    """Disjoint lines both land; the same line ends in one consistent state, never an error or a torn row."""
    hist, db = env["hist"], env["db"]
    w = _new_society(env, "conc")
    _seat_committee(env, w)
    _write_draft(env, w)
    _stage(env, w, counters=False)
    lines = hist.list_lines(w["sid"])
    assert len(lines) == len(HISTORY)
    a, b = w["acc"]["IncOther"], w["acc"]["RM"]

    def edit(line_id, counter):
        return hist.review_lines(w["sid"], w["admin"], [{"id": line_id, "action": "assign", "counter_acc_id": counter}])

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(edit, lines[0]["id"], a), pool.submit(edit, lines[1]["id"], b),
                pool.submit(edit, lines[2]["id"], a), pool.submit(edit, lines[2]["id"], b)]
        assert [f.result() for f in futs] == [1, 1, 1, 1]
    final = {r["id"]: r for r in hist.list_lines(w["sid"])}
    assert final[lines[0]["id"]]["counter_acc_id"] == a and final[lines[1]["id"]]["counter_acc_id"] == b
    assert final[lines[2]["id"]]["counter_acc_id"] in (a, b)
    assert all(final[i]["review_status"] == "assigned" for i in (lines[0]["id"], lines[1]["id"], lines[2]["id"]))
    assert final[lines[3]["id"]]["review_status"] == "pending"
    assert _count(db, "SELECT COUNT(*) AS n FROM transactions WHERE society_id=%s", (w["sid"],)) == 0


def test_23_duplicate_statement_lines_are_refused_across_uploads(env):
    hist, ob = env["hist"], env["ob"]
    w = _new_society(env, "dup")
    _seat_committee(env, w)
    _write_draft(env, w)
    _stage(env, w)
    # a different period workbook repeating an already-staged line must be refused
    from app.services.xlsx_templates import build_history_statement_template
    db = env["db"]
    accounts = db._execute("SELECT id, name, drcr_account, tab_name, is_active FROM accounts WHERE society_id=%s",
                           (w["sid"],), fetch_all=True)
    data = build_history_statement_template(accounts, bank_acc_id=w["acc"]["SBI"], period_from="2025-04-01",
                                            period_to="2025-04-30", opening_balance=0, closing_balance=5000)
    wb = load_workbook(io.BytesIO(data))
    wb["Transactions"].append(["2025-04-10", "Maintenance collected", None, 5000, "UTR-A1", 5000,
                               w["acc"]["IncOther"], "journal", None, None])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(ob.OnboardingError, match="already staged|appear twice"):
        hist.stage_upload(w["sid"], w["admin"], "dup.xlsx", buf.getvalue(), "s.pdf", STATEMENT_PDF, control_date=CONTROL)
