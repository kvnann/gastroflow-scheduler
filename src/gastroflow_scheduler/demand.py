"""Time grid, demand curve and coverage already in place for one planning request."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from gastroflow_scheduler.timeutil import Interval, add_days, shift_interval, to_instant

if TYPE_CHECKING:
    from gastroflow_scheduler.contract import ScheduleRequest

_MINUTE = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class SlotGrid:
    """Consecutive slots of ``slot_minutes`` real minutes starting at ``origin`` (UTC)."""

    origin: datetime
    slot_minutes: int
    count: int

    def index(self, instant: datetime) -> int:
        """Return the slot containing the instant (rounded down)."""
        return (instant - self.origin) // (self.slot_minutes * _MINUTE)

    def instant(self, index: int) -> datetime:
        """Return the start of a slot."""
        return self.origin + index * self.slot_minutes * _MINUTE

    def covered(self, interval: Interval) -> tuple[int, int]:
        """Return the slots ``[first, last)`` lying completely inside the interval.

        The range is clamped to the grid and empty when the interval holds no whole slot.
        """
        width = self.slot_minutes * _MINUTE
        first = -((self.origin - interval.start) // width)
        last = (interval.end - self.origin) // width
        first = max(first, 0)
        last = min(last, self.count)
        return first, max(first, last)


def build_demand(request: ScheduleRequest) -> tuple[SlotGrid, list[int]]:
    """Build the slot grid and the required headcount per slot.

    The grid covers the period plus the following day, because a window ending after midnight
    reaches into the next date. Windows of neighbouring dates add up where they overlap.

    Args:
        request: The validated planning request.

    Returns:
        The grid and the headcount per slot, shape ``# (slots,) required headcount``.
    """
    tz = request.timezone
    origin = to_instant(request.period.from_, "00:00", tz)
    end = to_instant(add_days(request.period.to, 2), "00:00", tz)
    grid = SlotGrid(
        origin, request.slot_minutes, (end - origin) // (request.slot_minutes * _MINUTE)
    )
    demand = [0] * grid.count  # (slots,) required headcount
    for day in request.demand:
        for window in day.windows:
            interval = shift_interval(day.date, window.start_time, window.end_time, tz)
            if interval is None:
                continue
            first, last = grid.covered(interval)
            for slot in range(first, last):
                demand[slot] += window.headcount
    return grid, demand


def fixed_coverage(request: ScheduleRequest, grid: SlotGrid) -> list[int]:
    """Count the people already covering each slot.

    Counts this store's fixed shifts of the workers and the existing open shifts. Shifts of
    other stores are not coverage here. A shift covers its whole span, break included.

    Args:
        request: The validated planning request.
        grid: The slot grid of the request.

    Returns:
        Coverage per slot, shape ``# (slots,) people``.
    """
    coverage = [0] * grid.count  # (slots,) people
    intervals: list[Interval | None] = [
        shift_interval(f.date, f.start_time, f.end_time, f.time_zone)
        for worker in request.workers
        for f in worker.fixed_shifts
        if f.store_id == request.store_id
    ]
    intervals.extend(
        shift_interval(o.date, o.start_time, o.end_time, request.timezone)
        for o in request.existing_open_shifts
    )
    for interval in intervals:
        if interval is None:
            continue
        first, last = grid.covered(interval)
        for slot in range(first, last):
            coverage[slot] += 1
    return coverage


def day_bounds(grid: SlotGrid, request: ScheduleRequest) -> dict[str, tuple[int, int]]:
    """Return the slots ``[first, last)`` of every local date of the period."""
    tz = request.timezone
    return {
        day: (
            grid.index(to_instant(day, "00:00", tz)),
            grid.index(to_instant(add_days(day, 1), "00:00", tz)),
        )
        for day in request.period.dates()
    }


def day_envelopes(
    grid: SlotGrid, demand: list[int], request: ScheduleRequest
) -> dict[str, tuple[int, int]]:
    """Return the slots ``[first, last)`` between a date's first and last demand.

    The first slot is the date's first slot with demand; the end follows the demand that
    continues past midnight. Dates without demand are left out.

    Args:
        grid: The slot grid of the request.
        demand: Headcount per slot, shape ``# (slots,)``.
        request: The validated planning request.

    Returns:
        The envelope per ISO date.
    """
    envelopes: dict[str, tuple[int, int]] = {}
    for day, (first, last) in day_bounds(grid, request).items():
        positive = [slot for slot in range(first, last) if demand[slot] > 0]
        if not positive:
            continue
        end = positive[-1] + 1
        while end < grid.count and demand[end] > 0:
            end += 1
        envelopes[day] = (positive[0], end)
    return envelopes
