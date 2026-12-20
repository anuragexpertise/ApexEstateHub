# test/test_dpdp_breach_sla.py
"""ENIP P2-2.2: breach 72-hour Board-intimation SLA logic.

Hermetic (no DB): the pure _breach_sla helper decides when a breach is
intimation-overdue. Regression guard: it must use the REAL breach_register
columns (intimation_sent / intimation_at) — an earlier version read a nonexistent
board_notified_at column, so a breach intimated after 72h still reported overdue.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.dpdp_service import _breach_sla

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)


def _hours_ago(hours: float) -> datetime:
    return NOW - timedelta(hours=hours)


def test_within_seventy_two_hours_is_not_overdue():
    row = {"discovered_at": _hours_ago(10), "intimation_sent": False}
    hours, overdue = _breach_sla(row, NOW)
    assert hours == 10
    assert overdue is False


def test_past_seventy_two_hours_and_not_intimated_is_overdue():
    row = {"discovered_at": _hours_ago(100), "intimation_sent": False}
    hours, overdue = _breach_sla(row, NOW)
    assert hours == 100
    assert overdue is True


def test_intimated_after_seventy_two_hours_is_not_overdue():
    # THE regression: intimation_sent must stop the overdue flag regardless of age.
    row = {"discovered_at": _hours_ago(200), "intimation_sent": True}
    hours, overdue = _breach_sla(row, NOW)
    assert hours == 200
    assert overdue is False


def test_boundary_seventy_two_hours():
    row = {"discovered_at": _hours_ago(72.0001), "intimation_sent": False}
    assert _breach_sla(row, NOW)[1] is True
    row2 = {"discovered_at": _hours_ago(71.999), "intimation_sent": False}
    assert _breach_sla(row2, NOW)[1] is False


def test_naive_discovered_at_is_treated_as_utc():
    row = {"discovered_at": _hours_ago(100).replace(tzinfo=None), "intimation_sent": False}
    hours, overdue = _breach_sla(row, NOW)
    assert hours == 100
    assert overdue is True


def test_no_discovered_at_is_not_overdue():
    assert _breach_sla({"discovered_at": None, "intimation_sent": False}, NOW) == (None, False)