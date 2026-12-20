# test/test_obligations.py
"""ENIP P2-2.3: dated UP-AOA obligation rules with 30/7-day warnings.
Hermetic (no DB): seeded rules fire, warning buckets are correct at boundaries,
and history can be replayed (time-travel) at an arbitrary as-of date."""
from __future__ import annotations

from datetime import date

import pytest

from app.services.obligations import (
    Bucket,
    UP_AOA_RULES,
    bucket_for,
    due_soon,
    evaluate,
    recurring_instances,
)


def test_seeded_up_aoa_rules_are_unique_and_cited_provisionally():
    codes = [r.code for r in UP_AOA_RULES]
    assert len(codes) == len(set(codes))
    assert {"agm", "auditor_appointment", "statutory_returns",
            "society_insurance", "lift_safety_renewal", "fire_safety_renewal"} <= set(codes)
    for r in UP_AOA_RULES:
        assert r.basis and "provisional" in r.basis.lower()
        assert r.warn_days == (7, 30)
        assert r.frequency_days is None or r.frequency_days > 0


@pytest.mark.parametrize("days,expected", [
    (-1, Bucket.OVERDUE),
    (0, Bucket.DUE_WITHIN_7),
    (7, Bucket.DUE_WITHIN_7),
    (8, Bucket.DUE_WITHIN_30),
    (30, Bucket.DUE_WITHIN_30),
    (31, Bucket.OK),
])
def test_bucket_boundaries(days, expected):
    rule = UP_AOA_RULES[0]
    assert bucket_for(rule, days) is expected


def test_time_travel_replay_of_an_agm():
    due = date(2026, 12, 31)
    inst = [type("I", (), {"rule_code": "agm", "due_date": due, "reference": "FY2026-27"})()]
    # late Nov: 30+ days -> ok
    assert evaluate(inst, date(2026, 11, 1))[0].bucket is Bucket.OK
    # 11 days out -> due within 30
    assert evaluate(inst, date(2026, 12, 20))[0].bucket is Bucket.DUE_WITHIN_30
    # 3 days out -> due within 7
    assert evaluate(inst, date(2026, 12, 28))[0].bucket is Bucket.DUE_WITHIN_7
    # after the due date -> overdue
    assert evaluate(inst, date(2027, 1, 5))[0].bucket is Bucket.OVERDUE


def test_due_soon_filters_to_actionable():
    due = date(2026, 12, 31)
    inst = [
        type("I", (), {"rule_code": "agm", "due_date": due, "reference": None})(),
        type("I", (), {"rule_code": "fire_safety_renewal", "due_date": date(2027, 6, 1), "reference": None})(),
    ]
    soon = due_soon(inst, date(2026, 12, 20))
    assert {s.rule_code for s in soon} == {"agm"}
    assert all(s.bucket in (Bucket.DUE_WITHIN_30, Bucket.DUE_WITHIN_7, Bucket.OVERDUE) for s in soon)


def test_recurring_instances_are_spaced_by_frequency():
    agm = next(r for r in UP_AOA_RULES if r.code == "agm")
    insts = recurring_instances(agm, date(2026, 3, 31), 3)
    assert [i.due_date for i in insts] == [
        date(2026, 3, 31), date(2027, 3, 31), date(2028, 3, 31),
    ]


def test_unknown_rule_code_is_skipped():
    inst = [type("I", (), {"rule_code": "not_a_rule", "due_date": date(2026, 1, 1), "reference": None})()]
    assert evaluate(inst, date(2026, 1, 1)) == []