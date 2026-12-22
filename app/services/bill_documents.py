"""Maintenance invoice and consolidated demand letter (printable / PDF / e-mail via document_spec).

Two documents, both read-only views of the receivables ledger (nothing is written):

* invoice  - ONE bill group (apartment + month): bill no ``#<id>-<YYYYMM>-<Flat>``, period, bill date, due date, flat,
             owner, society GSTIN, lines, GST, interest, previous arrears and the total payable.
* demand   - every open bill of one flat in one table, with the payment notice.

Amounts are Decimal until they are formatted. "Outstanding" is amount - paid_amount (amount already contains the
accrued interest), the same figure the Pending Dues card shows.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.services import document_spec as ds

_OPEN = "r.status NOT IN ('cancelled','rejected','credit','paid') AND r.amount > COALESCE(r.paid_amount,0)"
DEFAULT_PAY_WITHIN_DAYS = 7


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


def _inr(v) -> str:
    return f"\u20b9{_d(v):,.2f}"


def _fmt(d) -> str:
    return d.strftime("%d %b %Y") if hasattr(d, "strftime") else (str(d) if d else "-")


def _per(d) -> str:
    return d.strftime("%b %Y") if hasattr(d, "strftime") else "-"


def bill_number(first_id, period, flat) -> str:
    """The bill id the secretary asked for: #<id>-<YYYYMM>-<FlatNo>."""
    ym = period.strftime("%Y%m") if hasattr(period, "strftime") else "000000"
    return f"#{first_id}-{ym}-{flat}"


def _apartment(db, society_id, apartment_id) -> dict:
    return db._execute("SELECT id, flat_number, owner_name FROM apartments WHERE id=%s AND society_id=%s",
                       (apartment_id, society_id), fetch_one=True) or {}


def _society(db, society_id) -> dict:
    return db._execute("SELECT id, name, address, gstin, registration_number FROM societies WHERE id=%s",
                       (society_id,), fetch_one=True) or {}


def _owner_email(db, society_id, apartment_id) -> str:
    try:
        row = db._execute("SELECT email FROM users WHERE society_id=%s AND role='apartment' AND linked_id=%s "
                          "AND active AND email IS NOT NULL ORDER BY id LIMIT 1",
                          (society_id, apartment_id), fetch_one=True)
        return (row or {}).get("email") or ""
    except Exception:  # noqa: BLE001
        return ""


def bill_apartment_id(db, society_id, receivable_id):
    """Apartment a bill row belongs to (None when it is not an apartment bill) - used by the access guard."""
    row = db._execute("SELECT entity_id FROM receivables WHERE id=%s AND society_id=%s AND role='apartment'",
                      (int(receivable_id), society_id), fetch_one=True)
    return (row or {}).get("entity_id")


def load_invoice(db, society_id, receivable_id) -> dict | None:
    row = db._execute("SELECT * FROM receivables WHERE id=%s AND society_id=%s AND role='apartment'",
                      (int(receivable_id), society_id), fetch_one=True)
    if not row:
        return None
    if row.get("bill_group_id"):
        lines = db._execute("SELECT * FROM receivables WHERE society_id=%s AND role='apartment' AND bill_group_id=%s "
                            "AND status NOT IN ('cancelled','rejected') ORDER BY id",
                            (society_id, row["bill_group_id"]), fetch_all=True) or []
    else:
        lines = [row]
    if not lines:
        return None
    apt = _apartment(db, society_id, row["entity_id"])
    flat = apt.get("flat_number") or str(row["entity_id"])
    period = min((l["period_month"] for l in lines if l.get("period_month")), default=row.get("period_month"))
    first_id = min(l["id"] for l in lines)

    gst = sum((_d(l["base_amount"]) for l in lines
               if str(l.get("description") or "").upper().startswith(("CGST", "SGST", "IGST"))), Decimal(0))
    interest = sum((_d(l.get("interest_amount")) for l in lines), Decimal(0))
    total = sum((_d(l["amount"]) for l in lines), Decimal(0))          # base + GST + interest
    paid = sum((_d(l.get("paid_amount")) for l in lines), Decimal(0))
    this_due = max(total - paid, Decimal(0))

    prev = db._execute(
        f"SELECT r.id, r.description, r.period_month, r.amount, COALESCE(r.paid_amount,0) AS paid_amount "
        f"FROM receivables r WHERE r.society_id=%s AND r.role='apartment' AND r.entity_id=%s AND {_OPEN} "
        f"AND r.id <> ALL(%s) AND (r.bill_group_id IS DISTINCT FROM %s) "
        f"AND r.period_month < %s ORDER BY r.period_month, r.id",
        (society_id, row["entity_id"], [l["id"] for l in lines], row.get("bill_group_id"), period),
        fetch_all=True) or []
    prev_arrears = sum((max(_d(p["amount"]) - _d(p["paid_amount"]), Decimal(0)) for p in prev), Decimal(0))

    return {
        "society": _society(db, society_id), "apartment": apt, "flat": flat, "owner": apt.get("owner_name") or "-",
        "owner_email": _owner_email(db, society_id, row["entity_id"]),
        "bill_no": bill_number(first_id, period, flat), "period": period,
        "bill_date": min((l["created_at"] for l in lines if l.get("created_at")), default=None),
        "due_date": max((l["due_date"] for l in lines if l.get("due_date")), default=None),
        "lines": [{"description": l.get("description") or "-", "amount": _d(l.get("base_amount") or l["amount"])}
                  for l in lines if _d(l.get("base_amount") or l["amount"]) != 0],
        "gst": gst, "interest": interest, "bill_total": total, "paid": paid, "this_due": this_due,
        "prev_arrears": prev_arrears, "prev_count": len(prev), "total_payable": this_due + prev_arrears,
    }


def invoice_spec(inv: dict, letterhead: dict, gst_authority: str = "") -> dict:
    soc = inv["society"]
    rows = [("Bill No", inv["bill_no"]), ("Bill Period", _per(inv["period"])), ("Bill Date", _fmt(inv["bill_date"])),
            ("Due Date", _fmt(inv["due_date"])), ("Flat No", inv["flat"]), ("Owner", inv["owner"])]
    if soc.get("gstin"):
        rows.append(("Society GSTIN", soc["gstin"]))
    body = [[l["description"], _inr(l["amount"])] for l in inv["lines"]]
    body.append([ds.cell("Interest on delayed payment", b=False), ds.cell(_inr(inv["interest"]), "right")]) \
        if inv["interest"] else None
    body = [[ds.cell(r[0]) if not isinstance(r[0], dict) else r[0], ds.cell(r[1], "right") if not isinstance(r[1], dict) else r[1]]
            for r in body if r]
    body.append([ds.cell("Bill amount (incl. GST " + _inr(inv["gst"]) + ")", b=True),
                 ds.cell(_inr(inv["bill_total"]), "right", b=True)])
    if inv["paid"]:
        body.append([ds.cell("Less: paid"), ds.cell("-" + _inr(inv["paid"]), "right")])
    body.append([ds.cell("Previous arrears" + (f" ({inv['prev_count']} bill(s))" if inv["prev_count"] else "")),
                 ds.cell(_inr(inv["prev_arrears"]), "right")])
    body.append([ds.cell("TOTAL PAYABLE", b=True), ds.cell(_inr(inv["total_payable"]), "right", b=True)])

    blocks = [ds.heading(f"Maintenance Invoice {inv['bill_no']}"), ds.rows(rows),
              ds.table(["Particulars", ds.cell("Amount", "right")], body)]
    if gst_authority:
        blocks.append(ds.note("GST exemption authority: " + gst_authority, tone="muted"))
    blocks.append(ds.note("Please pay on or before the due date. Interest accrues on delayed payment as per the "
                          "society's bye-laws.", tone="muted"))
    name = soc.get("name") or ""
    return ds.new_spec(
        kind="invoice", title=f"Invoice {inv['bill_no']}",
        filename=f"Invoice_{inv['bill_no'].lstrip('#')}", society_id=soc.get("id"),
        letterhead=dict(letterhead, society_name=name, society_address=soc.get("address") or ""),
        blocks=blocks, email_to=inv.get("owner_email", ""), subject=f"Maintenance invoice {inv['bill_no']} - {name}",
        email_body=f"Dear {inv['owner']},\n\nPlease find attached the maintenance invoice {inv['bill_no']} for "
                   f"{_per(inv['period'])}. Total payable: {_inr(inv['total_payable'])}.\n\n{name}")


def load_demand(db, society_id, apartment_id) -> dict | None:
    apt = _apartment(db, society_id, apartment_id)
    if not apt:
        return None
    bills = db._execute(
        f"SELECT r.id, r.description, r.period_month, r.due_date, r.amount, "
        f"COALESCE(r.interest_amount,0) AS interest_amount, COALESCE(r.paid_amount,0) AS paid_amount, "
        f"r.bill_group_id FROM receivables r WHERE r.society_id=%s AND r.role='apartment' AND r.entity_id=%s "
        f"AND {_OPEN} ORDER BY r.period_month, r.id", (society_id, apartment_id), fetch_all=True) or []
    # one row per bill group (a bill is several lines); ungrouped rows (opening dues) stand alone
    groups: dict = {}
    for b in bills:
        key = str(b["bill_group_id"]) if b.get("bill_group_id") else f"row{b['id']}"
        g = groups.setdefault(key, {"first_id": b["id"], "period": b["period_month"], "due": b["due_date"],
                                    "desc": b["description"], "amount": Decimal(0), "interest": Decimal(0),
                                    "paid": Decimal(0), "grouped": bool(b.get("bill_group_id"))})
        g["first_id"] = min(g["first_id"], b["id"])
        g["amount"] += _d(b["amount"])
        g["interest"] += _d(b["interest_amount"])
        g["paid"] += _d(b["paid_amount"])
    flat = apt.get("flat_number") or str(apartment_id)
    items = []
    for g in sorted(groups.values(), key=lambda x: (x["period"] or date.min, x["first_id"])):
        g["bill_no"] = bill_number(g["first_id"], g["period"], flat) if g["grouped"] else (g["desc"] or "Opening dues")
        g["outstanding"] = max(g["amount"] - g["paid"], Decimal(0))
        items.append(g)
    return {"society": _society(db, society_id), "apartment": apt, "flat": flat, "owner": apt.get("owner_name") or "-",
            "owner_email": _owner_email(db, society_id, apartment_id), "items": items,
            "total_interest": sum((i["interest"] for i in items), Decimal(0)),
            "total_outstanding": sum((i["outstanding"] for i in items), Decimal(0))}


def demand_spec(dem: dict, letterhead: dict, on: date, pay_within_days: int = DEFAULT_PAY_WITHIN_DAYS) -> dict:
    soc = dem["society"]
    name = soc.get("name") or "the Society"
    body = [[i["bill_no"], _per(i["period"]) if i["grouped"] else "-", _fmt(i["due"]),
             ds.cell(_inr(i["amount"] - i["interest"]), "right"), ds.cell(_inr(i["interest"]), "right"),
             ds.cell(_inr(i["paid"]), "right"), ds.cell(_inr(i["outstanding"]), "right")] for i in dem["items"]]
    body.append([ds.cell("TOTAL", b=True), "", "", "", ds.cell(_inr(dem["total_interest"]), "right", b=True), "",
                 ds.cell(_inr(dem["total_outstanding"]), "right", b=True)])
    head = [("Date", _fmt(on)), ("To", f"{dem['owner']}, Flat {dem['flat']}")]
    if soc.get("gstin"):
        head.append(("Society GSTIN", soc["gstin"]))
    notice = (
        f"Our records show the maintenance dues above are outstanding against your flat. You are requested to pay "
        f"{_inr(dem['total_outstanding'])} within {pay_within_days} days of this letter.\n\n"
        "It is the responsibility of every owner to pay maintenance and other charges on or before the due date. "
        "Interest is charged on delayed payments as per the bye-laws.\n\n"
        "If the dues remain unpaid, the society may take the action the UP Apartment Owners Act 2010, the bye-laws "
        "and the General Body's resolutions allow. That may include withholding voting rights and, after the notice "
        "and approvals the law prescribes, discontinuing facilities or services. Any inconvenience that follows from "
        "non-payment is the owner's responsibility, and the society and its management will not be liable for the "
        "consequences.\n\n"
        "If you have already paid, please share the payment details so that our records can be corrected.")
    blocks = [ds.heading("Demand Notice - Maintenance Dues"), ds.rows(head),
              ds.table(["Bill No", "Period", "Due Date", ds.cell("Amount", "right"), ds.cell("Interest", "right"),
                        ds.cell("Paid", "right"), ds.cell("Outstanding", "right")], body),
              ds.text(notice)]
    return ds.new_spec(
        kind="demand", title=f"Demand Notice - Flat {dem['flat']}", filename=f"Demand_Notice_{dem['flat']}",
        society_id=soc.get("id"), orientation="landscape",
        letterhead=dict(letterhead, society_name=name, society_address=soc.get("address") or ""), blocks=blocks,
        email_to=dem.get("owner_email", ""), subject=f"Demand notice for Flat {dem['flat']} - {name}",
        email_body=f"Dear {dem['owner']},\n\nPlease find attached the demand notice for outstanding maintenance dues "
                   f"of {_inr(dem['total_outstanding'])}.\n\n{name}")
