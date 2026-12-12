"""One validator for every rupee amount typed into a payment form.

Before this, each payment handler parsed the amount its own way (a bare ``except:``, no check for two decimals, ``NaN`` and
``Infinity`` getting as far as a comparison). They now share this, so a receipt, an owner's Pay Dues report, a bill-group
payment and a selective payment all accept and refuse the same things with the same messages.

    amount, error = validate_amount(form_value)          # (Decimal, None) or (None, "message")
    amount = parse_amount(form_value, max_amount=...)    # raises MoneyInputError(message)
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

# receipts.amount is NUMERIC(10,2)
MAX_AMOUNT = Decimal("99999999.99")
_CENT = Decimal("0.01")


class MoneyInputError(ValueError):
    """The amount is not acceptable; ``str(error)`` is the message to show the person."""


def parse_amount(value, *, max_amount=None, allow_zero=False) -> Decimal:
    if value is None or isinstance(value, bool):
        raise MoneyInputError("Amount is required")
    if isinstance(value, str):
        value = value.replace(",", "").replace("₹", "").strip()
        if not value:
            raise MoneyInputError("Amount is required")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise MoneyInputError("Invalid amount") from None
    if not amount.is_finite():
        raise MoneyInputError("Invalid amount")
    if amount < 0 or (amount == 0 and not allow_zero):
        raise MoneyInputError("Amount must be > 0" if not allow_zero else "Amount cannot be negative")
    if amount > MAX_AMOUNT:          # before quantize: an exponent like 1e999999 would overflow it
        raise MoneyInputError(f"Amount cannot exceed ₹{MAX_AMOUNT:,.2f}")
    try:
        has_extra_decimals = amount != amount.quantize(_CENT)
    except InvalidOperation:
        raise MoneyInputError("Invalid amount") from None
    if has_extra_decimals:
        raise MoneyInputError("Amount can have at most 2 decimal places")
    if max_amount is not None and amount > Decimal(str(max_amount)):
        raise MoneyInputError(f"Amount exceeds the limit of ₹{Decimal(str(max_amount)):,.2f}")
    return amount


def validate_amount(value, *, max_amount=None, allow_zero=False):
    """``(amount, None)`` when acceptable, ``(None, message)`` when not: the shape the save handlers return."""
    try:
        return parse_amount(value, max_amount=max_amount, allow_zero=allow_zero), None
    except MoneyInputError as exc:
        return None, str(exc)
