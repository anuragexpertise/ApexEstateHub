"""seed.py --history-demo: the demo statement must stay consistent with the Historical Upload rules."""
from datetime import timedelta
from decimal import Decimal

from app.services import history_import_service as hist
from database import seed


def test_seed_line_hash_matches_the_service():
    """Duplicate detection depends on both producing the same digest for the same line."""
    from datetime import date
    for args in ((2, 1311, date(2025, 4, 8), Decimal("21000.00"), "UTR2504081", "Maintenance collected Apr"),
                 (2, 1311, date(2025, 5, 12), Decimal("-3500.00"), " chq000412 ", "Plumber   -  tank")):
        assert seed._history_line_hash(*args) == hist.line_hash(*args)


def test_demo_lines_sit_inside_the_gap_and_are_chronological():
    dates = [l[0] for l in seed.HISTORY_DEMO_LINES]
    assert dates == sorted(dates)
    assert dates[0] >= seed.HISTORY_DEMO_CALC_START and dates[-1] < seed.HISTORY_DEMO_CONTROL
    assert (seed.HISTORY_DEMO_CONTROL - seed.HISTORY_DEMO_CALC_START).days > 0


def test_demo_lines_are_well_formed():
    refs = set()
    for d, desc, debit, credit, ref, tab, status in seed.HISTORY_DEMO_LINES:
        assert (debit is None) != (credit is None), "exactly one of debit/credit per line"
        assert status in ("assigned", "pending", "fuzzy_candidate")
        assert (tab is not None) == (status == "assigned"), "only assigned lines carry a counter account"
        refs.add(ref)
    assert len(refs) == len(seed.HISTORY_DEMO_LINES), "reference numbers must be unique"
    # something is left for an admin to review, so the demo shows the review step
    assert any(l[6] != "assigned" for l in seed.HISTORY_DEMO_LINES)


def test_demo_opening_balances_are_balanced_and_closing_is_positive():
    o = seed.HISTORY_DEMO_OPENING
    assert Decimal(str(o["SBI"])) == Decimal(str(o["SinkFund"])) + Decimal(str(o["CapAc"]))
    move = sum(Decimal(str(l[3] or 0)) - Decimal(str(l[2] or 0)) for l in seed.HISTORY_DEMO_LINES)
    assert Decimal(str(o["SBI"])) + move > 0


def test_demo_statement_balance_never_goes_negative_on_any_day():
    """The history demo society must never show a negative balance during the year."""
    running = Decimal(str(seed.HISTORY_DEMO_OPENING["SBI"]))
    lowest = running
    for _d, _desc, debit, credit, _ref, _tab, _st in seed.HISTORY_DEMO_LINES:
        running += Decimal(str(credit or 0)) - Decimal(str(debit or 0))
        lowest = min(lowest, running)
    assert lowest >= 0, lowest
