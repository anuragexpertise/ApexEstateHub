"""
Shared xlsx template builder / upload parser for onboarding (items 6, 9, 10).
"""
from __future__ import annotations

import io
from dataclasses import dataclass

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Protection
from openpyxl.worksheet.datavalidation import DataValidation


@dataclass
class ParseResult:
    rows: list[dict]
    errors: list[str]


def _protect_sheet(ws):
    ws.protection.sheet = True
    ws.protection.enable()


def build_tds_template(rows: list[dict]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "TDS Rates"
    headers = [
        "section","section_2025","discriminator","reference_rate","nature_of_income","effective_start_date","rate","rate_no_pan","single_bill_threshold","annual_aggregate_threshold"
    ]
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=c)
        cell.font = Font(bold=True)
    locked_fill = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")
    for r, item in enumerate(rows or [], start=2):
        ws.cell(row=r, column=1, value=item.get("section") or "").protection = Protection(locked=True)
        ws.cell(row=r, column=2, value=item.get("section_2025") or item.get("it2025_twin") or "").protection = Protection(locked=True)
        ws.cell(row=r, column=3, value=item.get("discriminator") or "").protection = Protection(locked=True)
        ws.cell(row=r, column=4, value=item.get("reference_rate") or "").protection = Protection(locked=True)
        ws.cell(row=r, column=5, value=item.get("nature_of_income") or "")
        ws.cell(row=r, column=6, value=item.get("effective_start_date") or "")
        ws.cell(row=r, column=7, value=""); ws.cell(row=r, column=8, value=""); ws.cell(row=r, column=9, value=""); ws.cell(row=r, column=10, value="")
        for c in (1, 2, 3, 4):
            ws.cell(row=r, column=c).fill = locked_fill
    dv = DataValidation(type="decimal", operator="between", formula1="0", formula2="100", allow_blank=True)
    dv.add("G2:J500"); ws.add_data_validation(dv)
    ws.freeze_panes = "A2"

    # Header sheet
    wh = wb.create_sheet("Header")
    wh.append(["tan", "effective_date"])
    wh.append(["", "YYYY-MM-DD"])

    # Instructions
    wi = wb.create_sheet("Instructions")
    wi.append(["Notes"])
    wi.append(["Rates are as signed by the CA and are not marked provisional. Leave a rate blank if TDS does not apply to that row. Upload the CA-signed scan in EstateHub (server SHA-256). effective_start_date (YYYY-MM-DD) gives one row its own effective date; leave it blank to use the Header effective_date."])
    wi.append(["Tax Year 2026-27 onward: file under the Income-tax Act, 2025 section numbers where applicable."])
    wi.append(["Only .xlsx is accepted. Numbers must be >= 0."])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


ELECTION_COLUMNS = ["office", "flat_number", "name", "email", "mobile", "flat_area_sqft", "resolution_ref"]


def build_election_template(rows: list[dict] | None = None) -> bytes:
    """Election Results.xlsx: one row each for President, Secretary, Treasurer and the Grievance officer."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Election Results"
    ws.append(ELECTION_COLUMNS)
    for c in range(1, len(ELECTION_COLUMNS) + 1):
        ws.cell(row=1, column=c).font = Font(bold=True)
    by_office = {str(r.get("office")): r for r in (rows or [])}
    locked_fill = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")
    for i, office in enumerate(("president", "secretary", "treasurer", "grievance_officer"), start=2):
        item = by_office.get(office) or {}
        ws.cell(row=i, column=1, value=office).fill = locked_fill
        for c, h in enumerate(ELECTION_COLUMNS[1:], start=2):
            ws.cell(row=i, column=c, value=item.get(h) or "")
    ws.freeze_panes = "A2"
    wi = wb.create_sheet("Instructions")
    wi.append(["Notes"])
    wi.append(["Keep the office column as is. President, Secretary and Treasurer need three different flats and three different emails; each needs a mobile and the resolution reference under which they were elected."])
    wi.append(["The grievance_officer row needs only name, email and (optionally) mobile."])
    wi.append(["Passwords, signature images and the signed minutes are not taken from this file: add them on each office card, then print, sign, scan and upload the signed Election Results."])
    wi.append(["Only .xlsx is accepted."])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


BYE_LAW_COLUMNS = ["clause_id", "clause_title", "choice", "variation_text", "note"]
BYE_LAW_CHOICES = ("adopted_as_is", "adopted_with_variation", "not_adopted")


def build_bye_laws_template(clauses, current: dict | None = None, locked=()) -> bytes:
    """Society_bye_laws.xlsx: one row per Model Bye-Law clause (1-58). `clauses` is [(clause_id, title)], `current` maps
    clause_id -> {"choice", "variation_text"} (what is already recorded), `locked` are clauses that cannot be 'not_adopted'."""
    current = current or {}
    locked = set(locked or ())
    wb = Workbook()
    ws = wb.active
    ws.title = "Bye-laws"
    ws.append(BYE_LAW_COLUMNS)
    for c in range(1, len(BYE_LAW_COLUMNS) + 1):
        ws.cell(row=1, column=c).font = Font(bold=True)
    grey = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")
    for r, (cid, title) in enumerate(clauses, start=2):
        cur = current.get(cid) or {}
        ws.cell(row=r, column=1, value=cid).fill = grey
        ws.cell(row=r, column=2, value=title).fill = grey
        ws.cell(row=r, column=3, value=cur.get("choice") or "")
        ws.cell(row=r, column=4, value=cur.get("variation_text") or "")
        ws.cell(row=r, column=5, value="Enforced by the engine: cannot be 'not_adopted'" if cid in locked else "")
    dv = DataValidation(type="list", formula1='"{}"'.format(",".join(BYE_LAW_CHOICES)), allow_blank=True)
    dv.add("C2:C%d" % (len(clauses) + 1))  # noqa: UP031
    ws.add_data_validation(dv)
    ws.freeze_panes = "A2"
    wi = wb.create_sheet("Instructions")
    wi.append(["Notes"])
    wi.append(["choice: adopted_as_is, adopted_with_variation or not_adopted. Leave choice blank to leave that clause as it is."])
    wi.append(["adopted_with_variation needs variation_text. Clauses marked in the note column cannot be not_adopted."])
    wi.append(["The choices stay provisional until the General Body resolution is recorded. Print, sign, scan and upload the signed list in EstateHub."])
    wi.append(["Do not change clause_id. Only .xlsx is accepted."])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def validate_bye_law_rows(rows: list[dict], valid_ids, locked=()) -> ParseResult:
    """Validate parsed Society_bye_laws.xlsx rows. Returns the rows to apply ({clause_id, choice, variation_text}) and ALL
    the errors (one list), so the user fixes the file once. Blank choices are skipped (clause left unchanged)."""
    valid = {str(v).upper(): str(v) for v in valid_ids}
    locked = {str(v).upper() for v in (locked or ())}
    out, errors, seen = [], [], set()
    for i, rec in enumerate(rows or [], start=2):
        raw_id = str(rec.get("clause_id") or "").strip().upper()
        choice = str(rec.get("choice") or "").strip().lower().replace(" ", "_").replace("-", "_")
        var = str(rec.get("variation_text") or "").strip()
        if not raw_id and not choice:
            continue
        if raw_id not in valid:
            errors.append(f"Row {i}: unknown clause '{rec.get('clause_id')}'.")
            continue
        if raw_id in seen:
            errors.append(f"Row {i}: clause {raw_id} appears more than once.")
            continue
        seen.add(raw_id)
        if not choice:
            continue
        if choice not in BYE_LAW_CHOICES:
            errors.append(f"Row {i}: {raw_id} choice must be one of {', '.join(BYE_LAW_CHOICES)}.")
            continue
        if choice == "adopted_with_variation" and not var:
            errors.append(f"Row {i}: {raw_id} is adopted_with_variation but variation_text is empty.")
            continue
        if choice == "not_adopted" and raw_id in locked:
            errors.append(f"Row {i}: {raw_id} is enforced by the engine and cannot be not_adopted.")
            continue
        out.append({"clause_id": valid[raw_id], "choice": choice,
                    "variation_text": var if choice == "adopted_with_variation" else ""})
    return ParseResult(rows=out, errors=errors)


def parse_bytes(raw: bytes, filename: str, sheet: str, required: list[str], max_rows: int = 500,
                max_bytes: int = 1_048_576) -> ParseResult:
    """Parse an xlsx from raw bytes. Same contract as parse_upload but takes bytes instead of a data URL."""
    # Basic guards
    if filename and filename.lower().endswith(".xls"):
        return ParseResult(rows=[], errors=["Only .xlsx is accepted (not .xls)."])
    if len(raw) > max_bytes:
        return ParseResult(rows=[], errors=["File exceeds 1 MB."])
    try:
        wb = load_workbook(io.BytesIO(raw), data_only=True)
    except Exception as exc:  # noqa: BLE001
        return ParseResult(rows=[], errors=[f"Could not open xlsx: {exc}"])
    if sheet not in wb.sheetnames:
        return ParseResult(rows=[], errors=[f"Sheet '{sheet}' not found."])
    ws = wb[sheet]
    # header
    headers = []
    for cell in ws[1]:
        headers.append(str(cell.value).strip().lower() if cell.value is not None else "")
    lower = {h: i for i, h in enumerate(headers) if h}
    missing = [r for r in required if r.lower() not in lower]
    if missing:
        return ParseResult(rows=[], errors=[f"Missing column(s): {', '.join(missing)}"])
    rows = []
    errors = []
    for idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if idx - 1 > max_rows:
            errors.append(f"Too many rows (> {max_rows}).")
            break
        rec = {}
        for h, cidx in lower.items():
            rec[h] = row[cidx] if cidx < len(row) else None
        # skip empty
        if all((v is None or str(v).strip() == "") for v in rec.values()):
            continue
        rows.append(rec)
    return ParseResult(rows=rows, errors=errors)


def parse_upload(contents: str, filename: str, sheet: str, required: list[str], max_rows: int = 500,
                 max_bytes: int = 1_048_576) -> ParseResult:
    if contents and "," in contents:
        import base64
        b = contents.split(",", 1)[1]
        raw = base64.b64decode(b)
    else:
        raw = b""
    return parse_bytes(raw, filename, sheet, required, max_rows=max_rows, max_bytes=max_bytes)


# ── CA / advocate questionnaire (intake 3) ───────────────────────────────────────
CA_QUESTIONS = [
    ("registration_no", "Society registration number (as on the certificate)", "text", True),
    ("registration_date", "Date of registration (YYYY-MM-DD)", "date", True),
    ("society_pan", "PAN of the society", "text", True),
    ("society_tan", "TAN of the society (leave blank if none)", "text", False),
    ("gst_status", "GST status (registered / not_required / below_threshold)", "choice", True),
    ("gstin", "GSTIN (required only if registered)", "text", False),
    ("tds_applicable", "Is TDS deduction applicable to the society's payments? (yes/no)", "yesno", True),
    ("last_audit_fy", "Financial year of the last audited statements", "text", True),
    ("audit_qualified", "Was the last audit report qualified? (yes/no)", "yesno", True),
    ("audit_qualification", "If qualified, summarise the qualification", "text", False),
    ("litigation_pending", "Any pending litigation or notice against the society? (yes/no)", "yesno", True),
    ("litigation_summary", "If yes, give details", "text", False),
    ("statutory_dues_pending", "Any statutory dues (GST / TDS / income tax) unpaid? (yes/no)", "yesno", True),
    ("reviewer_name", "Name of the CA / advocate giving this review", "text", True),
    ("reviewer_membership", "Membership / enrolment number", "text", True),
    ("review_date", "Date of the review letter (YYYY-MM-DD)", "date", True),
]

CA_SHEET = "CA Questionnaire"


def build_ca_questionnaire_template(prefill: dict | None = None) -> bytes:
    """CA questionnaire xlsx: query column locked/grey, value column fillable. yes/no and GST-status picklists."""
    prefill = prefill or {}
    wb = Workbook()
    ws = wb.active
    ws.title = CA_SHEET
    ws.append(["query", "value"])
    for c in range(1, 3):
        ws.cell(row=1, column=c).font = Font(bold=True)
    locked_fill = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")
    yesno_rows, gst_row = [], None
    for r, (key, query, kind, required) in enumerate(CA_QUESTIONS, start=2):
        ws.cell(row=r, column=1, value=query).protection = Protection(locked=True)
        ws.cell(row=r, column=1).fill = locked_fill
        ws.cell(row=r, column=2, value=str(prefill.get(key) or ""))
        if kind == "yesno":
            yesno_rows.append(r)
        if key == "gst_status":
            gst_row = r
    dv_yesno = DataValidation(type="list", formula1='"yes,no"', allow_blank=True)
    dv_yesno.add(f"B2:B{len(CA_QUESTIONS) + 1}")
    ws.add_data_validation(dv_yesno)
    if gst_row:
        dv_gst = DataValidation(type="list", formula1='"registered,not_required,below_threshold"', allow_blank=True)
        dv_gst.add(f"B{gst_row}")
        ws.add_data_validation(dv_gst)
    ws.freeze_panes = "A2"
    _protect_sheet(ws)

    wi = wb.create_sheet("Instructions")
    wi.append(["Notes"])
    wi.append(["Answer every question marked required. Leave conditional questions (GSTIN, audit qualification, litigation summary) blank unless the trigger answer makes them required."])
    wi.append(["yes/no answers must be exactly 'yes' or 'no'. GST status must be one of: registered, not_required, below_threshold."])
    wi.append(["Dates use YYYY-MM-DD. Do not change the query column: it is locked."])
    wi.append(["Upload this workbook together with the CA review letter (PDF). Only .xlsx is accepted."])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ── Account / label balances (intake 4) ──────────────────────────────────────────


def build_bf_statement_template(accounts: list[dict], fy: int, as_on: str | None) -> bytes:
    """Brought Forward statement xlsx: ONE sheet named ``str(fy)``.

    Header row: account_id, account_tab, account_name, label, side, amount, as_on_date.
    One row per visible has_bf account (in bf_layout order: Cr then Dr). account_id / account_tab / account_name / side /
    as_on_date are pre-filled and locked; label and amount are blank for the admin to fill. Amount cells accept >= 0.
    No Tally / Header / Instructions sheets, and the sheet is not protected.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = str(fy)
    headers = ["account_id", "account_tab", "account_name", "label", "side", "amount", "as_on_date"]
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        ws.cell(row=1, column=c).font = Font(bold=True)
    locked_fill = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")
    for r, acc in enumerate(accounts or [], start=2):
        ws.cell(row=r, column=1, value=acc["account_id"]).protection = Protection(locked=True)
        ws.cell(row=r, column=2, value=acc["account_tab"]).protection = Protection(locked=True)
        ws.cell(row=r, column=3, value=acc["account_name"]).protection = Protection(locked=True)
        ws.cell(row=r, column=4, value="")
        ws.cell(row=r, column=5, value=acc["side"]).protection = Protection(locked=True)
        ws.cell(row=r, column=6, value="")
        ws.cell(row=r, column=7, value=as_on or "YYYY-MM-DD").protection = Protection(locked=True)
        for c in (1, 2, 3, 5, 7):
            ws.cell(row=r, column=c).fill = locked_fill
    dv = DataValidation(type="decimal", operator="greaterThanOrEqual", formula1="0", allow_blank=True)
    if accounts:
        dv.add(f"F2:F{len(accounts) + 1}")
        ws.add_data_validation(dv)
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ── Historical Upload statement template (Historical Upload.md, Phase 2) ─────────────────────

HISTORY_TEMPLATE_VERSION = "1"

HISTORY_TXN_HEADERS = [
    "txn_date", "description", "debit", "credit", "reference_no", "balance",
    "counter_acc_id", "entry_type", "entity_role", "entity_ref",
]

HISTORY_DISCLAIMER = (
    "EstateHub records exactly what is uploaded here. The society is responsible for the "
    "accuracy and completeness of historical entries for the period before the Brought "
    "Forward control date; EstateHub is not responsible for errors in that historical data."
)


def build_history_statement_template(accounts: list[dict], *, bank_acc_id=None, period_from=None,
                                     period_to=None, opening_balance=None, closing_balance=None,
                                     cash_acc_id=None, cash_opening_balance=None,
                                     cash_closing_balance=None) -> bytes:
    """Historical statement xlsx for ONE bank account over one period.

    Sheets: Header (key/value: template_version, bank_acc_id, period_from, period_to inclusive,
    opening/closing balances, plus the cash-in-hand equivalents), Transactions and Cash (the
    same columns: txn_date, description, debit, credit, reference_no, balance, counter_acc_id,
    entry_type, entity_role, entity_ref), Accounts (the society chart the counter_acc_id values
    must come from; greyed/locked), Instructions (rules + the historical-data disclaimer).
    One sample row per transaction sheet is pre-filled with a description starting "SAMPLE";
    the parser skips those rows. entry_type/entity_role carry the Phase-2 receipt/expense
    intent; the counter account is mandatory at posting whatever the type."""
    wb = Workbook()

    header = wb.active
    header.title = "Header"
    header.append(["field", "value"])
    for c in (1, 2):
        header.cell(row=1, column=c).font = Font(bold=True)
    locked_fill = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")
    header_rows = [
        ("template_version", HISTORY_TEMPLATE_VERSION),
        ("bank_acc_id", bank_acc_id),
        ("period_from", period_from),
        ("period_to", period_to),
        ("opening_balance", opening_balance),
        ("closing_balance", closing_balance),
        ("cash_acc_id", cash_acc_id),
        ("cash_opening_balance", cash_opening_balance),
        ("cash_closing_balance", cash_closing_balance),
    ]
    for r, (key, val) in enumerate(header_rows, start=2):
        header.cell(row=r, column=1, value=key).protection = Protection(locked=True)
        header.cell(row=r, column=1).fill = locked_fill
        header.cell(row=r, column=2, value=("" if val is None else val))
    header.freeze_panes = "A2"

    def _txn_sheet(title, sample_desc):
        ws = wb.create_sheet(title)
        ws.append(HISTORY_TXN_HEADERS)
        for c in range(1, len(HISTORY_TXN_HEADERS) + 1):
            ws.cell(row=1, column=c).font = Font(bold=True)
        ws.cell(row=2, column=1, value=period_from or "2025-10-01")
        ws.cell(row=2, column=2, value=sample_desc)
        ws.cell(row=2, column=4, value=1000)
        ws.cell(row=2, column=8, value="journal")
        ws.cell(row=2, column=9, value="other")
        ws.freeze_panes = "A2"
        return ws

    for title, sample in (("Transactions", "SAMPLE - DELETE THIS ROW: bank charge"),
                          ("Cash", "SAMPLE - DELETE THIS ROW: cash paid for stationery")):
        ws = _txn_sheet(title, sample)
        dv_amt = DataValidation(type="decimal", operator="greaterThanOrEqual", formula1="0", allow_blank=True)
        dv_amt.add("C2:C2001")
        dv_amt.add("D2:D2001")
        ws.add_data_validation(dv_amt)
        dv_acc = DataValidation(type="whole", operator="greaterThanOrEqual", formula1="1", allow_blank=True)
        dv_acc.add("G2:G2001")
        ws.add_data_validation(dv_acc)
        dv_type = DataValidation(type="list", formula1='"journal,receipt,expense"', allow_blank=True)
        dv_type.add("H2:H2001")
        ws.add_data_validation(dv_type)
        dv_role = DataValidation(type="list", formula1='"apartment,vendor,security,assets,deposits,other"',
                                 allow_blank=True)
        dv_role.add("I2:I2001")
        ws.add_data_validation(dv_role)

    acc_ws = wb.create_sheet("Accounts")
    acc_ws.append(["account_id", "account_name", "side", "tab_name"])
    for c in range(1, 5):
        acc_ws.cell(row=1, column=c).font = Font(bold=True)
    # Accounts come in the paired_intake "eligible" shape (account_id/account_name/side) or the raw
    # accounts-table shape (id/name/drcr_account/tab_name); accept both so callers need no adapter.
    for r, acc in enumerate(accounts or [], start=2):
        vals = [
            acc.get("account_id", acc.get("id")),
            acc.get("account_name", acc.get("name")),
            acc.get("side", acc.get("drcr_account")),
            acc.get("tab_name", ""),
        ]
        for c, v in enumerate(vals, start=1):
            cell = acc_ws.cell(row=r, column=c, value=v)
            cell.protection = Protection(locked=True)
            cell.fill = locked_fill
    acc_ws.freeze_panes = "A2"

    ins = wb.create_sheet("Instructions")
    ins.append(["Historical Upload - instructions"])
    ins.cell(row=1, column=1).font = Font(bold=True)
    lines = [
        "1. Fill the Header sheet: bank_acc_id (from the Accounts sheet), period_from / period_to "
        "(YYYY-MM-DD, period_to inclusive), opening_balance and closing_balance of that account.",
        "2. One row per bank movement on Transactions; one row per cash movement on Cash. "
        "Fill exactly ONE of debit / credit per row (the other must stay blank).",
        "3. counter_acc_id is required on every row: the chart account on the other side of the "
        "entry (expense/income/etc. for a bank line). Rows without one must be assigned in the review grid.",
        "4. entry_type is journal unless the line is a member receipt (receipt) or a payment to a "
        "vendor/party (expense); then fill entity_role and entity_ref (flat number for an apartment, "
        "vendor name for a vendor).",
        "5. Dates must lie inside [period_from, period_to]. At most 2,000 rows per sheet per file; "
        "upload several files for longer periods. Upload this file together with the signed bank "
        "statement PDF for the same period.",
        "6. Rows whose description starts with SAMPLE are ignored by the uploader.",
        "",
        HISTORY_DISCLAIMER,
        f"Template version {HISTORY_TEMPLATE_VERSION}. Do not rename the sheets or the header fields.",
    ]
    for r, text in enumerate(lines, start=2):
        ins.cell(row=r, column=1, value=text)
    ins.sheet_properties.pageSetUpPr = None
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
