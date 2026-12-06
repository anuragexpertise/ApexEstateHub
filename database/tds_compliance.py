# database/tds_compliance.py
"""
Indian CHS/RWA TDS compliance helpers (Phase 4 / 4d / 5).

These are thin wrappers over the matching SQL functions in estatehub.sql
(fn_compute_tds_pct, fn_vendor_tds_cumulative_fy, fn_tds_section_rate,
fn_is_capital_account, fn_tds_summary_fy). They are the single choke point
the expense-form autofill callback, the expense-save handler, and the 26Q
export all call through, so the "does TDS apply, at what rate, on what
basis" logic lives in exactly one place and is unit-testable without a live
PG16 instance (the FakeDB in test/fake_db.py mirrors these functions).

All functions are read-only except where noted; none of them post ledger
rows.
"""
from __future__ import annotations
from database.money import D

import logging
from typing import Any

log = logging.getLogger(__name__)

# compliance_flags.rule_code raised when fn_compute_tds_pct finds no rate row for a bill's section.
RULE_SECTION_NOT_CONFIGURED = "TDS_SECTION_NOT_CONFIGURED"


def section_not_configured_message(section: str | None, discriminator: str | None = None, as_of=None) -> str:
    """The wording shown on the expense form and stored on the compliance flag when no rate row matched."""
    label = f"{section} ({discriminator})" if discriminator else str(section)
    when = f" on {as_of}" if as_of else ""
    return (f"No TDS rate is configured for section {label}{when}, so no TDS could be worked out for this bill. "
            f"Ask the CA to add the rate under Settings > TDS & GST Rates.")


def flag_unconfigured_section(db, society_id: int, expense_id: int | None, section: str | None,
                              discriminator: str | None = None, as_of=None) -> bool:
    """Record a compliance flag for a saved expense whose TDS section has no rate row, so the gap is never silent.

    fn_compute_tds_pct is STABLE and cannot write, hence this caller-side flag. One flag per expense (the table's
    unique key makes a repeat a no-op). Best effort: a failure here is logged and must never lose the expense.
    Returns True when the insert was issued.
    """
    if not society_id or not expense_id or not section:
        return False
    try:
        db._execute(
            "INSERT INTO compliance_flags (society_id, rule_code, source_table, source_id, detail) "
            "VALUES (%s, %s, 'expenses', %s, %s) "
            "ON CONFLICT (source_table, source_id, rule_code) DO NOTHING",
            (society_id, RULE_SECTION_NOT_CONFIGURED, expense_id,
             section_not_configured_message(section, discriminator, as_of)),
        )
        return True
    except Exception:       # noqa: BLE001 - a flag that cannot be written must not block the expense
        log.warning("could not record %s flag for expense %s", RULE_SECTION_NOT_CONFIGURED, expense_id, exc_info=True)
        return False


def _fy_from_date(d) -> str:
    """FY START year for a date (e.g. 2026-05-01 -> '2026', 2027-01-15 -> '2026')."""
    if hasattr(d, "year"):
        yr, mo = d.year, d.month
    else:
        s = str(d)
        yr = int(s[:4])
        mo = int(s[5:7]) if len(s) > 6 else 1
    return str(yr if mo >= 4 else yr - 1)


def _discriminator_from_vendor(payee_type: str | None, section: str) -> str | None:
    """
    Map vendor payee_type + section to the tds_section_rates.discriminator value.

    Legal distinctions per section:
      194C: Individual/HUF (1%) vs Others: company/firm/llp (2%)
      194D: Individual/HUF (5% -> 2% from FY26) vs Company (10%)
      194-I: Land/Building/Furniture (10%) vs Plant/Machinery (2%)
      194J: Technical fees (2%) vs Professional fees (10%)

    For 194-I and 194J the discriminator is about the NATURE OF PAYMENT,
    not the payee type. These need to be passed explicitly from the form.
    """
    if not payee_type:
        return None

    pt = payee_type.lower()
    if section == '194C':
        if pt in ('individual', 'huf'):
            return 'ind_huf'
        return 'other'
    elif section == '194D':
        if pt in ('individual', 'huf'):
            return 'ind_huf'
        if pt == 'company':
            return 'company'
        return 'other'
    # 194-I and 194J discriminators are payment-nature based, not payee-type based.
    # They must be supplied explicitly by the caller (from form field).
    return None


def get_section_rate(db, society_id: int, section: str, discriminator: str | None = None, as_of=None, act_version: str | None = None) -> dict | None:
    """Resolve the active CBDT rate row for a TDS section, or None if the
    section isn't configured for this society. Returns
    {rate, rate_no_pan, single_bill_threshold, annual_aggregate_threshold}."""
    if not section:
        return None
    row = db._execute(
        "SELECT * FROM fn_tds_section_rate(%s,%s,%s,%s,%s)",
        (society_id, section, discriminator, as_of, act_version), fetch_one=True,
    )
    if not row or row.get("rate") is None:
        return None
    return row


def vendor_cumulative_tds(
    db, society_id: int, vendor_id: int, section: str, fy: str,
    exclude_expense_id: int | None = None,
) -> float:
    """Sum of confirmed, TDS-deducted expense amounts for one vendor/section
    within FY `fy` (start-year string), excluding `exclude_expense_id`."""
    if not vendor_id or not section:
        return D(0)
    row = db._execute(
        "SELECT fn_vendor_tds_cumulative_fy(%s,%s,%s,%s,%s) AS cum",
        (society_id, vendor_id, section, fy, exclude_expense_id), fetch_one=True,
    )
    return D((row or {}).get("cum", 0) or 0)


def compute_tds_pct(
    db, society_id: int, vendor_id: int | None, section: str | None, discriminator: str | None, fy: str,
    amount: float, pan_captured: bool = True, as_of=None,
) -> dict:
    """Decide whether TDS applies to one bill and at what rate.

    `as_of` is the date that decides WHICH ACT governs (the earlier of credit
    and payment; the expense date is the usual stand-in). Payments on or after
    1-Apr-2026 are governed by the Income-tax Act 2025 (s.393). If it is None
    the database uses today's date — callers that know the bill date must pass
    it, or a back-dated bill entered after 1-Apr-2026 is priced under the wrong Act.

    Returns {tds_pct, applies, basis, act_version, section_2025} — mirrors
    fn_compute_tds_pct exactly. `basis` is one of: 'single-bill',
    'annual-aggregate', 'below-threshold', 'section-not-configured',
    'no-section-or-zero-amount'. TDS applies only where the amount EXCEEDS the
    threshold (s.393(1)(a)); 194-IA is the one inclusive row.
    """
    if not section or not amount:
        return {"tds_pct": D(0), "applies": False, "basis": "no-section-or-zero-amount",
                "act_version": None, "section_2025": None}
    row = db._execute(
        "SELECT * FROM fn_compute_tds_pct(%s,%s,%s,%s,%s,%s,%s,%s)",
        (society_id, vendor_id, section, discriminator, fy, amount, pan_captured, as_of),
        fetch_one=True,
    ) or {}
    return {
        "tds_pct": D(row.get("tds_pct", 0) or 0),
        "applies": bool(row.get("applies", False)),
        "basis": row.get("basis", "below-threshold"),
        "act_version": row.get("act_version"),
        "section_2025": row.get("section_2025"),
    }


def vendor_has_pan(db, vendor_id: int) -> bool:
    """True when the vendor has a non-empty PAN captured."""
    if not vendor_id:
        return False
    row = db._execute(
        "SELECT pan_number FROM vendors WHERE id=%s", (vendor_id,), fetch_one=True,
    )
    pan = (row or {}).get("pan_number")
    return bool(pan and str(pan).strip())


def no_pan_action(db, society_id: int) -> str:
    """'warn' or 'block' — what to do when a TDS-relevant vendor has no PAN.
    Defaults to 'warn' (recommended: don't block legitimate small-vendor
    payments — TDS is still deducted at the higher 206AA rate)."""
    row = db._execute(
        "SELECT tds_no_pan_action FROM society_compliance_settings WHERE society_id=%s",
        (society_id,), fetch_one=True,
    )
    return (row or {}).get("tds_no_pan_action") or "warn"


def is_capital_account(db, society_id: int, acc_id: int) -> bool:
    """True when acc_id sits on the Balance-Sheet branch (asset/liability)
    rather than the Income & Expenditure (P&L) branch → a capital expense."""
    if not acc_id:
        return False
    row = db._execute(
        "SELECT fn_is_capital_account(%s,%s) AS cap", (society_id, acc_id),
        fetch_one=True,
    )
    return bool((row or {}).get("cap", False))


def account_is_depreciable(db, society_id: int, acc_id: int) -> dict:
    """Return {is_capital, is_depreciable, depreciation_percent} for an
    account, so the expense form can prompt for a depreciation-rate
    confirmation (Phase 5.2) when a capital asset is being booked."""
    if not acc_id:
        return {"is_capital": False, "is_depreciable": False, "depreciation_percent": D(0)}
    row = db._execute(
        "SELECT depreciation_percent, is_depreciable FROM accounts WHERE id=%s AND society_id=%s",
        (acc_id, society_id), fetch_one=True,
    ) or {}
    return {
        "is_capital": is_capital_account(db, society_id, acc_id),
        "is_depreciable": bool(row.get("is_depreciable", False)),
        "depreciation_percent": D(row.get("depreciation_percent", 0) or 0),
    }


def suggest_expense_tax_fields(
    db, society_id: int, acc_id: int | None, vendor_id: int | None,
    amount: float, expense_date=None, exclude_expense_id: int | None = None,
    override_section: str | None = None,
    payment_nature: str | None = None,  # For 194-I (land_building/plant_machinery) and 194J (technical/professional)
) -> dict:
    """All-in-one helper for the expense form: given the chosen account,
    vendor, and amount, return the auto-suggested TDS %/section plus the
    capital/depreciation flags and any no-PAN warning.

    Returns:
        {
          "tds_pct": float,           # suggested % (0 if not applicable)
          "tds_section": str|None,    # inherited from the account
          "tds_applies": bool,
          "tds_basis": str,
          "tds_discriminator": str|None,
          "tds_config_warning": str|None, # set when basis is 'section-not-configured' (no rate row for the section)
          "tds_act_version": str|None,   # 'IT1961' / 'IT2025' — the Act the date falls under
          "tds_section_2025": str|None,  # e.g. 'Sec 393(1) Sl. 6(i) [D(a)]'
          "pan_captured": bool,
          "pan_action": "warn"|"block",
          "pan_warning": str|None,    # populated when TDS applies & no PAN
          "is_capital": bool,
          "is_depreciable": bool,
          "depreciation_percent": float,
        }
    """
    fy = _fy_from_date(expense_date) if expense_date else str(_fy_from_date(__import__("datetime").date.today()))

    if override_section is not None:
        section = override_section if override_section != "" else None
    else:
        # Inherit TDS section from the chosen account (Phase 1.3).
        section_row = db._execute(
            "SELECT tds_section FROM accounts WHERE id=%s AND society_id=%s",
            (acc_id, society_id), fetch_one=True,
        ) if acc_id else None
        section = (section_row or {}).get("tds_section") or None

    # Get vendor payee_type for discriminator (194C, 194D)
    vendor_payee_type = None
    if vendor_id:
        vendor_row = db._execute(
            "SELECT payee_type FROM vendors WHERE id=%s AND society_id=%s",
            (vendor_id, society_id), fetch_one=True,
        )
        vendor_payee_type = (vendor_row or {}).get("payee_type")

    # Determine discriminator
    discriminator = None
    if section and vendor_payee_type:
        discriminator = _discriminator_from_vendor(vendor_payee_type, section)
    # For 194-I and 194J, payment_nature must be passed explicitly
    if section in ('194-I', '194J') and payment_nature:
        discriminator = payment_nature

    pan_captured = vendor_has_pan(db, vendor_id) if vendor_id else False
    comp = compute_tds_pct(db, society_id, vendor_id, section, discriminator, fy, amount, pan_captured,
                           as_of=expense_date)

    # EXP-M4: with no payee there is no payee-type discriminator, so for a section whose rate rows are keyed by one
    # (194C, 194D, ...) the lookup finds nothing and used to be reported as "No TDS rate configured" - a false
    # configuration alarm and a compliance flag for the CA. Say what is really missing: the payee.
    if comp["basis"] == "section-not-configured" and discriminator is None and section:
        keyed = db._execute(
            "SELECT 1 AS ok FROM tds_section_rates WHERE society_id=%s AND section=%s AND discriminator IS NOT NULL LIMIT 1",
            (society_id, section), fetch_one=True)
        if keyed:
            comp = dict(comp, basis="payee-required")

    result = {
        "tds_pct": comp["tds_pct"],
        "tds_section": section,
        "tds_applies": comp["applies"],
        "tds_basis": comp["basis"],
        "tds_discriminator": discriminator,
        "tds_act_version": comp.get("act_version"),
        "tds_section_2025": comp.get("section_2025"),
        # Shown on the expense form when no rate row exists for the section (basis 'section-not-configured').
        "tds_config_warning": (section_not_configured_message(section, discriminator, expense_date)
                               if comp["basis"] == "section-not-configured" else
                               (f"TDS under section {section} depends on the payee type (individual / HUF or other). "
                                "Select the payee so the correct rate can be applied.")
                               if comp["basis"] == "payee-required" else None),
        "pan_captured": pan_captured,
        "pan_action": no_pan_action(db, society_id),
        "pan_warning": None,
        "is_capital": False,
        "is_depreciable": False,
        "depreciation_percent": D(0),
    }

    # No-PAN warning/block only matters when TDS actually applies.
    if comp["applies"] and not pan_captured:
        action = result["pan_action"]
        if comp.get("act_version") == "IT2025":
            rate_note = "Section 397(2) higher rate applies (no PAN on file)."
        else:
            rate_note = "Section 206AA higher rate applies (no PAN on file)."
        if action == "block":
            result["pan_warning"] = (
                f"BLOCKED: vendor has no PAN and society policy is 'block'. "
                f"Capture the vendor's PAN before recording this TDS-relevant payment. ({rate_note})"
            )
        else:
            result["pan_warning"] = (
                f"This vendor has no PAN on file — TDS will be deducted at the "
                f"higher no-PAN rate. ({rate_note})"
            )

    dep = account_is_depreciable(db, society_id, acc_id) if acc_id else {
        "is_capital": False, "is_depreciable": False, "depreciation_percent": D(0)}
    result["is_capital"] = dep["is_capital"]
    result["is_depreciable"] = dep["is_depreciable"]
    result["depreciation_percent"] = dep["depreciation_percent"]

    return result
