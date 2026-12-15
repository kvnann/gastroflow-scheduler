"""Coverage metrics of a plan."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gastroflow_scheduler.contract import Summary, UnfilledSlot, WorkerSummary
from gastroflow_scheduler.demand import day_bounds
from gastroflow_scheduler.timeutil import local_date_time, shift_interval

if TYPE_CHECKING:
    from collections.abc import Sequence

    from gastroflow_scheduler.contract import ResultShift, ScheduleRequest
    from gastroflow_scheduler.demand import SlotGrid

# The result schema accepts at most this many unfilled runs.
_MAX_UNFILLED = 1000


def net_minutes(request: ScheduleRequest, shift: ResultShift) -> int:
    """Return the working minutes of a shift: its real span minus the planned break."""
    interval = shift_interval(shift.date, shift.start_time, shift.end_time, request.timezone)
    return 0 if interval is None else max(0, interval.minutes - shift.planned_break_minutes)


def assigned_coverage(
    request: ScheduleRequest, grid: SlotGrid, shifts: Sequence[ResultShift]
) -> list[int]:
    """Count the people the assigned shifts put on each slot (breaks included)."""
    coverage = [0] * grid.count  # (slots,) people
    for shift in shifts:
        if shift.assignee_member_id is None:
            continue
        interval = shift_interval(shift.date, shift.start_time, shift.end_time, request.timezone)
        if interval is None:
            continue
        first, last = grid.covered(interval)
        for slot in range(first, last):
            coverage[slot] += 1
    return coverage


def missing_per_slot(demand: list[int], fixed_cover: list[int], assigned: list[int]) -> list[int]:
    """Return the people still missing in each slot, shape ``# (slots,)``."""
    return [max(0, d - f - a) for d, f, a in zip(demand, fixed_cover, assigned, strict=True)]


def build(
    request: ScheduleRequest,
    grid: SlotGrid,
    demand: list[int],
    fixed_cover: list[int],
    shifts: Sequence[ResultShift],
) -> Summary:
    """Summarise coverage and planned minutes.

    Coverage counts fixed shifts, existing open shifts and assigned generated shifts; generated
    open shifts do not count. ``unfilled`` lists maximal runs with a constant missing count
    within one local date.

    Args:
        request: The validated planning request.
        grid: The slot grid of the request.
        demand: Headcount per slot, shape ``# (slots,)``.
        fixed_cover: People already covering each slot, shape ``# (slots,)``.
        shifts: The plan; only assigned shifts count.

    Returns:
        The summary of the result.
    """
    assigned = assigned_coverage(request, grid, shifts)
    missing = missing_per_slot(demand, fixed_cover, assigned)
    slot_minutes = grid.slot_minutes
    demand_minutes = sum(demand) * slot_minutes
    covered_minutes = demand_minutes - sum(missing) * slot_minutes
    permille = 1000 if demand_minutes == 0 else 1000 * covered_minutes // demand_minutes

    unfilled: list[UnfilledSlot] = []
    for date, (first, last) in day_bounds(grid, request).items():
        slot = first
        while slot < last:
            count = missing[slot]
            if count == 0:
                slot += 1
                continue
            end = slot
            while end < last and missing[end] == count:
                end += 1
            _, start_time = local_date_time(grid.instant(slot), request.timezone)
            _, end_time = local_date_time(grid.instant(end), request.timezone)
            unfilled.append(
                UnfilledSlot(date=date, start_time=start_time, end_time=end_time, missing=count)
            )
            slot = end

    planned: dict[str, int] = {w.member_id: 0 for w in request.workers}
    for shift in shifts:
        if shift.assignee_member_id in planned:
            planned[shift.assignee_member_id] += net_minutes(request, shift)
    workers = [
        WorkerSummary(
            member_id=w.member_id,
            planned_minutes=planned[w.member_id],
            target_minutes=sum(b.target_minutes for b in w.weeks),
        )
        for w in request.workers
    ]
    return Summary(
        demand_minutes=demand_minutes,
        covered_minutes=covered_minutes,
        coverage_permille=permille,
        unfilled=unfilled[:_MAX_UNFILLED],
        workers=workers,
    )
