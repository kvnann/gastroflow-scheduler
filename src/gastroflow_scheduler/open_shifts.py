"""Turn demand nobody could cover into open shifts, layer by layer."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gastroflow_scheduler.contract import ResultShift
from gastroflow_scheduler.labor import suggested_break_minutes
from gastroflow_scheduler.timeutil import Interval, local_date_time, shift_interval

if TYPE_CHECKING:
    from gastroflow_scheduler.contract import ScheduleRequest
    from gastroflow_scheduler.demand import SlotGrid


def _envelopes(request: ScheduleRequest, grid: SlotGrid) -> list[tuple[int, int]]:
    """Return the slots ``[first, last)`` between each date's earliest start and latest end."""
    result: list[tuple[int, int]] = []
    for day in request.demand:
        intervals = [
            interval
            for window in day.windows
            if (
                interval := shift_interval(
                    day.date, window.start_time, window.end_time, request.timezone
                )
            )
            is not None
        ]
        if intervals:
            span = Interval(min(i.start for i in intervals), max(i.end for i in intervals))
            first, last = grid.covered(span)
            if first < last:
                result.append((first, last))
    return result


def _runs(uncovered: list[int], level: int) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for slot, missing in enumerate([*uncovered, 0]):
        if missing >= level and start is None:
            start = slot
        elif missing < level and start is not None:
            runs.append((start, slot))
            start = None
    return runs


def _split(first: int, last: int, longest: int) -> list[tuple[int, int]]:
    length = last - first
    parts = -(-length // longest)
    base, extra = divmod(length, parts)
    result: list[tuple[int, int]] = []
    cursor = first
    for part in range(parts):
        size = base + (1 if part < extra else 0)
        result.append((cursor, cursor + size))
        cursor += size
    return result


def _extend(
    first: int, last: int, shortest: int, envelope: tuple[int, int] | None
) -> tuple[int, int]:
    """Grow a part to the store minimum, towards the end first, without leaving the envelope."""
    missing = shortest - (last - first)
    if missing <= 0 or envelope is None:
        return first, last
    low, high = envelope
    later = min(missing, max(0, high - last))
    last += later
    earlier = min(missing - later, max(0, first - low))
    return first - earlier, last


def from_uncovered(
    grid: SlotGrid, uncovered: list[int], request: ScheduleRequest
) -> list[ResultShift]:
    """Create open shifts for the people still missing in each slot.

    For each level k from 1 to the largest missing count, every maximal run of slots missing at
    least k people becomes one open shift. A run longer than the store maximum is split into
    near-equal parts; a part shorter than the store minimum is extended inside the day's demand
    envelope. Each shift carries the smallest legal adult break.

    Args:
        grid: The slot grid the counts refer to.
        uncovered: Missing people per slot, shape ``# (slots,)``.
        request: The validated planning request.

    Returns:
        The open shifts sorted by date and start time.
    """
    slot = grid.slot_minutes
    shortest = -(-request.store.min_shift_minutes // slot)
    longest = max(1, request.store.max_shift_minutes // slot)
    envelopes = _envelopes(request, grid)
    shifts: list[ResultShift] = []
    for level in range(1, max(uncovered, default=0) + 1):
        for run_first, run_last in _runs(uncovered, level):
            envelope = next(((lo, hi) for lo, hi in envelopes if lo <= run_first < hi), None)
            for first, last in _split(run_first, run_last, longest):
                first, last = _extend(first, last, shortest, envelope)  # noqa: PLW2901
                start_date, start_time = local_date_time(grid.instant(first), request.timezone)
                _, end_time = local_date_time(grid.instant(last), request.timezone)
                span = (last - first) * slot
                shifts.append(
                    ResultShift(
                        date=start_date,
                        start_time=start_time,
                        end_time=end_time,
                        planned_break_minutes=suggested_break_minutes(span, False, request.rules),
                        assignee_member_id=None,
                    )
                )
    shifts.sort(key=lambda s: (s.date, s.start_time, s.end_time))
    return shifts
