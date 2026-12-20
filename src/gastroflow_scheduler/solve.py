"""Orchestration: build candidates and the model, solve, re-check, add open shifts."""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING

from ortools.sat.python import cp_model

from gastroflow_scheduler import legality, open_shifts, summary
from gastroflow_scheduler.candidates import day_candidates, worker_candidates
from gastroflow_scheduler.contract import (
    Legality,
    ResultError,
    ResultShift,
    ScheduleRequest,
    ScheduleResult,
)
from gastroflow_scheduler.demand import build_demand, fixed_coverage
from gastroflow_scheduler.model import BuiltModel, build_model

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

PREPARING_PERCENT = 5
SOLVING_FIRST_PERCENT = 10
SOLVING_LAST_PERCENT = 90
CHECKING_PERCENT = 95
TICK_SECONDS = 2.0
_MAX_MESSAGE = 500


class _Progress:
    """Reports the solving phase by elapsed time, from solver callbacks and a timer."""

    def __init__(
        self, report: Callable[[str, int], None] | None, started: float, limit_seconds: float
    ) -> None:
        self._report = report
        self._started = started
        self._limit = max(limit_seconds, 1.0)
        self._last = SOLVING_FIRST_PERCENT - 1
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._tick, daemon=True)

    def emit(self) -> None:
        if self._report is None:
            return
        share = min(1.0, (time.monotonic() - self._started) / self._limit)
        percent = SOLVING_FIRST_PERCENT + int(
            share * (SOLVING_LAST_PERCENT - SOLVING_FIRST_PERCENT)
        )
        with self._lock:
            if percent <= self._last:
                return
            self._last = percent
            self._report("solving", percent)

    def _tick(self) -> None:
        while not self._stop.wait(TICK_SECONDS):
            self.emit()

    def __enter__(self) -> _Progress:
        if self._report is not None:
            self._report("solving", SOLVING_FIRST_PERCENT)
            self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join()


class _Callback(cp_model.CpSolverSolutionCallback):
    def __init__(self, progress: _Progress) -> None:
        super().__init__()
        self._progress = progress

    def on_solution_callback(self) -> None:
        self._progress.emit()


def _configure(
    request: ScheduleRequest, *, threads: int, deterministic: bool, budget_seconds: float
) -> cp_model.CpSolver:
    solver = cp_model.CpSolver()
    parameters = solver.parameters
    parameters.random_seed = request.options.random_seed
    if deterministic:
        parameters.num_workers = 1
        parameters.max_deterministic_time = float(request.options.time_limit_seconds)
    else:
        parameters.num_workers = threads
        parameters.max_time_in_seconds = budget_seconds
    return solver


def _run_solver(
    solver: cp_model.CpSolver, built: BuiltModel, progress: _Progress
) -> tuple[int, list[bool]]:
    with progress:
        status = solver.solve(built.model, _Callback(progress))
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return status, [False] * len(built.x)
    return status, [bool(solver.boolean_value(v)) for v in built.x]


def _error(request: ScheduleRequest, started: float, message: str) -> ScheduleResult:
    return ScheduleResult(
        schema_version=1,
        run_id=request.run_id,
        business_id=request.business_id,
        store_id=request.store_id,
        status="error",
        error=ResultError(code="SOLVER_ERROR", message=message[:_MAX_MESSAGE]),
        solve_seconds=time.monotonic() - started,
        shifts=[],
        summary=None,
        legality=Legality(checked_shift_count=0, dropped_assignments=0),
    )


def _solve(
    request: ScheduleRequest,
    started: float,
    threads: int,
    deterministic: bool,
    on_progress: Callable[[str, int], None] | None,
) -> ScheduleResult:
    if on_progress:
        on_progress("preparing", PREPARING_PERCENT)
    grid, demand = build_demand(request)
    fixed_cover = fixed_coverage(request, grid)
    days = day_candidates(request, grid, demand)
    candidates = worker_candidates(request, grid, days)
    built = build_model(request, grid, demand, fixed_cover, candidates)

    budget = max(1.0, request.options.time_limit_seconds - (time.monotonic() - started))
    limit = float(request.options.time_limit_seconds) if deterministic else budget
    progress = _Progress(on_progress, time.monotonic(), limit)
    solver = _configure(
        request, threads=threads, deterministic=deterministic, budget_seconds=budget
    )
    status, chosen = _run_solver(solver, built, progress)

    if on_progress:
        on_progress("checking", CHECKING_PERCENT)
    plan = [
        ResultShift(
            date=wc.candidate.date,
            start_time=wc.candidate.start,
            end_time=wc.candidate.end,
            planned_break_minutes=wc.break_minutes,
            assignee_member_id=request.workers[wc.worker_index].member_id,
        )
        for wc, taken in zip(candidates, chosen, strict=True)
        if taken
    ]
    plan, dropped = legality.enforce(request, plan)
    if dropped:
        logger.error(
            "legality re-check released assignments",
            extra={"run_id": request.run_id, "store_id": request.store_id, "dropped": dropped},
        )
    assigned = [s for s in plan if s.assignee_member_id is not None]
    missing = summary.missing_per_slot(
        demand, fixed_cover, summary.assigned_coverage(request, grid, assigned)
    )
    result_shifts = [*assigned, *open_shifts.from_uncovered(grid, missing, request)]
    result_shifts.sort(key=lambda s: (s.date, s.start_time, s.end_time, s.assignee_member_id or ""))
    solved = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    result_status = "no_solution"
    if solved:
        result_status = "optimal" if status == cp_model.OPTIMAL else "feasible"
    return ScheduleResult(
        schema_version=1,
        run_id=request.run_id,
        business_id=request.business_id,
        store_id=request.store_id,
        status=result_status,
        error=None,
        solve_seconds=time.monotonic() - started,
        shifts=result_shifts,
        summary=summary.build(request, grid, demand, fixed_cover, assigned),
        legality=Legality(checked_shift_count=len(plan), dropped_assignments=dropped),
    )


def solve(
    request: ScheduleRequest,
    *,
    threads: int,
    deterministic: bool,
    on_progress: Callable[[str, int], None] | None = None,
) -> ScheduleResult:
    """Plan the shifts of a request.

    Infeasible models and runs without a solution inside the time limit give ``no_solution``
    with the whole remaining demand as open shifts. An unexpected exception gives ``error``.

    Args:
        request: The validated planning request.
        threads: CP-SAT worker threads (ignored when ``deterministic``).
        deterministic: Use one worker and a deterministic time limit, for reproducible tests.
        on_progress: Called with ``(phase, percent)``; may be called from a timer thread.

    Returns:
        The result to publish.
    """
    started = time.monotonic()
    try:
        return _solve(request, started, threads, deterministic, on_progress)
    except Exception as error:
        # Type only: exception text can repeat request values (dates, budgets).
        logger.error("solver failed: %s", type(error).__name__, extra={"run_id": request.run_id})
        return _error(request, started, type(error).__name__)
