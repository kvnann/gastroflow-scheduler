"""Builders shared by the scheduler tests."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gastroflow_scheduler.contract import ScheduleRequest
    from gastroflow_scheduler.demand import SlotGrid

MakeRequest = Callable[..., "ScheduleRequest"]

STORE_ID = "00000000-0000-7000-8000-000000000003"


def _uuid(kind: int, number: int) -> str:
    return f"00000000-0000-7000-8000-{kind:04d}{number:08d}"


def make_worker(
    number: int,
    availability: dict[str, list[tuple[str, str]]] | None = None,
    fixed_shifts: list[dict] | None = None,
    adult_from: str | None = None,
    relaxed_from: str | None = None,
    months: tuple[str, ...] = ("2027-01",),
) -> dict:
    """Worker payload with no budgets; availability maps a date to (start, end) ranges."""
    return {
        "memberId": _uuid(1, number),
        "adultFrom": adult_from,
        "relaxedFrom": relaxed_from,
        "employmentType": "full_time",
        "weeks": [],
        "months": [{"month": month, "maxMinutes": None} for month in months],
        "availability": [
            {"date": day, "ranges": [{"startTime": s, "endTime": e} for s, e in ranges]}
            for day, ranges in (availability or {}).items()
        ],
        "fixedShifts": fixed_shifts or [],
        "previousShifts": [],
    }


def make_fixed(
    number: int,
    date: str,
    start: str,
    end: str,
    *,
    own: bool = False,
    break_minutes: int = 0,
    rest_minutes: int = 660,
    time_zone: str = "Europe/Berlin",
) -> dict:
    return {
        "id": _uuid(2, number),
        "storeId": STORE_ID if own else _uuid(3, 99),
        "date": date,
        "startTime": start,
        "endTime": end,
        "plannedBreakMinutes": break_minutes,
        "timeZone": time_zone,
        "restMinutes": rest_minutes,
    }


def day_slots(grid: SlotGrid, request: ScheduleRequest, date: str) -> tuple[int, int]:
    """First slot of a local date and the first slot of the next date."""
    from gastroflow_scheduler.timeutil import add_days, to_instant  # noqa: PLC0415

    return (
        grid.index(to_instant(date, "00:00", request.timezone)),
        grid.index(to_instant(add_days(date, 1), "00:00", request.timezone)),
    )


def all_day(*dates: str) -> dict[str, list[tuple[str, str]]]:
    """Availability for whole dates."""
    return {day: [("00:00", "00:00")] for day in dates}


def choose(request: ScheduleRequest) -> list:
    """Build and solve the model of a request; return the chosen worker candidates."""
    from ortools.sat.python import cp_model  # noqa: PLC0415

    from gastroflow_scheduler.candidates import day_candidates, worker_candidates  # noqa: PLC0415
    from gastroflow_scheduler.demand import build_demand, fixed_coverage  # noqa: PLC0415
    from gastroflow_scheduler.model import build_model  # noqa: PLC0415

    grid, demand = build_demand(request)
    days = day_candidates(request, grid, demand)
    wcs = worker_candidates(request, grid, days)
    built = build_model(request, grid, demand, fixed_coverage(request, grid), wcs)
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1
    solver.parameters.max_deterministic_time = 20.0
    status = solver.solve(built.model)
    assert status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    return [wc for wc, v in zip(wcs, built.x, strict=True) if solver.boolean_value(v)]


def with_month_budget(request: ScheduleRequest, minutes: int | None) -> ScheduleRequest:
    """Copy of the request where every worker has the given maximum in every month."""
    workers = [
        worker.model_copy(
            update={
                "months": [m.model_copy(update={"max_minutes": minutes}) for m in worker.months]
            }
        )
        for worker in request.workers
    ]
    return request.model_copy(update={"workers": workers})
