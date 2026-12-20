"""CP-SAT model: which worker takes which candidate shift."""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ortools.sat.python import cp_model

from gastroflow_scheduler.labor import LaborShift, MinorStatus, ShiftIndex
from gastroflow_scheduler.objective import ObjectiveTerms, build_objective
from gastroflow_scheduler.timeutil import add_days, iso_week_start

if TYPE_CHECKING:
    from collections.abc import Sequence

    from gastroflow_scheduler.candidates import WorkerCandidate
    from gastroflow_scheduler.contract import ScheduleRequest, Worker
    from gastroflow_scheduler.demand import SlotGrid


@dataclass(slots=True)
class BuiltModel:
    """The CP-SAT model with the decision variables needed to read a solution."""

    model: cp_model.CpModel
    x: list[cp_model.IntVar]  # (worker_candidates,) booleans, aligned with the input list
    worker_candidates: Sequence[WorkerCandidate]


def _fixed_index(worker: Worker) -> ShiftIndex:
    return ShiftIndex(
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


def _ceil_div(numerator: int, denominator: int) -> int:
    return -(-numerator // denominator)


class _Builder:
    def __init__(
        self,
        request: ScheduleRequest,
        grid: SlotGrid,
        demand: list[int],
        fixed_cover: list[int],
        worker_candidates: Sequence[WorkerCandidate],
    ) -> None:
        self.request = request
        self.grid = grid
        self.demand = demand
        self.fixed_cover = fixed_cover
        self.wcs = worker_candidates
        self.model = cp_model.CpModel()
        self.x = [self.model.new_bool_var(f"x{i}") for i in range(len(worker_candidates))]
        self.terms = ObjectiveTerms(shifts=list(self.x))
        # Workers are visited by member id so equal requests give equal models.
        self.order = sorted(range(len(request.workers)), key=lambda i: request.workers[i].member_id)
        self.by_worker: dict[int, list[int]] = defaultdict(list)
        for position, wc in enumerate(worker_candidates):
            self.by_worker[wc.worker_index].append(position)

    def work_sum(self, positions: Sequence[int]) -> cp_model.LinearExprT:
        return cp_model.LinearExpr.weighted_sum(
            [self.x[p] for p in positions], [self.wcs[p].work_minutes for p in positions]
        )

    def one_per_date(self, by_date: dict[str, list[int]]) -> None:
        for date in sorted(by_date):
            if len(by_date[date]) > 1:
                self.model.add_at_most_one([self.x[p] for p in by_date[date]])

    def rest(self, worker: Worker, by_date: dict[str, list[int]]) -> None:
        rules = self.request.rules
        status = MinorStatus(worker.adult_from, worker.relaxed_from)
        slot = self.grid.slot_minutes

        def limit_on(date: str) -> int:
            configured = max(rules.adult.rest_minutes.min, self.request.store.rest_minutes)
            if status.is_minor(date):
                return max(rules.minor.rest_minutes, configured)
            return configured

        for date in sorted(by_date):
            following = by_date.get(add_days(date, 1))
            if not following:
                continue
            slots_apart = _ceil_div(max(limit_on(date), limit_on(add_days(date, 1))), slot)
            later = sorted(following, key=lambda p: self.wcs[p].candidate.start_slot)
            starts = [self.wcs[p].candidate.start_slot for p in later]
            # prefix[k] is true when any of the first k+1 later candidates is chosen.
            prefix = [self.model.new_bool_var("") for _ in later]
            for k, position in enumerate(later):
                self.model.add_implication(self.x[position], prefix[k])
                if k:
                    self.model.add_implication(prefix[k - 1], prefix[k])
            for position in by_date[date]:
                reach = bisect_left(starts, self.wcs[position].candidate.end_slot + slots_apart)
                if reach:
                    self.model.add_at_most_one([self.x[position], prefix[reach - 1]])

    def weekly(self, worker: Worker, positions: Sequence[int]) -> None:
        rules = self.request.rules
        status = MinorStatus(worker.adult_from, worker.relaxed_from)
        fixed = _fixed_index(worker)
        weeks: dict[str, list[int]] = defaultdict(list)
        for p in positions:
            weeks[iso_week_start(self.wcs[p].candidate.date)].append(p)
        for week_start in sorted(weeks):
            members = weeks[week_start]
            fixed_week = fixed.range(week_start, add_days(week_start, 6))
            fixed_work = sum(e.work for e in fixed_week)
            dates = {self.wcs[p].candidate.date for p in members}
            if any(status.is_minor(d) for d in dates):
                self.model.add(
                    self.work_sum(members) <= max(0, rules.minor.max_weekly_minutes - fixed_work)
                )
                fixed_dates = {e.shift.date for e in fixed_week}
                new_days = [p for p in members if self.wcs[p].candidate.date not in fixed_dates]
                allowed = max(0, rules.minor.max_days_per_week - len(fixed_dates))
                self.model.add(cp_model.LinearExpr.sum([self.x[p] for p in new_days]) <= allowed)
            if any(not status.is_minor(d) for d in dates):
                self.model.add(
                    self.work_sum(members) <= max(0, rules.adult.soft_weekly_minutes - fixed_work)
                )

    def budgets(self, worker: Worker, positions: Sequence[int]) -> None:
        for budget in sorted(worker.weeks, key=lambda b: b.week_start):
            if budget.max_minutes is None:
                continue
            members = [
                p
                for p in positions
                if iso_week_start(self.wcs[p].candidate.date) == budget.week_start
            ]
            if members:
                self.model.add(self.work_sum(members) <= budget.max_minutes)
        for month in sorted(worker.months, key=lambda m: m.month):
            if month.max_minutes is None:
                continue
            members = [p for p in positions if self.wcs[p].candidate.date[:7] == month.month]
            if members:
                self.model.add(self.work_sum(members) <= month.max_minutes)

    def coverage(self) -> None:
        users: dict[int, list[int]] = defaultdict(list)
        for position, wc in enumerate(self.wcs):
            users[wc.candidate.id].append(position)
        slots: dict[int, list[cp_model.IntVar]] = defaultdict(list)
        spans: dict[int, tuple[int, int]] = {}
        for wc in self.wcs:
            spans[wc.candidate.id] = (wc.candidate.start_slot, wc.candidate.end_slot)
        for cid in sorted(users):
            count = self.model.new_int_var(0, len(users[cid]), f"y{cid}")
            self.model.add(count == cp_model.LinearExpr.sum([self.x[p] for p in users[cid]]))
            first, last = spans[cid]
            for t in range(first, last):
                slots[t].append(count)
        for t in sorted(slots):
            covering = cp_model.LinearExpr.sum(slots[t])
            need = max(0, self.demand[t] - self.fixed_cover[t])
            if need:
                under = self.model.new_int_var(0, need, f"under{t}")
                self.model.add(under + covering >= need)
                self.terms.uncovered.append(under)
            surplus = self.fixed_cover[t] - self.demand[t]
            over = self.model.new_int_var(0, len(slots[t]) * len(self.request.workers), f"over{t}")
            self.model.add(over >= covering + surplus)
            self.terms.over_covered.append(over)

    def targets(self, worker: Worker, positions: Sequence[int]) -> cp_model.LinearExprT | None:
        """Add the target deviation terms; return the shortfall of a worker with a target."""
        total_target = sum(b.target_minutes for b in worker.weeks)
        if total_target == 0:
            return None
        shortfall: list[cp_model.IntVar] = []
        for budget in sorted(worker.weeks, key=lambda b: b.week_start):
            members = [
                p
                for p in positions
                if iso_week_start(self.wcs[p].candidate.date) == budget.week_start
            ]
            if not members:
                continue
            planned = self.work_sum(members)
            below = self.model.new_int_var(0, budget.target_minutes, "")
            above = self.model.new_int_var(0, sum(self.wcs[p].work_minutes for p in members), "")
            self.model.add(below >= budget.target_minutes - planned)
            self.model.add(above >= planned - budget.target_minutes)
            self.terms.below_target.append(below)
            self.terms.above_target.append(above)
            shortfall.append(below)
        return cp_model.LinearExpr.sum(shortfall) if shortfall else None

    def fairness(
        self, shortfalls: list[cp_model.LinearExprT], flexible: list[cp_model.LinearExprT]
    ) -> None:
        if shortfalls:
            largest = self.model.new_int_var(
                0,
                sum(b.target_minutes for w in self.request.workers for b in w.weeks),
                "shortfall_max",
            )
            for value in shortfalls:
                self.model.add(largest >= value)
            self.terms.shortfall_max = largest
        if len(flexible) > 1:
            ceiling = sum(wc.work_minutes for wc in self.wcs)
            high = self.model.new_int_var(0, ceiling, "planned_max")
            low = self.model.new_int_var(0, ceiling, "planned_min")
            for value in flexible:
                self.model.add(high >= value)
                self.model.add(low <= value)
            self.terms.spread = high - low

    def stability(self, worker_index: int) -> None:
        worker = self.request.workers[worker_index]
        wanted = {(p.date, p.start_time, p.end_time) for p in worker.previous_shifts}
        if not wanted:
            return
        for position in self.by_worker.get(worker_index, []):
            c = self.wcs[position].candidate
            if (c.date, c.start, c.end) in wanted:
                self.terms.reproduced.append(self.x[position])
                self.model.add_hint(self.x[position], 1)

    def build(self) -> BuiltModel:
        shortfalls: list[cp_model.LinearExprT] = []
        flexible: list[cp_model.LinearExprT] = []
        for index in self.order:
            positions = self.by_worker.get(index)
            if not positions:
                continue
            worker = self.request.workers[index]
            by_date: dict[str, list[int]] = defaultdict(list)
            for p in positions:
                by_date[self.wcs[p].candidate.date].append(p)
            self.one_per_date(by_date)
            self.rest(worker, by_date)
            self.weekly(worker, positions)
            self.budgets(worker, positions)
            shortfall = self.targets(worker, positions)
            if shortfall is not None:
                shortfalls.append(shortfall)
            elif sum(b.target_minutes for b in worker.weeks) == 0:
                flexible.append(self.work_sum(positions))
            self.stability(index)
        self.coverage()
        self.fairness(shortfalls, flexible)
        self.model.minimize(build_objective(self.terms, self.grid.slot_minutes))
        return BuiltModel(self.model, self.x, self.wcs)


def build_model(
    request: ScheduleRequest,
    grid: SlotGrid,
    demand: list[int],
    fixed_cover: list[int],
    worker_candidates: Sequence[WorkerCandidate],
) -> BuiltModel:
    """Build the assignment model.

    One boolean per worker candidate. Hard constraints: one shift per worker and date, rest
    between neighbouring dates (which also forbids overlaps), the weekly and daily-count limits
    of minors, the adult weekly cap, the contract maximum per week and the Minijob maximum per
    month. A budget that is already used up fixes the affected booleans to 0. Coverage is soft:
    uncovered and surplus person-slots are penalised in the objective.

    Args:
        request: The validated planning request.
        grid: The slot grid of the request.
        demand: Headcount per slot, shape ``# (slots,)``.
        fixed_cover: People already covering each slot, shape ``# (slots,)``.
        worker_candidates: Candidates each worker may take, from ``worker_candidates``.

    Returns:
        The model and its decision variables.
    """
    return _Builder(request, grid, demand, fixed_cover, worker_candidates).build()
