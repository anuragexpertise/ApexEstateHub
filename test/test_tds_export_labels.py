# test/test_tds_export_labels.py
"""ENIP P1-1.5: the 26Q export carries BOTH section labels — the 1961 section
and the Income-tax Act 2025 (s.393) cross-reference (section_2025 from
fn_tds_summary_fy). Hermetic: builds workbooks from synthetic rows, no DB."""
from __future__ import annotations

from openpyxl import Workbook

from database.tds_export import _write_deduction_sheet, _write_summary_sheet


def _row(**over):
    row = {
        "vendor_name": "Vendor A",
        "vendor_pan": "ABCDE1234F",
        "tds_section": "194H",
        "section_2025": "Sec 201(1)",
        "gross_amount_paid": 1000,
        "tds_deducted": 100,
        "net_paid": 900,
        "payment_date": "2026-08-15",
        "no_pan": False,
    }
    row.update(over)
    return row


def _headers(ws, ncols):
    return [ws.cell(row=2, column=c).value for c in range(1, ncols + 1)]


def test_deduction_sheet_has_both_section_labels():
    ws = Workbook().active
    _write_deduction_sheet(ws, [_row()], 2026, 2)
    headers = _headers(ws, 9)
    assert "TDS Section" in headers
    assert "TDS Section (Act 2025)" in headers
    col = headers.index("TDS Section (Act 2025)") + 1
    assert ws.cell(row=3, column=col).value == "Sec 201(1)"


def test_summary_sheet_has_both_section_labels():
    ws = Workbook().active
    _write_summary_sheet(ws, [_row()], 2026, 2)
    headers = _headers(ws, 10)
    assert "TDS Section" in headers
    assert "Section (Act 2025)" in headers
    col = headers.index("Section (Act 2025)") + 1
    assert ws.cell(row=3, column=col).value == "Sec 201(1)"


def test_blank_when_no_2025_row_mapped():
    # A section with no IT2025 twin (e.g. 194C multi-discriminator, or a pre-2026 date)
    # leaves the new column blank rather than writing "None".
    ws = Workbook().active
    _write_deduction_sheet(ws, [_row(section_2025=None)], 2026, 2)
    headers = _headers(ws, 9)
    col = headers.index("TDS Section (Act 2025)") + 1
    assert ws.cell(row=3, column=col).value == ""