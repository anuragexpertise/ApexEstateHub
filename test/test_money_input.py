import importlib.util
from decimal import Decimal
from pathlib import Path

import pytest

# Loaded by path: other tests replace `app` in sys.modules with a stub at import time.
_spec = importlib.util.spec_from_file_location(
    "money_input_under_test", Path(__file__).resolve().parents[1] / "app" / "services" / "money_input.py")
mi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mi)


@pytest.mark.parametrize("raw,expected", [
    ("100", "100"), (100, "100"), ("1,50,000.50", "150000.50"), ("₹ 2,500", "2500"), (Decimal("0.01"), "0.01"),
    (12.5, "12.5"), (" 75 ", "75"),
])
def test_acceptable_amounts(raw, expected):
    assert mi.parse_amount(raw) == Decimal(expected)


@pytest.mark.parametrize("raw,message", [
    (None, "required"), ("", "required"), ("  ", "required"), (True, "required"),
    ("abc", "Invalid"), ("NaN", "Invalid"), ("Infinity", "Invalid"), ("-Infinity", "Invalid"), ("1e999999", "cannot exceed"),
    (0, "> 0"), ("-5", "> 0"), ("0.00", "> 0"),
    ("10.001", "2 decimal"), ("1e-3", "2 decimal"),
    ("100000000", "cannot exceed"),
])
def test_refused_amounts(raw, message):
    with pytest.raises(mi.MoneyInputError) as e:
        mi.parse_amount(raw)
    assert message in str(e.value)


def test_a_caller_limit_is_applied():
    assert mi.parse_amount("5000", max_amount=5000) == Decimal("5000")
    with pytest.raises(mi.MoneyInputError, match="limit of ₹5,000.00"):
        mi.parse_amount("5000.01", max_amount=5000)


def test_the_tuple_form_matches_what_the_save_handlers_return():
    assert mi.validate_amount("12.50") == (Decimal("12.50"), None)
    assert mi.validate_amount("x") == (None, "Invalid amount")
    assert mi.validate_amount(None) == (None, "Amount is required")


def test_zero_is_allowed_only_when_asked_for():
    """A guard who took no cash can truthfully declare Rs 0 at hand-over."""
    assert mi.parse_amount("0", allow_zero=True) == Decimal("0")
    assert mi.validate_amount(0, allow_zero=True) == (Decimal("0"), None)
    assert mi.validate_amount("-1", allow_zero=True) == (None, "Amount cannot be negative")
    assert mi.validate_amount("0") == (None, "Amount must be > 0")
