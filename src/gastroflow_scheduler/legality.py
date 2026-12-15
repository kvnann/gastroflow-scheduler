"""Independent re-check of a plan with the same labor rules the backend applies."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from gastroflow_scheduler.contract import ResultShift
from gastroflow_scheduler.labor import (
    LaborShift,
    MinorStatus,
    ShiftIndex,
    epoch_minutes,
    evaluate,
    to_entry,
)
from gastroflow_scheduler.timeutil import add_days, iso_week_start, shift_interval

if TYPE_CHECKING:
    from collections.abc import Sequence

    from gastroflow_scheduler.contract import LaborRuleSet, ScheduleRequest, Worker

CODES = (
    "MAX_DAILY_MINUTES",
    "REST_PERIOD",
    "BREAK_TOO_SHORT",
    "OVERLAP",
    "MINOR_NIGHT",
    "MINOR_WEEKLY_MAX",
    "MINOR_MAX_DAYS",
    "UNAVAILABLE",
    "WEEKLY_LIMIT",
    "CONTRACT_MAX",
    "MINIJOB_BUDGET",
    "SPLIT_SHIFT",
)


@dataclass(frozen=True, slots=True)
class Issue:
    """A rule an assignment breaks."""

    code: str
    member_id: str
    date: str


def _labor_shift(request: ScheduleRequest, shift: ResultShift, identifier: str) -> LaborShift:
    return LaborShift(
        identifier,
        request.store_id,
        shift.date,
        shift.start_time,
        shift.end_time,
        shift.planned_break_minutes,
        request.timezone,
        request.store.rest_minutes,
    )


def _within_availability(request: ScheduleRequest, worker: Worker, shift: ResultShift) -> bool:
    interval = shift_interval(shift.date, shift.start_time, shift.end_time, request.timezone)
    if interval is None:
        return False
    start, end = epoch_minutes(interval.start), epoch_minutes(interval.end)
    for availability in worker.availability:
        if availability.date != shift.date:
            continue
        for window in availability.ranges:
            allowed = shift_interval(
                shift.date, window.start_time, window.end_time, request.timezone
            )
            if (
                allowed
                and epoch_minutes(allowed.start) <= start
                and end <= epoch_minutes(allowed.end)
            ):
                return True
    return False


class _Budgets:
    """Running totals of one worker's generated work against weekly and monthly limits.

    A shift that breaks a limit is not added, so only the shifts that tip a limit are reported.
    """

    def __init__(self, worker: Worker, fixed: ShiftIndex) -> None:
        self._fixed = fixed
        self._contract_max = {
            b.week_start: b.max_minutes for b in worker.weeks if b.max_minutes is not None
        }
        self._month_max = {
            m.month: m.max_minutes for m in worker.months if m.max_minutes is not None
        }
        self._weekly: dict[str, int] = {}
        self._contract: dict[str, int] = {}
        self._monthly: dict[str, int] = {}

    def charge(self, date: str, work: int, *, adult: bool, rules: LaborRuleSet) -> list[str]:
        codes: list[str] = []
        week = iso_week_start(date)
        if adult:
            if week not in self._weekly:
                self._weekly[week] = sum(e.work for e in self._fixed.range(week, add_days(week, 6)))
            if self._weekly[week] + work > rules.adult.soft_weekly_minutes:
                codes.append("WEEKLY_LIMIT")
            else:
                self._weekly[week] += work
        if not self._within(self._contract, self._contract_max, week, work):
            codes.append("CONTRACT_MAX")
        if not self._within(self._monthly, self._month_max, date[:7], work):
            codes.append("MINIJOB_BUDGET")
        return codes

    @staticmethod
    def _within(used: dict[str, int], limits: dict[str, int], key: str, work: int) -> bool:
        if key not in limits:
            return True
        if used.get(key, 0) + work > limits[key]:
            return False
        used[key] = used.get(key, 0) + work
        return True


def _member_issues(
    request: ScheduleRequest, worker: Worker, assigned: Sequence[tuple[int, ResultShift]]
) -> dict[int, list[str]]:
    """Return the broken codes per position for one worker's assigned shifts."""
    rules = request.rules
    status = MinorStatus(worker.adult_from, worker.relaxed_from)
    labor = {position: _labor_shift(request, s, f"result:{position}") for position, s in assigned}
    fixed = [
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
    index = ShiftIndex([*fixed, *labor.values()])
    fixed_index = ShiftIndex(fixed)
    found: dict[int, list[str]] = defaultdict(list)
    ordered = sorted(assigned, key=lambda item: (item[1].date, item[1].start_time, item[0]))

    budgets = _Budgets(worker, fixed_index)
    seen_dates: set[str] = set()
    for position, shift in ordered:
        entry = to_entry(labor[position])
        if entry is None:
            found[position].append("OVERLAP")
            continue
        found[position].extend(v.code for v in evaluate(entry, index, status, rules))
        if not _within_availability(request, worker, shift):
            found[position].append("UNAVAILABLE")
        if shift.date in seen_dates:
            found[position].append("SPLIT_SHIFT")
        seen_dates.add(shift.date)
        found[position].extend(
            budgets.charge(
                shift.date, entry.work, adult=not status.is_minor(shift.date), rules=rules
            )
        )
    return found


def _issues_by_position(
    request: ScheduleRequest, shifts: Sequence[ResultShift]
) -> list[tuple[int, str, list[str]]]:
    workers = {w.member_id: w for w in request.workers}
    grouped: dict[str, list[tuple[int, ResultShift]]] = defaultdict(list)
    for position, shift in enumerate(shifts):
        if shift.assignee_member_id is not None:
            grouped[shift.assignee_member_id].append((position, shift))
    result: list[tuple[int, str, list[str]]] = []
    for member_id in sorted(grouped):
        worker = workers.get(member_id)
        if worker is None:
            result.extend(
                (position, member_id, ["UNAVAILABLE"]) for position, _ in grouped[member_id]
            )
            continue
        for position, codes in _member_issues(request, worker, grouped[member_id]).items():
            if codes:
                result.append((position, member_id, codes))
    result.sort(key=lambda item: item[0])
    return result


def check_result(request: ScheduleRequest, shifts: Sequence[ResultShift]) -> list[Issue]:
    """List every rule the assigned shifts break; open shifts are not checked.

    Args:
        request: The validated planning request (rules, store, budgets, availability).
        shifts: The plan, including the worker's fixed shifts from the request as context.

    Returns:
        The issues in plan order; empty when the plan is legal.
    """
    return [
        Issue(code, member_id, shifts[position].date)
        for position, member_id, codes in _issues_by_position(request, shifts)
        for code in codes
    ]


def enforce(
    request: ScheduleRequest, shifts: Sequence[ResultShift]
) -> tuple[list[ResultShift], int]:
    """Turn assignments that break a rule into open shifts until the plan is clean.

    Each round releases the latest failing assignment of every affected worker, so a pair that
    conflicts only loses one of its two shifts.

    Args:
        request: The validated planning request.
        shifts: The plan to repair.

    Returns:
        The repaired plan, in the original order, and the number of released assignments.
    """
    plan = list(shifts)
    dropped = 0
    while True:
        latest: dict[str, int] = {}
        for position, member_id, _ in _issues_by_position(request, plan):
            latest[member_id] = position
        if not latest:
            return plan, dropped
        for position in latest.values():
            plan[position] = plan[position].model_copy(update={"assignee_member_id": None})
            dropped += 1
