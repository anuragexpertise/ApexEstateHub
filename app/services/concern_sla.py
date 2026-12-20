"""Complaint (concern) SLA timers (ENIP P3.2).

A concern gets a response deadline from its priority; the app layer classifies it
against an as-of time so overdue/due-soon can be surfaced and the timers replayed
(time-travel) without mutating the database.

Response windows are PROVISIONAL business policy, not a statutory figure — confirm
them with the association's SLA rules before relying on them. The priority is
inferred from the concern type by guess_priority unless the caller passes one.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

# Provisional response windows (calendar hours) by priority.
PRIORITY_WINDOWS_HOURS: dict[str, float] = {
    "urgent": 4,
    "high": 24,
    "normal": 48,
    "low": 72,
}
DEFAULT_PRIORITY = "normal"

# A concern is "due soon" this fraction of its window before the deadline.
DUE_SOON_FRACTION = 0.25


class SlaState(str, Enum):
    OK = "ok"
    DUE_SOON = "due_soon"
    OVERDUE = "overdue"


@dataclass(frozen=True)
class PriorityWindow:
    priority: str
    window_hours: float


PRIORITIES: tuple[PriorityWindow, ...] = tuple(
    PriorityWindow(p, h) for p, h in PRIORITY_WINDOWS_HOURS.items()
)

# Keyword -> priority, most specific first. Used only when no priority is given.
_URGENCY_KEYWORDS = ("leak", "flood", "power", "outage", "security", "safety", "break", "fire", "gas")
_HIGH_KEYWORDS = ("plumb", "electric", "water", "drain", "pest", "garbage", "lift", "elevator", "ac", "noise")
_LOW_KEYWORDS = ("suggestion", "feedback", "compliment", "information", "info", "idea")


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def window_hours(priority: str = DEFAULT_PRIORITY) -> float:
    return PRIORITY_WINDOWS_HOURS.get(priority, PRIORITY_WINDOWS_HOURS[DEFAULT_PRIORITY])


def due_at(created_at: datetime, priority: str = DEFAULT_PRIORITY) -> datetime:
    return created_at + timedelta(hours=window_hours(priority))


def due_soon_lead_hours(priority: str = DEFAULT_PRIORITY) -> float:
    return max(1.0, window_hours(priority) * DUE_SOON_FRACTION)


def sla_state(created_at: datetime, as_of: datetime,
              priority: str = DEFAULT_PRIORITY,
              due_soon_lead_hours_: float | None = None) -> SlaState:
    created = _as_utc(created_at)
    now = _as_utc(as_of)
    due = due_at(created, priority)
    lead = due_soon_lead_hours_ if due_soon_lead_hours_ is not None else due_soon_lead_hours(priority)
    if now >= due:
        return SlaState.OVERDUE
    if (due - now) <= timedelta(hours=lead):
        return SlaState.DUE_SOON
    return SlaState.OK


def guess_priority(concern_type: str | None) -> str:
    t = (concern_type or "").lower()
    if any(k in t for k in _URGENCY_KEYWORDS):
        return "urgent"
    if any(k in t for k in _HIGH_KEYWORDS):
        return "high"
    if any(k in t for k in _LOW_KEYWORDS):
        return "low"
    return DEFAULT_PRIORITY