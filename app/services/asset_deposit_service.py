"""Validated, society-scoped purchase and disposal of assets and deposits.

Every function here takes the society id and the acting user id FROM THE SERVER SESSION (the caller stamps them; they are
never read from form data) and returns ``(ok, message, id)`` like the other ``_save_*`` handlers.

What this layer adds on top of the SQL functions (``fn_buy_asset``, ``fn_dispose_asset``, ``fn_buy_deposit``,
``fn_dispose_deposit``, ``fn_reverse_*``) -- which also enforce the same rules, because the database is the last line of
defence:

* the asset / deposit id sent by the browser is checked to belong to ``sid`` BEFORE anything is written (the id comes from
  a hidden form field and the merged ``prefill``, both client-controlled);
* money, dates and the payment mode are parsed strictly: a bad TDS amount is an error, never silently zero;
* the society id is passed to the SQL function too, so a mismatch is "not found" even if this layer is bypassed;
* the purchase is ONE statement (``fn_buy_asset`` takes ITC and the depreciation-rate override), not a call followed by an
  ``UPDATE`` that could half-succeed or overwrite what the function computed.
"""
from __future__ import annotations

from datetime import date as _date
from decimal import Decimal

from database.money import D, money

# A DISPOSAL writes a receipt, which accepts these. 'journal' (no cash/bank leg) and 'crypto' are not settlement modes.
SETTLEMENT_MODES = frozenset({"cash", "cheque", "upi", "card", "bank", "neft", "rtgs", "imp"})
# A PURCHASE writes an expense, whose mode check is narrower (no neft / rtgs / imp: those are "bank" there).
PURCHASE_MODES = frozenset({"cash", "cheque", "upi", "card", "bank"})
# An FD, bond or fund unit is bought and redeemed through a bank account, never in cash.
BANK_ONLY_MODES = SETTLEMENT_MODES - {"cash"}
BANK_ONLY_PURCHASE_MODES = PURCHASE_MODES - {"cash"}

Result = tuple  # (ok: bool, message: str, id: int | None)


# ── parsing ───────────────────────────────────────────────────────────────────────────────────────────────────
def _fail(msg: str) -> Result:
    return False, msg, None


def _int(value, label: str):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(f"Invalid {label}") from None


def _amount(value, label: str, *, allow_zero: bool = False, required: bool = True) -> Decimal:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValueError(f"{label} is required")
        return Decimal("0.00")
    try:
        amt = money(value)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid {label}") from None
    if amt < 0 or (amt == 0 and not allow_zero):
        raise ValueError(f"{label} must be {'0 or more' if allow_zero else 'greater than 0'}")
    return amt


def _day(value, label: str, *, default_today: bool = True, required: bool = True):
    """An ISO yyyy-mm-dd date (the form handler normalises dd/mm/yyyy before it gets here) or a date object."""
    if value in (None, ""):
        if default_today:
            return _date.today()
        if required:
            raise ValueError(f"{label} is required")
        return None
    if isinstance(value, _date):
        return value
    try:
        return _date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        raise ValueError(f"Invalid {label} (use YYYY-MM-DD)") from None


def _mode(value, allowed=SETTLEMENT_MODES, default="bank") -> str:
    mode = str(value or default).strip().lower()
    if mode not in allowed:
        raise ValueError(f"Payment mode '{mode}' is not allowed here (use one of: {', '.join(sorted(allowed))})")
    return mode


def _reference(d: dict) -> str:
    """Cheque / transaction reference folded into the particulars, as the disposal form always did."""
    bits = []
    if d.get("cheque_no"):
        bits.append(f"Cheque #{str(d['cheque_no']).strip()[:30]}")
    if d.get("transaction_id"):
        bits.append(f"Txn {str(d['transaction_id']).strip()[:40]}")
    return " / ".join(bits)


def _particulars(d: dict, default: str = "") -> str:
    text = (d.get("particulars") or default or "").strip()[:300]
    ref = _reference(d)
    return f"{text} — {ref}" if (text and ref) else (text or ref)


def _clean(e: Exception) -> str:
    """The message of a database error without the driver noise (CONTEXT / PL/pgSQL line)."""
    msg = str(e).split("\nCONTEXT:")[0].strip()
    return msg.removeprefix("ERROR:").strip() or "The operation could not be completed."


def _owned(db, table: str, row_id: int, sid) -> bool:
    """True only when the row exists AND belongs to society ``sid``. ``table`` is one of two fixed names."""
    assert table in ("assets", "deposits")
    row = db._execute(f"SELECT 1 AS ok FROM {table} WHERE id=%s AND society_id=%s", (row_id, sid), fetch_one=True)
    return bool(row)


def _need_session(sid, user_id) -> Result | None:
    if sid in (None, "") or user_id in (None, ""):
        return _fail("Your session has no society or user: please sign in again.")
    return None


# ── 1. buy an asset ───────────────────────────────────────────────────────────────────────────────────────────
def buy_asset(db, sid, user_id, d: dict) -> Result:
    if (bad := _need_session(sid, user_id)):
        return bad
    name = (d.get("asset_name") or "").strip()
    if not name:
        return _fail("Asset name is required")
    try:
        value = _amount(d.get("purchase_value"), "Purchase value")
        acc_id = _int(d.get("acc_id"), "account") if d.get("acc_id") not in (None, "") else None
        if acc_id is None:
            return _fail("Asset account is required — select from Movable/Immovable Assets")
        bought = _day(d.get("purchase_date"), "purchase date")
        installed = _day(d.get("installation_date"), "installation date", default_today=False, required=False)
        itc = _amount(d.get("itc_claimed"), "ITC claimed", allow_zero=True, required=False)
        if itc > value:
            return _fail("ITC claimed cannot exceed the purchase value")
        rate = None
        if d.get("depreciation_rate") not in (None, ""):
            rate = D(d["depreciation_rate"])
            if rate < 0 or rate > 100:
                return _fail("Depreciation rate must be between 0 and 100")
        mode = _mode(d.get("mode"), PURCHASE_MODES, default="cash")
    except ValueError as e:
        return _fail(str(e))

    try:
        r = db._execute(
            "SELECT * FROM fn_buy_asset(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (sid, d.get("company_name"), name, d.get("asset_sno") or d.get("asset_SNo"), value, acc_id, bought,
             installed, mode, user_id, _particulars(d, f"Asset Purchase — {name}"), itc, rate),
            fetch_one=True,
        )
    except Exception as e:  # noqa: BLE001
        return False, _clean(e), None
    asset_id = (r or {}).get("asset_id")
    expense_id = (r or {}).get("expense_id")
    msg = f"Asset '{name}' purchased (₹{value:,.2f})" + (f" [[expense:{expense_id}]]" if expense_id else "")
    return True, msg, asset_id


# ── 2. dispose an asset ───────────────────────────────────────────────────────────────────────────────────────
def dispose_asset(db, sid, user_id, d: dict) -> Result:
    if (bad := _need_session(sid, user_id)):
        return bad
    try:
        asset_id = _int(d.get("asset_id") or d.get("id"), "asset ID")
        sale = _amount(d.get("sale_value") or d.get("amount"), "Sale value")
        tds = _amount(d.get("tds_amount"), "TDS amount", allow_zero=True, required=False)
        if tds >= sale:
            return _fail("TDS amount must be less than the sale value")
        sale_date = _day(d.get("sale_date"), "sale date")
        mode = _mode(d.get("mode"), default="cash")
        acc_id = _int(d.get("acc_id"), "account") if d.get("acc_id") not in (None, "") else None
    except ValueError as e:
        return _fail(str(e))

    # The id came from the browser: prove it is this society's before touching it.
    if not _owned(db, "assets", asset_id, sid):
        return _fail("Asset not found")

    try:
        r = db._execute(
            "SELECT * FROM fn_dispose_asset(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (asset_id, sale, mode, user_id, sale_date, _particulars(d), acc_id, tds, sid),
            fetch_one=True,
        )
    except Exception as e:  # noqa: BLE001
        return False, _clean(e), None
    receipt_id = (r or {}).get("receipt_id")
    return True, f"Asset disposed — receipt #{receipt_id} [[receipt:{receipt_id}]]", receipt_id


# ── 3. create a deposit ───────────────────────────────────────────────────────────────────────────────────────
def buy_deposit(db, sid, user_id, d: dict) -> Result:
    if (bad := _need_session(sid, user_id)):
        return bad
    name = (d.get("deposit_name") or "").strip()
    if not name:
        return _fail("Deposit name is required")
    try:
        value = _amount(d.get("purchase_value"), "Purchase value")
        if d.get("acc_id") in (None, ""):
            return _fail("Investment account is required")
        acc_id = _int(d.get("acc_id"), "account")
        bought = _day(d.get("purchase_date"), "purchase date")
        matures = _day(d.get("maturity_date"), "maturity date", default_today=False, required=False)
        if matures and matures < bought:
            return _fail("Maturity date cannot be before the purchase date")
        rate = None
        if d.get("interest_rate") not in (None, ""):
            rate = D(d["interest_rate"])
            if rate < 0 or rate > 100:
                return _fail("Interest rate must be between 0 and 100")
        mode = _mode(d.get("mode"), BANK_ONLY_PURCHASE_MODES, default="bank")
    except ValueError as e:
        return _fail(str(e))

    try:
        r = db._execute(
            "SELECT * FROM fn_buy_deposit(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (sid, name, (d.get("isin") or "").strip() or None, value, acc_id, bought, mode, user_id,
             _particulars(d, f"Deposit Purchase — {name}"), d.get("institution_type") or None, matures, rate),
            fetch_one=True,
        )
    except Exception as e:  # noqa: BLE001
        return False, _clean(e), None
    deposit_id = (r or {}).get("deposit_id")
    expense_id = (r or {}).get("expense_id")
    msg = f"Deposit '{name}' recorded (₹{value:,.2f})" + (f" [[expense:{expense_id}]]" if expense_id else "")
    return True, msg, deposit_id


# ── 4. dispose a deposit ──────────────────────────────────────────────────────────────────────────────────────
def dispose_deposit(db, sid, user_id, d: dict) -> Result:
    if (bad := _need_session(sid, user_id)):
        return bad
    try:
        deposit_id = _int(d.get("deposit_id") or d.get("id"), "deposit ID")
        sale = _amount(d.get("sale_value") or d.get("amount"), "Proceeds")
        tds = _amount(d.get("tds_amount"), "TDS amount", allow_zero=True, required=False)
        if tds >= sale:
            return _fail("TDS amount must be less than the proceeds")
        sale_date = _day(d.get("sale_date"), "sale / maturity date")
        mode = _mode(d.get("mode"), BANK_ONLY_MODES, default="bank")
        acc_id = _int(d.get("acc_id"), "account") if d.get("acc_id") not in (None, "") else None
        income_acc = _int(d.get("income_acc_id"), "income account") if d.get("income_acc_id") not in (None, "") else None
    except ValueError as e:
        return _fail(str(e))

    if not _owned(db, "deposits", deposit_id, sid):
        return _fail("Deposit not found")

    try:
        r = db._execute(
            "SELECT * FROM fn_dispose_deposit(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (deposit_id, sale, mode, user_id, sale_date, _particulars(d), acc_id, tds, sid, income_acc),
            fetch_one=True,
        )
    except Exception as e:  # noqa: BLE001
        return False, _clean(e), None
    receipt_id = (r or {}).get("receipt_id")
    return True, f"Deposit disposed — receipt #{receipt_id} [[receipt:{receipt_id}]]", receipt_id


# ── undo ──────────────────────────────────────────────────────────────────────────────────────────────────────
def reverse_disposal(db, sid, user_id, kind: str, row_id, reason: str) -> Result:
    """Reverse a mistaken disposal of an ``asset`` or a ``deposit`` and re-open it."""
    if (bad := _need_session(sid, user_id)):
        return bad
    if kind not in ("asset", "deposit"):
        return _fail("Unknown disposal type")
    reason = (reason or "").strip()
    if not reason:
        return _fail("A reason is required to reverse a disposal")
    try:
        row_id = _int(row_id, f"{kind} ID")
    except ValueError as e:
        return _fail(str(e))
    if not _owned(db, f"{kind}s", row_id, sid):
        return _fail(f"{kind.title()} not found")
    try:
        db._execute(f"SELECT fn_reverse_{kind}_disposal(%s,%s,%s,%s) AS journal_id",
                    (row_id, sid, user_id, reason[:300]), fetch_one=True)
    except Exception as e:  # noqa: BLE001
        return False, _clean(e), None
    return True, f"{kind.title()} disposal reversed and the {kind} re-opened", row_id
