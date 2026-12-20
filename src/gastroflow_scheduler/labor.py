"""Port of the hard labor rules of ``@kvnann/gastroflow-domain`` (``labor-rules.ts``).

Every limit comes from the :class:`LaborRuleSet` of the request. The port is verified against
``labor-rule-vectors.v1.json``, whose expected values are produced by the TypeScript code. The
soft warnings (``WEEKLY_AVERAGE``, ``SUNDAYS_FREE``) are not reported; the solver treats the
adult weekly value as a hard cap on its own.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal

from gastroflow_scheduler.timeutil import add_days, iso_week_start, minutes_of_day, shift_interval

if TYPE_CHECKING:
    from collections.abc import Sequence

    from gastroflow_scheduler.contract import BreakStep, LaborRuleSet

HARD_CODES = (
    "MAX_DAILY_MINUTES",
    "REST_PERIOD",
    "BREAK_TOO_SHORT",
    "OVERLAP",
    "MINOR_NIGHT",
    "MINOR_WEEKLY_MAX",
    "MINOR_MAX_DAYS",
)

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MINUTE = timedelta(minutes=1)
_MINUTES_PER_DAY = 1440


@dataclass(frozen=True, slots=True)
class Violation:
    """One broken rule; durations and times of day are minutes, day counts are counts."""

    code: str
    severity: Literal["hard", "soft"]
    limit: int | None
    actual: int | None
    conflicting_shift_id: str | None


@dataclass(frozen=True, slots=True)
class LaborShift:
    """A planned shift as the labor rules see it; ``date`` is the start date in its zone."""

    id: str
    store_id: str
    date: str
    start_time: str
    end_time: str
    planned_break_minutes: int
    time_zone: str
    rest_minutes: int


@dataclass(frozen=True, slots=True)
class MinorStatus:
    """First dates from which a worker counts as adult and may work the relaxed minor hours."""

    adult_from: str | None
    relaxed_from: str | None

    def is_minor(self, date: str) -> bool:
        """Tell whether the worker is under the age of majority on a date.

        An unknown birth date (no ``adult_from``) counts as an adult, as in the domain.
        """
        return self.adult_from is not None and date < self.adult_from

    def relaxed(self, date: str) -> bool:
        """Tell whether the worker has reached the age of the relaxed minor window."""
        return self.relaxed_from is not None and date >= self.relaxed_from


@dataclass(frozen=True, slots=True)
class Entry:
    """A shift with its interval in minutes since the epoch."""

    shift: LaborShift
    start: int
    end: int
    span: int
    work: int


def epoch_minutes(instant: datetime) -> int:
    """Return whole minutes between the Unix epoch and an instant."""
    return (instant - _EPOCH) // _MINUTE


def make_entry(shift: LaborShift, start: int, end: int) -> Entry:
    """Build an entry from an already known interval (minutes since the epoch)."""
    span = end - start
    return Entry(shift, start, end, span, max(0, span - shift.planned_break_minutes))


def to_entry(shift: LaborShift) -> Entry | None:
    """Resolve a shift to its real interval; ``None`` when it has no positive length."""
    interval = shift_interval(shift.date, shift.start_time, shift.end_time, shift.time_zone)
    if interval is None:
        return None
    return make_entry(shift, epoch_minutes(interval.start), epoch_minutes(interval.end))


class ShiftIndex:
    """Entries of one person sorted by start date, so date ranges are found by bisection."""

    def __init__(self, shifts: Sequence[LaborShift]) -> None:
        """Index the shifts, skipping those without a positive length."""
        entries = [entry for shift in shifts if (entry := to_entry(shift)) is not None]
        entries.sort(key=lambda e: (e.shift.date, e.start, e.shift.id))
        self._entries = entries
        self._dates = [e.shift.date for e in entries]

    def range(self, first: str, last: str) -> list[Entry]:
        """Return the entries whose start date lies in ``[first, last]``."""
        lo = bisect_left(self._dates, first)
        result: list[Entry] = []
        for entry in self._entries[lo:]:
            if entry.shift.date > last:
                break
            result.append(entry)
        return result


def required_break_minutes(work: int, minor: bool, rules: LaborRuleSet) -> int:
    """Return the minimum break for the given working minutes (span minus break)."""
    steps: Sequence[BreakStep] = rules.minor.breaks if minor else rules.adult.breaks
    required = 0
    for step in steps:
        if work > step.after_minutes:
            required = step.min_break
    return required


def suggested_break_minutes(span: int, minor: bool, rules: LaborRuleSet) -> int:
    """Return the smallest legal break step that makes a shift of the given span pass.

    Args:
        span: Minutes between start and end, including the break.
        minor: Whether the minor break steps apply.
        rules: The labor rule set of the request.

    Returns:
        The break in minutes.
    """
    steps = rules.minor.breaks if minor else rules.adult.breaks
    options = [0, *(step.min_break for step in steps)]
    for option in options:
        if required_break_minutes(span - option, minor, rules) <= option:
            return option
    return options[-1]


def _violation(
    code: str, limit: int | None, actual: int | None, conflicting: str | None = None
) -> Violation:
    return Violation(code, "hard", limit, actual, conflicting)


def evaluate(
    candidate: Entry, index: ShiftIndex, minor_status: MinorStatus, rules: LaborRuleSet
) -> list[Violation]:
    """Check one entry against an index of the person's other shifts (hard rules only).

    Args:
        candidate: The shift to check.
        index: The person's other shifts; an entry with the candidate's id is ignored.
        minor_status: The person's age thresholds.
        rules: The labor rule set of the request.

    Returns:
        The hard violations in domain order.
    """
    shift = candidate.shift
    minor = minor_status.is_minor(shift.date)
    found: list[Violation] = []

    def others(first: str, last: str) -> list[Entry]:
        return [e for e in index.range(first, last) if e.shift.id != shift.id]

    # A shift belongs to its start date, so the daily maximum sums every shift starting that day.
    same_day = others(shift.date, shift.date)
    daily_work = candidate.work + sum(e.work for e in same_day)
    daily_limit = rules.minor.max_daily_minutes if minor else rules.adult.max_daily_minutes
    if daily_work > daily_limit:
        found.append(_violation("MAX_DAILY_MINUTES", daily_limit, daily_work))

    neighbours = others(add_days(shift.date, -1), add_days(shift.date, 1))

    # Shifts on one date form a split working day, so rest is only checked across dates.
    rest: list[tuple[int, Violation]] = []
    for other in neighbours:
        if other.shift.date == shift.date:
            continue
        gap = (
            candidate.start - other.end
            if other.shift.date < shift.date
            else other.start - candidate.end
        )
        if gap < 0:
            continue
        configured = max(rules.adult.rest_minutes.min, shift.rest_minutes, other.shift.rest_minutes)
        limit = max(rules.minor.rest_minutes, configured) if minor else configured
        if gap < limit:
            rest.append((gap, _violation("REST_PERIOD", limit, gap, other.shift.id)))
    rest.sort(key=lambda item: (item[0], item[1].conflicting_shift_id or ""))
    found.extend(violation for _, violation in rest)

    required = required_break_minutes(candidate.work, minor, rules)
    if shift.planned_break_minutes < required:
        found.append(_violation("BREAK_TOO_SHORT", required, shift.planned_break_minutes))

    found.extend(
        _violation("OVERLAP", None, None, other.shift.id)
        for other in neighbours
        if candidate.start < other.end and other.start < candidate.end
    )

    if minor:
        window = rules.minor.window
        start_minutes = minutes_of_day(shift.start_time)
        end_clock = minutes_of_day(shift.end_time)
        # A shift ending on the next date is always past the allowed window.
        end_minutes = _MINUTES_PER_DAY + end_clock if end_clock <= start_minutes else end_clock
        latest = (
            window.relaxed_end_minutes if minor_status.relaxed(shift.date) else window.end_minutes
        )
        if start_minutes < window.start_minutes:
            found.append(_violation("MINOR_NIGHT", window.start_minutes, start_minutes))
        elif end_minutes > latest:
            found.append(_violation("MINOR_NIGHT", latest, end_minutes))

        week_start = iso_week_start(shift.date)
        week = others(week_start, add_days(week_start, 6))
        weekly_work = candidate.work + sum(e.work for e in week)
        if weekly_work > rules.minor.max_weekly_minutes:
            found.append(
                _violation("MINOR_WEEKLY_MAX", rules.minor.max_weekly_minutes, weekly_work)
            )
        days = len({shift.date, *(e.shift.date for e in week)})
        if days > rules.minor.max_days_per_week:
            found.append(_violation("MINOR_MAX_DAYS", rules.minor.max_days_per_week, days))

    return found


def check_shift(
    candidate: LaborShift,
    others: Sequence[LaborShift],
    minor: MinorStatus,
    rules: LaborRuleSet,
) -> list[Violation] | None:
    """Check one planned shift against the person's other shifts, hard rules only.

    Args:
        candidate: The shift to check.
        others: The same person's other shifts in any store of the business.
        minor: The person's age thresholds.
        rules: The labor rule set of the request.

    Returns:
        The hard violations in domain order, or ``None`` when the candidate has no positive
        length (invalid input, not a labor violation).
    """
    entry = to_entry(candidate)
    if entry is None:
        return None
    index = ShiftIndex([other for other in others if other.id != candidate.id])
    return evaluate(entry, index, minor, rules)
