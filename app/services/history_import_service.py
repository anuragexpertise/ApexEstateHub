# app/services/history_import_service.py
"""Historical Upload: stage a society's pre-Brought-Forward transaction history during onboarding.

Design (Historical Upload.md): when the Brought Forward control date (``history_to_date`` in the
wizard draft) is after ``societies.calc_start_date``, the gap is filled from uploaded bank/cash
statements — never by hand. Lines stage into ``bank_statement_lines``
(``onboarding_history = TRUE``) under an ``onboarding_history_batches`` row per account/period;
nothing touches the ledger until ``fn_activate_society`` posts the reviewed lines inside the
activation transaction (the onboarding guard refuses ledger writes before that).

This module owns: the date rule, workbook parsing/validation, continuity and duplicate checks,
batch supersession, the review actions, and the inputs for the Annex C history controls
(``bf_controls.history_controls``). ``HISTORY_IMPORT_ENABLED=0`` disables the panel and makes the
controls pass through (legacy behaviour for societies already mid-onboarding).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from openpyxl import Workbook, load_workbook

from app.services import onboarding_service as ob
from app.services import paired_intake as pi
from app.services.bf_controls import account_tie_out, history_controls, history_coverage
from app.services.xlsx_templates import HISTORY_TEMPLATE_VERSION, HISTORY_TXN_HEADERS
from database.db_manager import db
from database.money import money

BANK_TABS = ("BkAc", "SBI", "ICICI", "CiH")  # statement-bearing accounts (mirrors the SQL gate)
MAX_ROWS_PER_SHEET = 2000
ENTRY_TYPES = ("journal", "receipt", "expense")
ENTITY_ROLES = ("apartment", "vendor", "security", "assets", "deposits", "other")
_FUZZY_WINDOW = timedelta(days=7)

DISCLAIMER = (
    "EstateHub records exactly what is uploaded here. The society is responsible for the accuracy "
    "and completeness of historical entries before the Brought Forward control date; EstateHub is "
    "not responsible for errors in that historical data."
)


def enabled() -> bool:
    return os.environ.get("HISTORY_IMPORT_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def _db(db_arg=None):
    return db_arg or db


def _assert_admin(society_id: int, actor_id: int | None, db_arg=None) -> None:
    ok = actor_id is not None and _db(db_arg)._execute(
        "SELECT 1 AS x FROM users WHERE id=%s AND society_id=%s AND role='admin'",
        (actor_id, society_id), fetch_one=True)
    if not ok:
        raise ob.OnboardingError("Only the society's administrator can do that.")


def _iso_day(value) -> date | None:
    """Best-effort date parse for spreadsheet cells (date, datetime, ISO or d-m-Y text)."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().replace("/", "-")
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d-%m-%y"):
        try:
            return datetime.strptime(text[:10], fmt).date()  # noqa: DTZ007 - spreadsheet calendar dates carry no timezone by design
        except ValueError:
            continue
    return None


def date_rule(calc_start: date | None, bf_as_on: date | None = None,
              control_date: date | None = None) -> dict:
    """The three-branch date rule (Historical Upload.md D1).

    control = control_date or bf_as_on. required: a historical gap exists and must be covered by
    staged batches. move_calc_start: bf_as_on is before calc_start, so entries dated at the BF
    balance would be refused by the calc_start validation unless the admin confirms moving
    calc_start back to bf_as_on."""
    calc_start = _iso_day(calc_start)
    bf_as_on = _iso_day(bf_as_on)
    control_date = _iso_day(control_date)
    control = control_date or bf_as_on
    return {
        "required": bool(calc_start and control and control > calc_start),
        "move_calc_start": bool(calc_start and bf_as_on and bf_as_on < calc_start),
        "calc_start_date": calc_start.isoformat() if calc_start else None,
        "control_date": control.isoformat() if control else None,
        "period_from": calc_start,
        "period_to_excl": control,
    }


def line_hash(society_id: int, bank_acc_id: int, txn_date: date, signed_amount: Decimal,
              reference_no: str | None, description: str | None) -> str:
    raw = "|".join([
        str(society_id), str(bank_acc_id), txn_date.isoformat(),
        f"{Decimal(signed_amount):.2f}", (reference_no or "").strip().lower(),
        " ".join(str(description or "").split()).lower(),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _money_or_none(value, where: str, errors: list) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return money(value)
    except (InvalidOperation, ValueError, ArithmeticError):
        errors.append(f"{where}: not a number ({value!r}).")
        return None


def parse_history_workbook(data: bytes, accounts_by_id: dict) -> dict:
    """Parse + validate one uploaded history workbook. Pure (no DB).

    Returns {"header": {...}, "bank_rows": [...], "cash_rows": [...], "errors": [...]}.
    Each row: txn_date (date), description, debit/credit (Decimal|None), reference_no,
    balance, counter_acc_id (int|None), entry_type, entity_role, entity_ref, _row (sheet row no).
    SAMPLE rows are skipped. accounts_by_id maps account id -> account row dict."""
    out = {"header": {}, "bank_rows": [], "cash_rows": [], "errors": []}
    errors = out["errors"]
    try:
        wb = load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"Could not open the workbook: {exc}")
        return out
    for sheet in ("Header", "Transactions", "Cash"):
        if sheet not in wb.sheetnames:
            errors.append(f"Sheet '{sheet}' not found (do not rename the template sheets).")
    if errors:
        return out

    def sheet_records(name):
        ws = wb[name]
        headers = [str(c.value).strip().lower() if c.value is not None else "" for c in ws[1]]
        lower = {h: i for i, h in enumerate(headers) if h}
        recs = []
        for idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
            rec = {h: (row[i] if i < len(row) else None) for h, i in lower.items()}
            if all(v is None or (isinstance(v, str) and v.strip() == "") for v in rec.values()):
                continue
            rec["_row"] = idx
            recs.append(rec)
        return recs

    header = {}
    for rec in sheet_records("Header"):
        field = str(rec.get("field") or "").strip()
        if field:
            header[field] = rec.get("value")
    out["header"] = header
    if str(header.get("template_version") or "").strip() != HISTORY_TEMPLATE_VERSION:
        errors.append(f"template_version must be {HISTORY_TEMPLATE_VERSION} (download the current template).")

    def header_money(key):
        return _money_or_none(header.get(key), f"Header {key}", errors)

    def header_int(key):
        raw = header.get(key)
        if raw in (None, ""):
            return None
        try:
            return int(Decimal(str(raw)))
        except (InvalidOperation, ValueError):
            errors.append(f"Header {key}: must be a whole number ({raw!r}).")
            return None

    def header_date(key):
        raw = header.get(key)
        if raw in (None, ""):
            return None
        day = _iso_day(raw)
        if day is None:
            errors.append(f"Header {key}: must be a date as YYYY-MM-DD ({raw!r}).")
        return day

    bank_acc_id = header_int("bank_acc_id")
    cash_acc_id = header_int("cash_acc_id")
    period_from, period_to = header_date("period_from"), header_date("period_to")
    opening, closing = header_money("opening_balance"), header_money("closing_balance")
    cash_opening, cash_closing = header_money("cash_opening_balance"), header_money("cash_closing_balance")
    if bank_acc_id is None:
        errors.append("Header bank_acc_id is required.")
    elif bank_acc_id not in accounts_by_id:
        errors.append(f"Header bank_acc_id {bank_acc_id} is not an account of this society.")
    if cash_acc_id is not None and cash_acc_id not in accounts_by_id:
        errors.append(f"Header cash_acc_id {cash_acc_id} is not an account of this society.")
    if period_from is None or period_to is None:
        errors.append("Header period_from and period_to are required (YYYY-MM-DD).")
    elif period_to < period_from:
        errors.append("Header period_to is before period_from.")
    if opening is None or closing is None:
        errors.append("Header opening_balance and closing_balance are required.")
    parsed_header = {
        "bank_acc_id": bank_acc_id, "cash_acc_id": cash_acc_id,
        "period_from": period_from, "period_to": period_to,
        "opening_balance": opening, "closing_balance": closing,
        "cash_opening_balance": cash_opening, "cash_closing_balance": cash_closing,
    }
    out["header"] = parsed_header
    if bank_acc_id is None or period_from is None or period_to is None or opening is None or closing is None:
        return out  # structural header gaps: row checks cannot run meaningfully

    def parse_rows(sheet, dest):
        recs = sheet_records(sheet)
        if len(recs) > MAX_ROWS_PER_SHEET:
            errors.append(f"{sheet}: {len(recs)} rows exceed the {MAX_ROWS_PER_SHEET} per-file limit; "
                          "split the upload into several files.")
        missing = [h for h in HISTORY_TXN_HEADERS if recs and h not in recs[0]]
        if missing:
            errors.append(f"{sheet}: missing column(s): {', '.join(missing)}.")
            return
        rows = []
        for rec in recs:
            where = f"{sheet} row {rec.get('_row')}"
            desc = str(rec.get("description") or "").strip()
            if desc.lower().startswith("sample"):
                continue
            if not desc:
                errors.append(f"{where}: description is required.")
                continue
            txn_date = _iso_day(rec.get("txn_date"))
            if txn_date is None:
                errors.append(f"{where}: txn_date must be a date (YYYY-MM-DD).")
                continue
            if not (period_from <= txn_date <= period_to):
                errors.append(f"{where}: txn_date {txn_date} is outside the header period "
                              f"{period_from}..{period_to}.")
                continue
            debit = _money_or_none(rec.get("debit"), f"{where} debit", errors)
            credit = _money_or_none(rec.get("credit"), f"{where} credit", errors)
            if (debit is None) == (credit is None):
                errors.append(f"{where}: fill exactly one of debit / credit.")
                continue
            amount = debit if debit is not None else credit
            if amount <= 0:
                errors.append(f"{where}: amount must be greater than 0.")
                continue
            counter = None
            raw_counter = rec.get("counter_acc_id")
            if raw_counter not in (None, ""):
                try:
                    counter = int(Decimal(str(raw_counter)))
                except (InvalidOperation, ValueError):
                    errors.append(f"{where}: counter_acc_id must be a whole number.")
                    continue
                if counter not in accounts_by_id:
                    errors.append(f"{where}: counter_acc_id {counter} is not an account of this society.")
                    continue
                if not accounts_by_id[counter].get("is_active", True):
                    errors.append(f"{where}: counter account {counter} is inactive.")
                    continue
            entry_type = str(rec.get("entry_type") or "journal").strip().lower()
            if entry_type not in ENTRY_TYPES:
                errors.append(f"{where}: entry_type must be one of {', '.join(ENTRY_TYPES)}.")
                continue
            if entry_type == "receipt" and credit is None:
                errors.append(f"{where}: a receipt line must be a credit (money in).")
                continue
            if entry_type == "expense" and debit is None:
                errors.append(f"{where}: an expense line must be a debit (money out).")
                continue
            entity_role = str(rec.get("entity_role") or "").strip().lower() or None
            if entity_role is not None and entity_role not in ENTITY_ROLES:
                errors.append(f"{where}: entity_role must be one of {', '.join(ENTITY_ROLES)}.")
                continue
            rows.append({
                "txn_date": txn_date, "description": desc, "debit": debit, "credit": credit,
                "reference_no": (str(rec.get("reference_no")).strip() or None) if rec.get("reference_no") not in (None, "") else None,
                "balance": _money_or_none(rec.get("balance"), f"{where} balance", errors),
                "counter_acc_id": counter, "entry_type": entry_type,
                "entity_role": entity_role,
                "entity_ref": (str(rec.get("entity_ref")).strip() or None) if rec.get("entity_ref") not in (None, "") else None,
                "_row": rec.get("_row"),
            })
        dest.extend(rows)

    parse_rows("Transactions", out["bank_rows"])
    parse_rows("Cash", out["cash_rows"])

    # Balance continuity: opening + running net must reproduce the sheet's balance column
    # (when filled) and land exactly on the header closing balance.
    def continuity(rows, opening_amt, closing_amt, label):
        if opening_amt is None or closing_amt is None:
            return
        running = opening_amt
        for r in sorted(rows, key=lambda x: (x["txn_date"], x["_row"])):
            running += (r["credit"] or Decimal(0)) - (r["debit"] or Decimal(0))
            if r["balance"] is not None and r["balance"] != running:
                errors.append(f"{label} row {r['_row']}: balance {r['balance']} does not follow from "
                              f"the previous row (computed {running}); a line may be missing.")
        ok, computed, diff = account_tie_out(opening_amt, rows, closing_amt)
        if not ok:
            errors.append(f"{label}: opening {opening_amt} plus the uploaded lines gives {computed}, "
                          f"but the header closing balance is {closing_amt} (difference {diff}).")

    continuity(out["bank_rows"], opening, closing, "Transactions")
    if out["cash_rows"]:
        if cash_acc_id is None:
            errors.append("Cash rows are present but Header cash_acc_id is blank; set the cash-in-hand account id.")
        if cash_opening is None or cash_closing is None:
            errors.append("Cash rows are present but Header cash_opening_balance / cash_closing_balance are blank.")
        continuity(out["cash_rows"], cash_opening, cash_closing, "Cash")
    return out


def gap_dates(society_id: int, db_arg=None):
    """(calc_start, bf_as_on, control_date) for the wizard panel and Annex C."""
    row = _db(db_arg)._execute("SELECT calc_start_date FROM societies WHERE id=%s",
                               (society_id,), fetch_one=True) or {}
    calc = _iso_day(row.get("calc_start_date"))
    bf = (ob.load_draft(society_id).get("brought_forward") or {})
    return calc, _iso_day(bf.get("as_on_date")), _iso_day(bf.get("history_to_date"))


def _set_control_date(society_id: int, actor_id: int, control: date, db_arg=None) -> None:
    d = ob.declaration(society_id) or {}
    draft = dict(d.get("draft") or {})
    bf = dict(draft.get("brought_forward") or {})
    bf["history_to_date"] = control.isoformat()
    draft["brought_forward"] = bf
    # The draft lives inside declaration_json (there is no separate draft column).
    d["draft"] = draft
    _db(db_arg)._execute(
        "UPDATE onboarding_declarations SET declaration_json=%s::jsonb, updated_at=NOW() WHERE society_id=%s",
        (json.dumps(d, default=str), society_id))
    ob._audit(society_id, actor_id, "HISTORY_CONTROL_DATE", "onboarding_declaration", society_id,
              {"history_to_date": control.isoformat()})


def _fuzzy_suspects(rows, staged_keys):
    """Rows that look like a second copy of another line (same signed amount within ±7 days,
    different reference) get fuzzy_candidate instead of pending, so the review grid surfaces them.
    staged_keys: {(signed_amount, date, reference)} of already-staged active lines."""
    suspects = set()
    seen = [(r["txn_date"], (r["credit"] or -r["debit"]), r.get("reference_no")) for r in rows]
    for i, r in enumerate(rows):
        if r.get("counter_acc_id") is not None:
            continue
        amt = r["credit"] or -(r["debit"] or Decimal(0))
        ref = r.get("reference_no")
        for j, (d2, amt2, ref2) in enumerate(seen):
            if i == j or amt2 != amt or abs((d2 - r["txn_date"]).days) > 7:
                continue
            if ref and ref2 and ref.lower() == ref2.lower():
                continue  # same reference on both: the duplicate check owns this pair
            suspects.add(i)
            break
        if i not in suspects:
            for (amt2, d2) in staged_keys:
                if amt2 == amt and abs((d2 - r["txn_date"]).days) <= 7:
                    suspects.add(i)
                    break
    return suspects


def stage_upload(society_id: int, actor_id: int, xlsx_name: str, xlsx_bytes: bytes,
                 pdf_name: str, pdf_bytes: bytes, *, control_date: date | None = None,
                 db_arg=None) -> str:
    """Validate one workbook (+ signed statement PDF) and stage it. Returns a summary message;
    raises ob.OnboardingError with row-level reasons when any check fails (nothing is staged)."""
    if not enabled():
        raise ob.OnboardingError("Historical Import is disabled on this server (HISTORY_IMPORT_ENABLED).")
    _assert_admin(society_id, actor_id, db_arg)
    if ob.annexes_sealed(society_id):
        raise ob.OnboardingError("The annexes are already sealed; historical statements can no longer be changed.")
    d = _db(db_arg)
    accounts = d._execute(
        "SELECT id, name, drcr_account, tab_name, is_active FROM accounts WHERE society_id=%s",
        (society_id,), fetch_all=True) or []
    accounts_by_id = {int(a["id"]): a for a in accounts}
    parsed = parse_history_workbook(xlsx_bytes, accounts_by_id)
    if parsed["errors"]:
        raise ob.OnboardingError(
            "The workbook was rejected and nothing was staged:\n- " + "\n- ".join(parsed["errors"][:12]))
    header, bank_rows, cash_rows = parsed["header"], parsed["bank_rows"], parsed["cash_rows"]
    if not bank_rows and not cash_rows:
        raise ob.OnboardingError("The workbook has no transaction rows (only SAMPLE rows?). Nothing was staged.")

    calc_start, bf_as_on, draft_control = gap_dates(society_id, db_arg)
    control = control_date or draft_control or bf_as_on
    if control is None:
        raise ob.OnboardingError("Set the Brought Forward control date (Historical Import panel) before uploading history.")
    if calc_start is None:
        raise ob.OnboardingError("The calculation start date is not set on this society yet (Accounts step).")
    if control <= calc_start:
        raise ob.OnboardingError(
            f"No historical gap: the control date {control} is not after the calculation start {calc_start}.")
    if header["period_to"] >= control:
        raise ob.OnboardingError(
            f"Header period_to {header['period_to']} must be before the control date {control} "
            "(the last covered day); fix the Header sheet or the control date.")
    if header["period_from"] < calc_start:
        raise ob.OnboardingError(
            f"Header period_from {header['period_from']} is before the calculation start {calc_start}.")
    bank_acc = accounts_by_id.get(header["bank_acc_id"]) or {}
    if bank_acc.get("tab_name") not in BANK_TABS:
        raise ob.OnboardingError(
            f"bank_acc_id {header['bank_acc_id']} ({bank_acc.get('name')}) is not a bank/cash account.")
    if control_date is not None and control_date != draft_control:
        _set_control_date(society_id, actor_id, control_date, db_arg)

    # Resolve member/vendor references now (entity_ref -> entity_id), so a typo fails the upload,
    # not the activation months later.
    flat_ids, vendor_ids = {}, {}
    for r in bank_rows + cash_rows:
        if r["entity_role"] == "apartment" and r["entity_ref"]:
            key = r["entity_ref"]
            if key not in flat_ids:
                row = d._execute("SELECT id FROM apartments WHERE society_id=%s AND flat_number=%s",
                                 (society_id, key), fetch_one=True)
                flat_ids[key] = row["id"] if row else None
            r["entity_id"] = flat_ids[key]
            if r["entity_id"] is None:
                raise ob.OnboardingError(f"{r['entry_type']} reference: flat {key!r} does not exist in this society.")
        elif r["entity_role"] == "vendor" and r["entity_ref"]:
            key = r["entity_ref"]
            if key not in vendor_ids:
                row = d._execute("SELECT id FROM vendors WHERE society_id=%s AND name=%s",
                                 (society_id, key), fetch_one=True)
                vendor_ids[key] = row["id"] if row else None
            r["entity_id"] = vendor_ids[key]
            if r["entity_id"] is None:
                raise ob.OnboardingError(f"{r['entry_type']} reference: vendor {key!r} does not exist in this society.")
        else:
            r["entity_id"] = None

    # Duplicate guard against other active batches (same account/period re-uploads supersede,
    # they are excluded here so re-filing a corrected statement always works).
    def _hash(r, acc_id):
        signed = r["credit"] if r["credit"] is not None else -(r["debit"] or Decimal(0))
        return line_hash(society_id, acc_id, r["txn_date"], signed, r.get("reference_no"), r["description"])

    new_hashes = {}
    for r in bank_rows:
        new_hashes.setdefault(_hash(r, header["bank_acc_id"]), []).append(r)
    cash_acc_id = header["cash_acc_id"]
    if cash_rows:
        for r in cash_rows:
            new_hashes.setdefault(_hash(r, cash_acc_id), []).append(r)
    in_file_dupes = [h for h, rs in new_hashes.items() if len(rs) > 1]
    if in_file_dupes:
        raise ob.OnboardingError(
            f"{len(in_file_dupes)} line(s) appear twice inside this workbook (same date, amount, "
            "reference and narration). Remove the duplicates and upload again.")
    existing = d._execute(
        """SELECT l.line_hash FROM bank_statement_lines l
             JOIN onboarding_history_batches b ON b.batch_id = l.batch_id AND b.society_id = l.society_id
            WHERE l.society_id=%s AND l.onboarding_history AND l.line_hash IS NOT NULL
              AND b.status IN ('staged', 'reviewed')
              AND NOT (b.bank_acc_id=%s AND b.period_from=%s AND b.period_to=%s)""",
        (society_id, header["bank_acc_id"], header["period_from"], header["period_to"]),
        fetch_all=True) or []
    staged_hashes = {r["line_hash"] for r in existing}
    dupes = [h for h in new_hashes if h in staged_hashes]
    if dupes:
        raise ob.OnboardingError(
            f"{len(dupes)} line(s) are already staged from another upload (same date, amount, reference "
            "and narration). Re-uploading under the same account and period supersedes the old batch instead.")

    ev = pi.file_pair(society_id, actor_id, "history", xlsx_name or "", xlsx_bytes,
                      pdf_name or "", pdf_bytes,
                      {"bank_acc_id": header["bank_acc_id"], "period_from": str(header["period_from"]),
                       "period_to": str(header["period_to"]), "control_date": str(control)})
    xlsx_sha = hashlib.sha256(xlsx_bytes).hexdigest()

    def _insert_batch(rows, acc_id, source, opening_amt, closing_amt):
        batch_id = str(uuid.uuid4())
        d._execute(
            """INSERT INTO onboarding_history_batches
               (society_id, batch_id, bank_acc_id, source, period_from, period_to, opening_balance,
                closing_balance, row_count, file_sha256, evidence_id, status, uploaded_by)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'staged',%s)""",
            (society_id, batch_id, acc_id, source, header["period_from"], header["period_to"],
             opening_amt, closing_amt, len(rows), xlsx_sha, ev["id"], actor_id))
        # Re-upload of the same account+period supersedes its predecessor (audit trail kept).
        d._execute(
            """UPDATE onboarding_history_batches SET status='superseded'
                WHERE society_id=%s AND bank_acc_id=%s AND source=%s AND period_from=%s AND period_to=%s
                  AND batch_id<>%s AND status IN ('staged','reviewed')""",
            (society_id, acc_id, source, header["period_from"], header["period_to"], batch_id))
        fuzzy = _fuzzy_suspects(rows, [])
        for i, r in enumerate(rows):
            status = "assigned" if r["counter_acc_id"] is not None else (
                "fuzzy_candidate" if i in fuzzy else "pending")
            d._execute(
                """INSERT INTO bank_statement_lines
                   (society_id, txn_date, description, debit, credit, reference_no, balance, batch_id,
                    bank_acc_id, counter_acc_id, review_status, source, onboarding_history, entry_type,
                    entity_role, entity_id, entity_ref, line_hash, uploaded_by)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE,%s,%s,%s,%s,%s,%s)""",
                (society_id, r["txn_date"], r["description"], r["debit"], r["credit"],
                 r.get("reference_no"), r.get("balance"), batch_id, acc_id, r["counter_acc_id"],
                 status, source, r["entry_type"], r["entity_role"], r.get("entity_id"),
                 r.get("entity_ref"), _hash(r, acc_id), actor_id))
        return batch_id, fuzzy

    summary = []
    if bank_rows:
        _, fuzzy = _insert_batch(bank_rows, header["bank_acc_id"], "bank",
                                 header["opening_balance"], header["closing_balance"])
        assigned = sum(1 for r in bank_rows if r["counter_acc_id"] is not None)
        summary.append(f"bank account {header['bank_acc_id']}: {len(bank_rows)} line(s), "
                       f"{assigned} with a counter account, {len(fuzzy)} possible duplicate(s) to review")
    if cash_rows:
        _insert_batch(cash_rows, cash_acc_id, "cash",
                      header["cash_opening_balance"], header["cash_closing_balance"])
        summary.append(f"cash: {len(cash_rows)} line(s) staged")
    ob._audit(society_id, actor_id, "HISTORY_STAGED", "onboarding_history_batches", ev["id"],
              {"bank_acc_id": header["bank_acc_id"], "period_from": str(header["period_from"]),
               "period_to": str(header["period_to"]), "control_date": str(control),
               "bank_rows": len(bank_rows), "cash_rows": len(cash_rows)})
    return ("Historical statement staged for " + "; ".join(summary) +
            ". Assign counter accounts to the remaining lines in the review grid; the journal "
            "posting happens at activation. " + DISCLAIMER)


def list_batches(society_id: int, db_arg=None) -> list[dict]:
    return _db(db_arg)._execute(
        """SELECT * FROM onboarding_history_batches
            WHERE society_id=%s ORDER BY bank_acc_id, source, period_from, id""",
        (society_id,), fetch_all=True) or []


def list_lines(society_id: int, *, limit: int = 1000, db_arg=None) -> list[dict]:
    return _db(db_arg)._execute(
        """SELECT l.id, l.txn_date, l.description, l.debit, l.credit, l.reference_no, l.balance,
                  l.bank_acc_id, l.counter_acc_id, l.review_status, l.source, l.entry_type,
                  l.entity_role, l.entity_id, l.entity_ref, l.posted_journal_id, l.batch_id,
                  b.status AS batch_status
             FROM bank_statement_lines l
             JOIN onboarding_history_batches b ON b.batch_id = l.batch_id AND b.society_id = l.society_id
            WHERE l.society_id=%s AND l.onboarding_history
            ORDER BY l.txn_date, l.id LIMIT %s""",
        (society_id, int(limit)), fetch_all=True) or []


def review_lines(society_id: int, actor_id: int, updates: list[dict], db_arg=None) -> int:
    """Apply review-grid edits: [{"id", "counter_acc_id"?, "action": assign|accept|reject}].
    Cross-society lines are refused by the society_id predicate on every update."""
    _assert_admin(society_id, actor_id, db_arg)
    if ob.annexes_sealed(society_id):
        raise ob.OnboardingError("The annexes are already sealed; historical lines can no longer be changed.")
    d = _db(db_arg)
    done = 0
    for u in updates or []:
        line_id = u.get("id")
        action = str(u.get("action") or "assign").lower()
        row = d._execute(
            """SELECT l.id, l.counter_acc_id, l.review_status, l.posted_journal_id
                 FROM bank_statement_lines l
                 JOIN onboarding_history_batches b ON b.batch_id = l.batch_id AND b.society_id = l.society_id
                WHERE l.id=%s AND l.society_id=%s AND l.onboarding_history
                  AND b.status IN ('staged', 'reviewed')""",
            (line_id, society_id), fetch_one=True)
        if not row:
            raise ob.OnboardingError(f"Line {line_id} was not found among this society's staged historical lines.")
        if row.get("posted_journal_id") is not None:
            raise ob.OnboardingError(f"Line {line_id} is already posted; it cannot be changed.")
        counter = u.get("counter_acc_id", row.get("counter_acc_id"))
        if counter in ("", None):
            counter = None
        else:
            counter = int(counter)
            acc = d._execute("SELECT id, is_active FROM accounts WHERE id=%s AND society_id=%s",
                             (counter, society_id), fetch_one=True)
            if not acc:
                raise ob.OnboardingError(f"Counter account {counter} is not an account of this society.")
            if not acc.get("is_active", True):
                raise ob.OnboardingError(f"Counter account {counter} is inactive.")
        if action == "reject":
            d._execute("UPDATE bank_statement_lines SET review_status='rejected' WHERE id=%s AND society_id=%s",
                       (line_id, society_id))
        elif action == "accept":
            if counter is None:
                raise ob.OnboardingError(f"Line {line_id}: assign a counter account before accepting it.")
            new_status = "accepted" if row.get("review_status") == "fuzzy_candidate" else "assigned"
            d._execute("UPDATE bank_statement_lines SET counter_acc_id=%s, review_status=%s "
                       "WHERE id=%s AND society_id=%s",
                       (counter, new_status, line_id, society_id))
        elif action == "assign":
            if counter is None:
                raise ob.OnboardingError(f"Line {line_id}: no counter account chosen.")
            d._execute("UPDATE bank_statement_lines SET counter_acc_id=%s, review_status='assigned' "
                       "WHERE id=%s AND society_id=%s",
                       (counter, line_id, society_id))
        else:
            raise ob.OnboardingError(f"Unknown review action {action!r}.")
        done += 1
    if done:
        ob._audit(society_id, actor_id, "HISTORY_REVIEWED", "bank_statement_lines", None,
                  {"lines": done})
    return done


def _analyse(society_id: int, calc_start: date, control_date: date,
             bf_rows: list[dict] | None, db_arg=None) -> dict:
    """Coverage, per-account tie-out figures and the unreviewed-line count. Shared by the Annex C
    controls (controls_for) and the wizard panel summary (panel_summary) so both always agree."""
    d = _db(db_arg)
    bf_by_acc = {}
    for r in bf_rows or []:
        try:
            bf_by_acc[int(r["acc_id"])] = r
        except (KeyError, TypeError, ValueError):
            continue
    active = [b for b in list_batches(society_id, db_arg) if b.get("status") in ("staged", "reviewed", "posted")]
    primary = (d._execute("SELECT primary_bank_account_id AS pid FROM societies WHERE id=%s",
                          (society_id,), fetch_one=True) or {}).get("pid")
    required_accs = set()
    if primary:
        required_accs.add(int(primary))
    acc_rows = d._execute(
        "SELECT id, drcr_account, tab_name FROM accounts WHERE society_id=%s AND tab_name = ANY(%s)",
        (society_id, list(BANK_TABS)), fetch_all=True) or []
    for a in acc_rows:
        bf = bf_by_acc.get(int(a["id"]))
        if bf is not None and money(bf.get("bf_amount")) > 0:
            required_accs.add(int(a["id"]))
    required_accs.update(int(b["bank_acc_id"]) for b in active)
    coverage = history_coverage(active, sorted(required_accs), calc_start, control_date)
    # Tie-out per account with batches: BF opening (signed in the account's direction)
    # + staged non-rejected movements == last batch closing.
    lines = list_lines(society_id, limit=100000, db_arg=db_arg)
    acc_side = {int(a["id"]): a.get("drcr_account") for a in acc_rows}
    tie_outs = []
    for acc_id in sorted({int(b["bank_acc_id"]) for b in active}):
        acc_batches = sorted([b for b in active if int(b["bank_acc_id"]) == acc_id],
                             key=lambda b: (b["period_from"], b["id"]))
        bf = bf_by_acc.get(acc_id)
        opening = Decimal(0)
        if bf is not None:
            amt = money(bf.get("bf_amount"))
            opening = amt if (bf.get("side") or acc_side.get(acc_id)) == acc_side.get(acc_id) else -amt
        rows = [l for l in lines if int(l["bank_acc_id"]) == acc_id
                and l.get("batch_status") in ("staged", "reviewed", "posted")
                and l.get("review_status") != "rejected"]
        closing = acc_batches[-1]["closing_balance"]
        ok, computed, diff = account_tie_out(opening, rows, closing)
        tie_outs.append({"acc_id": acc_id, "difference": diff, "passed": ok,
                         "opening": opening, "movements": computed - opening,
                         "closing": money(closing)})
    unreviewed = sum(
        1 for l in lines
        if l.get("batch_status") in ("staged", "reviewed")
        and (l.get("review_status") in ("pending", "fuzzy_candidate")
             or (l.get("counter_acc_id") is None and l.get("review_status") != "rejected")))
    covered_until = {}
    for b in active:
        a = int(b["bank_acc_id"])
        if a not in covered_until or b["period_to"] > covered_until[a]:
            covered_until[a] = b["period_to"]
    return {"coverage": coverage, "tie_outs": tie_outs, "unreviewed": unreviewed,
            "required_accs": sorted(required_accs), "covered_until": covered_until}


def controls_for(society_id: int, calc_start: date | None, control_date: date | None,
                 bf_rows: list[dict] | None, db_arg=None) -> dict:
    """The three Annex C history controls for one society (pure verdicts via bf_controls)."""
    rule = date_rule(calc_start, control_date=control_date)
    if not enabled() or not rule["required"]:
        return history_controls(required=False, coverage=None, tie_outs=[], unreviewed_count=0)
    # Callers may pass ISO strings (onboarding_service._iso_day returns 'YYYY-MM-DD'); the coverage
    # maths compares dates, so use the coerced values from the rule.
    a = _analyse(society_id, rule["period_from"], rule["period_to_excl"], bf_rows, db_arg)
    return history_controls(required=True, coverage=a["coverage"], tie_outs=a["tie_outs"],
                            unreviewed_count=a["unreviewed"])


def panel_summary(society_id: int, calc_start: date | None, control_date: date | None,
                  bf_rows: list[dict] | None, db_arg=None) -> dict | None:
    """What the wizard's Historical Import panel shows: per-account coverage percentage and
    the tie-out figures (opening, movements, closing, difference), plus gaps and the number of
    lines still to review. None when no historical gap applies."""
    rule = date_rule(calc_start, control_date=control_date)
    if not enabled() or not rule["required"]:
        return None
    calc_start, control_date = rule["period_from"], rule["period_to_excl"]
    a = _analyse(society_id, calc_start, control_date, bf_rows, db_arg)
    total_days = max((control_date - calc_start).days, 1)
    accounts = []
    for t in a["tie_outs"]:
        until = a["covered_until"].get(t["acc_id"])
        covered = 0 if until is None else max(0, min((until - calc_start).days + 1, total_days))
        accounts.append({**t, "coverage_pct": round(100 * covered / total_days)})
    for acc_id in a["required_accs"]:
        if not any(x["acc_id"] == acc_id for x in accounts):
            accounts.append({"acc_id": acc_id, "difference": None, "passed": False, "opening": None,
                             "movements": None, "closing": None, "coverage_pct": 0})
    accounts.sort(key=lambda x: x["acc_id"])
    return {"accounts": accounts, "gaps": a["coverage"]["gaps"], "unreviewed": a["unreviewed"],
            "ok": a["coverage"]["ok"] and a["unreviewed"] == 0 and all(x["passed"] for x in accounts)}


def error_report_bytes(errors: list[str]) -> bytes:
    """Downloadable row-level error report for a rejected workbook."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Errors"
    ws.append(["error"])
    for e in errors or []:
        ws.append([e])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
