"""seed.py --history: Sunrise's FY 2025-26 statement must stay consistent with the Historical Upload rules."""
from datetime import date
from decimal import Decimal

from app.services import history_import_service as hist
from database import seed


def test_seed_line_hash_matches_the_service():
    """Duplicate detection depends on both producing the same digest for the same line."""
    for args in ((1, 1311, date(2025, 4, 8), Decimal("21000.00"), "UTR2504081", "Maintenance collected Apr"),
                 (1, 1311, date(2025, 5, 12), Decimal("-3500.00"), " chq000412 ", "Plumber   -  tank")):
        assert seed._history_line_hash(*args) == hist.line_hash(*args)


def test_history_lines_sit_inside_the_gap_and_are_chronological():
    dates = [l[0] for l in seed.SUNRISE_HISTORY_LINES]
    assert dates == sorted(dates)
    assert dates[0] >= seed.HISTORY_CALC_START and dates[-1] < seed.HISTORY_CONTROL


def test_history_lines_are_well_formed_and_every_one_has_a_counter_account():
    refs = set()
    for d, desc, debit, credit, ref, tab in seed.SUNRISE_HISTORY_LINES:
        assert (debit is None) != (credit is None), "exactly one of debit/credit per line"
        assert tab in ("IncOther", "RM", "Elec", "Misc")
        refs.add(ref)
    assert len(refs) == len(seed.SUNRISE_HISTORY_LINES), "reference numbers must be unique"


def test_history_year_has_no_surplus_so_opening_equals_the_fy2026_brought_forward():
    """Income equals expenditure: nothing to carry into Accumulated Surplus, so the tie-out is exact per account."""
    assert seed.history_net_surplus() == 0


def test_history_statement_balance_never_goes_negative_on_any_day():
    running = Decimal(str(seed.BF_VALUES[seed.HISTORY_BANK_ACC]))
    lowest = running
    for _d, _desc, debit, credit, _ref, _tab in seed.SUNRISE_HISTORY_LINES:
        running += Decimal(str(credit or 0)) - Decimal(str(debit or 0))
        lowest = min(lowest, running)
    assert lowest >= 0, lowest
