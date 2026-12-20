# test/test_concern_sla.py
"""ENIP P3.2: complaint SLA timers. Hermetic (no DB): priority windows, deadline
math, due-soon/overdue boundaries, priority inference, and a time-travel replay
of one concern across as-of times."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services.concern_sla import (
    DEFAULT_PRIORITY,
    SlaState,
    due_at,
    due_soon_lead_hours,
    guess_priority,
    sla_state,
    window_hours,
)

T0 = datetime(2026, 11, 1, 9, 0, 0, tzinfo=timezone.utc)


def test_window_hours_per_priority_and_default():
    assert window_hours("urgent") == 4
    assert window_hours("high") == 24
    assert window_hours("normal") == 48
    assert window_hours("low") == 72
    assert window_hours("unknown-priority") == 48  # falls back to normal/default
    assert DEFAULT_PRIORITY == "normal"


def test_due_at_uses_the_priority_window():
    assert due_at(T0, "urgent") == T0 + timedelta(hours=4)
    assert due_at(T0, "low") == T0 + timedelta(hours=72)
    assert due_at(T0) == T0 + timedelta(hours=48)


def test_due_soon_lead_is_a_fraction_with_a_minimum():
    assert due_soon_lead_hours("urgent") == 1.0        # 25% of 4h, floored at 1h
    assert due_soon_lead_hours("normal") == 12.0       # 25% of 48h


@pytest.mark.parametrize("hours,expected", [
    (30, SlaState.OK),          # 18h before the 48h deadline
    (40, SlaState.DUE_SOON),    # 8h before, within the 12h lead
    (48, SlaState.OVERDUE),
    (100, SlaState.OVERDUE),
])
def test_normal_sla_boundaries(hours, expected):
    assert sla_state(T0, T0 + timedelta(hours=hours), "normal") is expected


@pytest.mark.parametrize("hours,expected", [
    (2, SlaState.OK),           # 2h before the 4h deadline, lead is 1h
    (3.5, SlaState.DUE_SOON),   # 0.5h before, inside the 1h lead
    (5, SlaState.OVERDUE),
])
def test_urgent_sla_boundaries(hours, expected):
    assert sla_state(T0, T0 + timedelta(hours=hours), "urgent") is expected


def test_time_travel_replay_of_one_concern():
    created = T0
    assert sla_state(created, T0 + timedelta(hours=20), "normal") is SlaState.OK
    assert sla_state(created, T0 + timedelta(hours=40), "normal") is SlaState.DUE_SOON
    assert sla_state(created, T0 + timedelta(hours=60), "normal") is SlaState.OVERDUE


def test_naive_times_are_treated_as_utc():
    naive_created = datetime(2026, 11, 1, 9, 0, 0)
    aware_now = T0 + timedelta(hours=60)
    assert sla_state(naive_created, aware_now, "normal") is SlaState.OVERDUE


@pytest.mark.parametrize("text,expected", [
    ("water leak in balcony", "urgent"),
    ("power outage", "urgent"),
    ("security gate open", "urgent"),
    ("plumbing drain clogged", "high"),
    ("lift not working", "high"),
    ("garbage collection", "high"),
    ("suggestion about greenery", "low"),
    ("", "normal"),
    (None, "normal"),
    ("missing bin", "normal"),  # no keyword -> default normal
])
def test_guess_priority(text, expected):
    # "noise" is in the high list; the random case has no keyword -> normal
    assert guess_priority(text) == expected