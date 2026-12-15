import random

import pytest
from support import MakeRequest, all_day, make_fixed, make_worker, with_month_budget

from gastroflow_scheduler.contract import ScheduleRequest
from gastroflow_scheduler.legality import check_result
from gastroflow_scheduler.solve import solve

DAYS = [f"2027-01-{day:02d}" for day in range(4, 11)]
MONDAY = DAYS[0]


def _limit(request: ScheduleRequest, seconds: int = 5) -> ScheduleRequest:
    options = request.options.model_copy(update={"time_limit_seconds": seconds})
    return request.model_copy(update={"options": options})


def _solve(request: ScheduleRequest) -> tuple[str, int]:
    result = solve(_limit(request), threads=1, deterministic=True)
    assert result.status != "error", result.error
    assert check_result(request, result.shifts) == []
    return result.status, result.summary.coverage_permille if result.summary else -1


def test_nobody_available_gives_only_open_shifts(make_request: MakeRequest) -> None:
    demand = {MONDAY: [("10:00", "16:00", 2)]}
    request = make_request(demand, [make_worker(1, {}), make_worker(2, {})])
    result = solve(_limit(request), threads=1, deterministic=True)
    assert result.status in ("optimal", "no_solution")
    assert result.summary is not None
    assert result.summary.coverage_permille == 0
    assert result.shifts
    assert all(s.assignee_member_id is None for s in result.shifts)


def test_used_up_budgets_give_only_open_shifts(make_request: MakeRequest) -> None:
    workers = [make_worker(n, all_day(MONDAY)) for n in (1, 2)]
    for worker in workers:
        worker["weeks"] = [{"weekStart": MONDAY, "targetMinutes": 0, "maxMinutes": 0}]
    request = with_month_budget(make_request({MONDAY: [("10:00", "16:00", 2)]}, workers), 0)
    result = solve(_limit(request), threads=1, deterministic=True)
    assert result.status in ("optimal", "no_solution")
    assert all(s.assignee_member_id is None for s in result.shifts)
    assert result.summary is not None
    assert result.summary.coverage_permille == 0


def test_fixed_shifts_that_already_break_a_minor_limit_give_that_minor_nothing(
    make_request: MakeRequest,
) -> None:
    fixed = [make_fixed(n, day, "08:00", "17:00") for n, day in enumerate(DAYS[:6])]
    minor = make_worker(1, all_day(DAYS[6]), fixed_shifts=fixed, adult_from="2030-01-01")
    request = make_request({DAYS[6]: [("10:00", "16:00", 1)]}, [minor])
    result = solve(_limit(request), threads=1, deterministic=True)
    assert result.status != "error"
    assert all(s.assignee_member_id is None for s in result.shifts)
    assert result.shifts


def _random_request(make_request: MakeRequest, seed: int) -> ScheduleRequest:
    rng = random.Random(seed)  # noqa: S311
    demand = {}
    for day in rng.sample(DAYS, rng.randint(1, 7)):
        windows = []
        for _ in range(rng.randint(1, 2)):
            start = rng.randint(5, 18)
            windows.append(
                (
                    f"{start:02d}:00",
                    f"{min(23, start + rng.randint(3, 9)):02d}:00",
                    rng.randint(1, 3),
                )
            )
        demand[day] = windows
    workers = []
    for number in range(1, rng.randint(1, 6) + 1):
        availability = {
            day: [
                (
                    f"{(start := rng.randint(5, 12)):02d}:00",
                    f"{min(23, start + rng.randint(4, 12)):02d}:00",
                )
            ]
            for day in rng.sample(DAYS, rng.randint(0, 7))
        }
        minor = rng.random() < 0.25
        fixed = [
            make_fixed(number * 10 + n, rng.choice(DAYS), "09:00", "14:00")
            for n in range(rng.randint(0, 6) if rng.random() < 0.3 else 0)
        ]
        worker = make_worker(
            number,
            availability,
            fixed_shifts=fixed,
            adult_from="2030-01-01" if minor else None,
        )
        worker["weeks"] = [
            {
                "weekStart": MONDAY,
                "targetMinutes": rng.choice([0, 600, 1200, 2400]),
                "maxMinutes": rng.choice([None, 0, 600, 1500]),
            }
        ]
        workers.append(worker)
    request = make_request(demand, workers, min_shift=rng.choice([120, 240]))
    return with_month_budget(request, rng.choice([None, 0, 500, 1500]))


@pytest.mark.parametrize("seed", range(50))
def test_random_small_requests_never_error_and_stay_legal(
    make_request: MakeRequest, seed: int
) -> None:
    request = _random_request(make_request, seed)
    result = solve(_limit(request), threads=1, deterministic=True)
    assert result.status != "error", result.error
    assert check_result(request, result.shifts) == []
    assert result.legality.dropped_assignments == 0


def test_progress_reports_the_three_phases_in_order(make_request: MakeRequest) -> None:
    request = make_request({MONDAY: [("10:00", "14:00", 1)]}, [make_worker(1, all_day(MONDAY))])
    seen: list[tuple[str, int]] = []
    solve(request, threads=1, deterministic=True, on_progress=lambda p, n: seen.append((p, n)))
    phases = [phase for phase, _ in seen]
    assert phases[0] == "preparing"
    assert phases[-1] == "checking"
    assert set(phases) == {"preparing", "solving", "checking"}
    percents = [percent for _, percent in seen]
    assert percents == sorted(percents)
    assert percents[0] == 5
    assert percents[-1] == 95
