"""Candidate shifts per date and the subset each worker may legally work."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from gastroflow_scheduler.demand import SlotGrid, day_bounds, day_envelopes
from gastroflow_scheduler.labor import (
    LaborShift,
    MinorStatus,
    ShiftIndex,
    epoch_minutes,
    evaluate,
    make_entry,
    suggested_break_minutes,
)
from gastroflow_scheduler.timeutil import (
    add_days,
    iso_week_start,
    local_date_time,
    shift_interval,
)

if TYPE_CHECKING:
    from gastroflow_scheduler.contract import ScheduleRequest

CANDIDATES_PER_DATE = 600
# Starts and ends are offered this long around a change of demand, in minutes.
_REACH_MINUTES = 45
_CANDIDATE_ID = "candidate"


@dataclass(frozen=True, slots=True)
class Candidate:
    """A shift shape on one date; slots index the request's grid, the end is exclusive."""

    id: int
    date: str
    start: str
    end: str
    start_slot: int
    end_slot: int
    span_minutes: int


@dataclass(frozen=True, slots=True)
class WorkerCandidate:
    """A candidate one worker may take, with its smallest legal break."""

    worker_index: int
    candidate: Candidate
    break_minutes: int
    work_minutes: int


def _reachable(points: set[int], reach: int, *, backwards: bool) -> set[int]:
    sign = -1 if backwards else 1
    return {point + sign * step for point in points for step in range(reach + 1)}


def day_candidates(
    request: ScheduleRequest,
    grid: SlotGrid,
    demand: list[int],
    cap: int = CANDIDATES_PER_DATE,
) -> dict[str, list[Candidate]]:
    """Generate the candidate shifts of every date that has demand.

    Starts lie within 45 minutes after a point where demand rises (or the date's demand
    begins), ends within 45 minutes before a point where demand falls (or ends). Demand is
    positive in the first and last slot, the length is within the store's bounds. At most
    ``cap`` candidates per date are kept, ranked by covered demand, then start, then length.

    Args:
        request: The validated planning request.
        grid: The slot grid of the request.
        demand: Headcount per slot, shape ``# (slots,)``.
        cap: Largest number of candidates per date.

    Returns:
        Candidates per ISO date, sorted by start and end, with ids unique across dates.
    """
    slot = grid.slot_minutes
    reach = _REACH_MINUTES // slot
    min_slots = max(1, -(-request.store.min_shift_minutes // slot))
    max_slots = request.store.max_shift_minutes // slot
    prefix = [0]  # (slots + 1,) cumulative demand
    for headcount in demand:
        prefix.append(prefix[-1] + headcount)

    def level(index: int) -> int:
        return demand[index] if 0 <= index < grid.count else 0

    bounds = day_bounds(grid, request)
    walls: dict[int, tuple[str, str]] = {}

    def wall(index: int) -> tuple[str, str]:
        if index not in walls:
            walls[index] = local_date_time(grid.instant(index), request.timezone)
        return walls[index]

    result: dict[str, list[Candidate]] = {}
    next_id = 0
    for day, (first, last) in day_envelopes(grid, demand, request).items():
        day_start, day_end = bounds[day]
        rises = {first, *(i for i in range(first, day_end) if level(i) > level(i - 1))}
        falls = {last, *(i for i in range(first + 1, last + 1) if level(i - 1) > level(i))}
        starts = sorted(
            s
            for s in _reachable(rises, reach, backwards=False)
            if day_start <= s < day_end and level(s) > 0
        )
        ends = sorted(e for e in _reachable(falls, reach, backwards=True) if level(e - 1) > 0)
        ranked = sorted(
            (-(prefix[e] - prefix[s]), s, e - s)
            for s in starts
            for e in ends
            if min_slots <= e - s <= max_slots
        )
        kept: list[tuple[int, int]] = []
        for _, start, length in ranked:
            if len(kept) == cap:
                break
            end = start + length
            # A wall-clock time repeated by a fall-back change cannot name the later instant.
            interval = shift_interval(day, wall(start)[1], wall(end)[1], request.timezone)
            if interval is not None and (interval.start, interval.end) == (
                grid.instant(start),
                grid.instant(end),
            ):
                kept.append((start, end))
        built: list[Candidate] = []
        for start, end in sorted(kept):
            built.append(
                Candidate(
                    next_id, day, wall(start)[1], wall(end)[1], start, end, (end - start) * slot
                )
            )
            next_id += 1
        if built:
            result[day] = built
    return result


def worker_candidates(
    request: ScheduleRequest,
    grid: SlotGrid,
    day_candidates: dict[str, list[Candidate]],
) -> list[WorkerCandidate]:
    """Filter the candidates each worker may legally take.

    A candidate must lie inside an availability range of its date and pass the hard labor
    rules together with the worker's fixed shifts of all stores (same implementation as the
    legality check). The adult weekly value is a hard cap here, counting fixed shifts.

    Args:
        request: The validated planning request.
        grid: The slot grid of the request.
        day_candidates: Candidates per date from :func:`day_candidates`.

    Returns:
        The candidates in worker, date, start order; shape ``# (workers, candidates)`` as a
        sparse list.
    """
    rules = request.rules
    tz = request.timezone
    origin = epoch_minutes(grid.origin)
    result: list[WorkerCandidate] = []
    for worker_index, worker in enumerate(request.workers):
        status = MinorStatus(worker.adult_from, worker.relaxed_from)
        index = ShiftIndex(
            [
                LaborShift(
                    f.id,
                    f.store_id,
                    f.date,
                    f.start_time,
                    f.end_time,
                    f.planned_break_minutes,
                    f.time_zone,
                    f.rest_minutes,
                )
                for f in worker.fixed_shifts
            ]
        )
        for availability in sorted(worker.availability, key=lambda a: a.date):
            candidates = day_candidates.get(availability.date)
            if not candidates:
                continue
            day = availability.date
            ranges = []
            for window in availability.ranges:
                interval = shift_interval(day, window.start_time, window.end_time, tz)
                if interval is not None:
                    ranges.append((epoch_minutes(interval.start), epoch_minutes(interval.end)))
            minor = status.is_minor(day)
            daily_left = (
                rules.minor.max_daily_minutes if minor else rules.adult.max_daily_minutes
            ) - sum(e.work for e in index.range(day, day))
            week_start = iso_week_start(day)
            weekly_left = rules.adult.soft_weekly_minutes - sum(
                e.work for e in index.range(week_start, add_days(week_start, 6))
            )
            for candidate in candidates:
                start = origin + candidate.start_slot * grid.slot_minutes
                end = origin + candidate.end_slot * grid.slot_minutes
                if not any(lo <= start and end <= hi for lo, hi in ranges):
                    continue
                break_minutes = suggested_break_minutes(candidate.span_minutes, minor, rules)
                work = candidate.span_minutes - break_minutes
                if work > daily_left or (not minor and work > weekly_left):
                    continue
                shift = LaborShift(
                    _CANDIDATE_ID,
                    request.store_id,
                    day,
                    candidate.start,
                    candidate.end,
                    break_minutes,
                    tz,
                    request.store.rest_minutes,
                )
                if evaluate(make_entry(shift, start, end), index, status, rules):
                    continue
                result.append(WorkerCandidate(worker_index, candidate, break_minutes, work))
    return result
