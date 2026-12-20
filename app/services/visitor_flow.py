"""Visitor flow domain logic (ENIP P3.1): the pre-approval → QR window → gate scan
→ check-out state machine, and the time-boxed QR validity window.

Pure (no DB): the app layer and qr_service apply these to a visitors row
(status pending/approved/denied/entered/exited, entered_at/exited_at, visit
date/time window). The scan endpoint's rate limit lives in app/routes/scan.py.

Datetimes are SOCIETY-LOCAL naive datetimes (matching the DATE/TIME columns);
pass the same convention for `now`. A grace period after visit_time_to keeps a
visitor who is still on site from being swept as expired mid-exit.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum

# Statuses the visitors table allows (must match its CHECK constraint).
STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_DENIED = "denied"
STATUS_ENTERED = "entered"
STATUS_EXITED = "exited"

DEFAULT_GRACE_MINUTES = 15
DEFAULT_DURATION_HOURS = 4
DEFAULT_START = time(0, 0)


class ScanOutcome(str, Enum):
    ENTER_OK = "enter_ok"
    EXIT_OK = "exit_ok"
    EXPIRED = "expired"
    NOT_YET = "not_yet"
    NOT_APPROVED = "not_approved"
    DENIED = "denied"
    ALREADY_EXITED = "already_exited"


@dataclass(frozen=True)
class VisitorWindow:
    visit_date: date
    time_from: time | None = None
    time_to: time | None = None


@dataclass(frozen=True)
class VisitorState:
    status: str
    entered_at: datetime | None = None
    exited_at: datetime | None = None


def validity_window(w: VisitorWindow, grace_minutes: int = DEFAULT_GRACE_MINUTES
                   ) -> tuple[datetime, datetime]:
    """(entry_from, expires_at) naive datetimes for the visit.

    - both times set:    time_from .. time_to (+grace). time_to earlier than
                         time_from is an overnight visit and ends the next day.
    - only time_from:    time_from + DEFAULT_DURATION_HOURS (+grace).
    - only time_to:      00:00 .. time_to (+grace).
    - neither:           the whole visit_date (00:00 .. 23:59:59, +grace). A
                         pass with only a date must not lapse at 04:15.
    """
    start = datetime.combine(w.visit_date, w.time_from or DEFAULT_START)
    if w.time_to is not None:
        end = datetime.combine(w.visit_date, w.time_to)
        if w.time_from is not None and w.time_to < w.time_from:
            end += timedelta(days=1)
    elif w.time_from is not None:
        end = start + timedelta(hours=DEFAULT_DURATION_HOURS)
    else:
        end = datetime.combine(w.visit_date, time(23, 59, 59))
    return start, end + timedelta(minutes=grace_minutes)


def window_from_row(row) -> VisitorWindow | None:
    """VisitorWindow from a visitors row (visit_date / visit_time_from /
    visit_time_to), or None when the row has no visit_date (nothing to enforce)."""
    visit_date = (row or {}).get("visit_date")
    if visit_date is None:
        return None
    if isinstance(visit_date, datetime):
        visit_date = visit_date.date()
    return VisitorWindow(visit_date, row.get("visit_time_from"), row.get("visit_time_to"))


def scan_visitor(status: str, now: datetime, w: VisitorWindow,
                 grace_minutes: int = DEFAULT_GRACE_MINUTES) -> ScanOutcome:
    """Classify a gate scan for a visitor at `now` (society-local naive)."""
    if status == STATUS_DENIED:
        return ScanOutcome.DENIED
    if status == STATUS_EXITED:
        return ScanOutcome.ALREADY_EXITED
    if status == STATUS_ENTERED:
        return ScanOutcome.EXIT_OK
    if status == STATUS_PENDING:
        return ScanOutcome.NOT_APPROVED
    # approved (or anything else not yet on site): only a valid in-window entry
    start, expires = validity_window(w, grace_minutes)
    if now < start:
        return ScanOutcome.NOT_YET
    if now > expires:
        return ScanOutcome.EXPIRED
    return ScanOutcome.ENTER_OK


def enter(state: VisitorState, now: datetime, w: VisitorWindow,
          grace_minutes: int = DEFAULT_GRACE_MINUTES) -> tuple[VisitorState, str | None]:
    """Pure transition to 'entered' (sets entered_at). Refuses unless the scan
    would be ENTER_OK."""
    outcome = scan_visitor(state.status, now, w, grace_minutes)
    if outcome is not ScanOutcome.ENTER_OK:
        return state, f"Cannot enter: {outcome.value}"
    return VisitorState(STATUS_ENTERED, entered_at=now, exited_at=None), None


def check_out(state: VisitorState, now: datetime) -> tuple[VisitorState, str | None]:
    """Pure transition to 'exited' (sets exited_at). Refuses if not entered or
    already exited."""
    if state.status == STATUS_EXITED:
        return state, "Already exited"
    if state.status != STATUS_ENTERED:
        return state, "Cannot exit: visitor has not entered"
    return VisitorState(STATUS_EXITED, entered_at=state.entered_at, exited_at=now), None