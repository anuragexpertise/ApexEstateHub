"""Journal register: every journal (mode 'journal') posted in a period, for the auditor. Read-only.

One block per journal: date, number, type, who prepared and who approved it (corrections), the reason, then each
line (account, flat, Dr, Cr). Nothing is written. The society always comes from the caller's server session.
"""
from __future__ import annotations

from decimal import Decimal
from io import BytesIO

MAX_JOURNALS = 5000

_TYPE_SQL = """CASE
    WHEN t.source_table = 'correcting_journals' AND cj.kind = 'advance_credit_drawdown' THEN 'Correction (advance credit)'
    WHEN t.source_table = 'correcting_journals' THEN 'Correction'
    WHEN t.source_table = 'receivables' AND t.acc_particulars ILIKE 'Advance credit applied%%' THEN 'Advance credit applied'
    WHEN t.source_table = 'receivables' THEN 'Bill accrual'
    ELSE COALESCE(NULLIF(t.source_table, ''), 'Other') END"""


def _db(db=None):
    if db is not None:
        return db
    from database.db_manager import db as _d
    return _d


def fetch(society_id: int, start, end, db=None, limit: int = MAX_JOURNALS) -> dict:
    """{"journals": [{journal_id, trx_date, type, particulars, prepared_by, approved_by, reference, lines:[...], dr, cr, balanced}],
        "truncated": bool, "dr": Decimal, "cr": Decimal}. Lines are the ledger rows; every status is shown so a reversed
    or unpaid line cannot be missed."""
    rows = _db(db)._execute(
        f"""SELECT t.id, t.journal_id, t.trx_date, t.entry_side, t.amount, t.status, t.acc_particulars, t.source_table,
                   {_TYPE_SQL} AS jtype, a.name AS account_name, ap.flat_number,
                   cj.reference, m.name AS prepared_by_name, c.name AS approved_by_name
              FROM transactions t
              LEFT JOIN accounts a ON a.id = t.acc_id AND a.society_id = t.society_id
              LEFT JOIN apartments ap ON ap.id = t.entity_id AND ap.society_id = t.society_id AND t.role = 'apartment'
              LEFT JOIN correcting_journals cj ON t.source_table = 'correcting_journals' AND cj.id = t.source_id AND cj.society_id = t.society_id
              LEFT JOIN users m ON m.id = cj.prepared_by
              LEFT JOIN users c ON c.id = cj.decided_by
             WHERE t.society_id = %s AND t.mode = 'journal' AND t.trx_date BETWEEN %s AND %s
             ORDER BY t.trx_date, t.journal_id, CASE t.entry_side WHEN 'Dr' THEN 0 ELSE 1 END, t.id""",
        (society_id, start, end), fetch_all=True) or []
    journals: dict = {}
    for r in rows:
        key = r["journal_id"] if r["journal_id"] is not None else f"row{r['id']}"
        j = journals.get(key)
        if j is None:
            if len(journals) >= limit:
                return _finish(journals, truncated=True)
            j = journals[key] = {"journal_id": r["journal_id"], "trx_date": r["trx_date"], "type": r["jtype"],
                                 "particulars": r["acc_particulars"], "prepared_by": r["prepared_by_name"],
                                 "approved_by": r["approved_by_name"], "reference": r["reference"], "lines": []}
        j["lines"].append({"account": r["account_name"] or "-", "flat": r["flat_number"], "side": r["entry_side"],
                           "amount": Decimal(str(r["amount"])), "status": r["status"]})
    return _finish(journals, truncated=False)


def _finish(journals: dict, truncated: bool) -> dict:
    out, dr, cr = [], Decimal(0), Decimal(0)
    for j in journals.values():
        j["dr"] = sum((l["amount"] for l in j["lines"] if l["side"] == "Dr"), Decimal(0))
        j["cr"] = sum((l["amount"] for l in j["lines"] if l["side"] == "Cr"), Decimal(0))
        j["balanced"] = j["dr"] == j["cr"]
        dr, cr = dr + j["dr"], cr + j["cr"]
        out.append(j)
    return {"journals": out, "truncated": truncated, "dr": dr, "cr": cr}


def summary(rep: dict) -> dict:
    by: dict = {}
    for j in rep["journals"]:
        s = by.setdefault(j["type"], {"count": 0, "amount": Decimal(0)})
        s["count"] += 1
        s["amount"] += j["dr"]
    return by


def to_xlsx(rep: dict, society_name: str, start, end) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Journal register"
    ws.append([f"{society_name} - Journal register"])
    ws.append([f"Journals posted from {start} to {end}. Read-only extract; every line is a ledger row."])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    head = ["Date", "Journal no", "Type", "Account", "Flat", "Debit", "Credit", "Status", "Particulars", "Prepared by", "Approved by", "Reference"]
    ws.append(head)
    fill = PatternFill("solid", fgColor="DDE6F3")
    for c in ws[4]:
        c.font, c.fill = Font(bold=True), fill
    for j in rep["journals"]:
        for i, l in enumerate(j["lines"]):
            first = i == 0
            ws.append([j["trx_date"] if first else None, j["journal_id"] if first else None, j["type"] if first else None, l["account"], l["flat"],
                       float(l["amount"]) if l["side"] == "Dr" else None, float(l["amount"]) if l["side"] == "Cr" else None, l["status"],
                       j["particulars"] if first else None, j["prepared_by"] if first else None, j["approved_by"] if first else None,
                       j["reference"] if first else None])
        if not j["balanced"]:
            ws.append([None, None, "NOT BALANCED", None, None, float(j["dr"]), float(j["cr"])])
    ws.append([])
    ws.append([None, None, "Total", None, None, float(rep["dr"]), float(rep["cr"])])
    ws.cell(ws.max_row, 3).font = Font(bold=True)
    if rep["truncated"]:
        ws.append([f"Only the first {MAX_JOURNALS} journals are listed; narrow the period for the rest."])
    for col, w in zip("ABCDEFGHIJKL", (12, 11, 26, 32, 9, 14, 14, 10, 60, 18, 18, 36)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=5):
        for c in row[5:7]:
            c.number_format = "#,##0.00"
        row[8].alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A5"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
