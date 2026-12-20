"""Dated obligation rules for UP-AOA societies (ENIP P2-2.3).

Every rule cites its statutory basis and is PROVISIONAL until a CA or advocate
confirms it (ENIP rules): this engine records due dates and raises warnings; it
does not judge whether a filing was correctly made. Recurring obligations are
instances with a due date; evaluate() classifies each against its rule's warning
windows at an arbitrary as-of date, so past/future state can be replayed
(time-travel) without mutating the database.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum


class Bucket(str, Enum):
    OVERDUE = "overdue"
    DUE_WITHIN_7 = "due_within_7"
    DUE_WITHIN_30 = "due_within_30"
    OK = "ok"


@dataclass(frozen=True)
class ObligationRule:
    code: str
    label: str
    basis: str
    frequency_days: int | None
    warn_days: tuple[int, int] = (7, 30)


@dataclass(frozen=True)
class ObligationInstance:
    rule_code: str
    due_date: date
    reference: str | None = None


@dataclass(frozen=True)
class ObligationStatus:
    rule_code: str
    label: str
    due_date: date
    days_until_due: int
    bucket: Bucket
    reference: str | None = None


# Seeded UP-AOA obligations. Bases are provisional: confirm each with your CA
# or advocate before relying on the date for compliance.
UP_AOA_RULES: tuple[ObligationRule, ...] = (
    ObligationRule(
        "agm", "Annual general body meeting",
        "UP Apartment Act 2010 / Model Bye-Laws (AGM cadence) - provisional", 365,
    ),
    ObligationRule(
        "auditor_appointment", "Auditor appointment for the financial year",
        "Model Bye-Laws 2011 bye-law 51 - provisional", 365,
    ),
    ObligationRule(
        "statutory_returns", "Statutory financial/tax returns for the financial year",
        "Income-tax Act / Income-tax Act 2025 s.393 - provisional", 365,
    ),
    ObligationRule(
        "society_insurance", "Society insurance renewal",
        "Society insurance policy - provisional", 365,
    ),
    ObligationRule(
        "lift_safety_renewal", "Lift safety-certification renewal",
        "Lift rules / Factories Act - provisional", 365,
    ),
    ObligationRule(
        "fire_safety_renewal", "Fire-safety renewal",
        "Fire safety and National Building Code - provisional", 365,
    ),
)

_RULES_BY_CODE: dict[str, ObligationRule] = {r.code: r for r in UP_AOA_RULES}


def bucket_for(rule: ObligationRule, days_until_due: int) -> Bucket:
    if days_until_due < 0:
        return Bucket.OVERDUE
    if days_until_due <= rule.warn_days[0]:
        return Bucket.DUE_WITHIN_7
    if days_until_due <= rule.warn_days[1]:
        return Bucket.DUE_WITHIN_30
    return Bucket.OK


def evaluate(instances, as_of: date) -> list[ObligationStatus]:
    """Classify each instance against its rule at `as_of`; unknown rule codes are skipped."""
    statuses: list[ObligationStatus] = []
    for inst in instances:
        rule = _RULES_BY_CODE.get(inst.rule_code)
        if rule is None:
            continue
        days = (inst.due_date - as_of).days
        statuses.append(ObligationStatus(
            rule.code, rule.label, inst.due_date, days,
            bucket_for(rule, days), inst.reference,
        ))
    return statuses


def due_soon(instances, as_of: date,
             buckets: tuple[Bucket, ...] = (Bucket.OVERDUE, Bucket.DUE_WITHIN_7, Bucket.DUE_WITHIN_30)
             ) -> list[ObligationStatus]:
    return [s for s in evaluate(instances, as_of) if s.bucket in buckets]


def _add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # Feb 29 into a non-leap year -> Feb 28
        return d.replace(year=d.year + years, day=28)


def recurring_instances(rule: ObligationRule, first_due: date, count: int) -> list[ObligationInstance]:
    """`count` occurrences of a recurring rule starting at `first_due`.

    Annual (365-day) rules step by calendar year so they do not drift across
    leap years; other cadences step by fixed days.
    """
    if rule.frequency_days is None:
        return [ObligationInstance(rule.code, first_due)] if count else []
    if rule.frequency_days == 365:
        return [ObligationInstance(rule.code, _add_years(first_due, i)) for i in range(count)]
    return [
        ObligationInstance(rule.code, first_due + timedelta(days=rule.frequency_days * i))
        for i in range(count)
    ]