from support import MakeRequest, day_slots, make_fixed, make_worker

from gastroflow_scheduler.demand import build_demand, day_envelopes, fixed_coverage
from gastroflow_scheduler.timeutil import to_instant

MONDAY = "2027-01-04"
TUESDAY = "2027-01-05"


def test_windows_add_up_per_slot(make_request: MakeRequest) -> None:
    request = make_request({MONDAY: [("10:00", "14:00", 2), ("14:00", "22:00", 3)]})
    grid, demand = build_demand(request)
    first, last = day_slots(grid, request, MONDAY)
    assert len(demand) == grid.count
    assert sum(1 for n in demand[first:last] if n == 2) == 16
    assert sum(1 for n in demand[first:last] if n == 3) == 32
    assert sum(demand) == 16 * 2 + 32 * 3


def test_slot_grid_round_trips(make_request: MakeRequest) -> None:
    request = make_request({MONDAY: [("10:00", "11:00", 1)]})
    grid, demand = build_demand(request)
    instant = to_instant(MONDAY, "10:00", request.timezone)
    index = grid.index(instant)
    assert grid.instant(index) == instant
    assert demand[index] == 1
    assert demand[index - 1] == 0
    assert demand[index + 3] == 1
    assert demand[index + 4] == 0


def test_window_crossing_midnight_adds_to_the_next_dates_window(make_request: MakeRequest) -> None:
    friday, saturday = "2027-01-08", "2027-01-09"
    request = make_request({friday: [("22:00", "02:00", 1)], saturday: [("01:00", "03:00", 1)]})
    grid, demand = build_demand(request)
    start = grid.index(to_instant(saturday, "00:00", request.timezone))
    assert demand[start : start + 12] == [1] * 4 + [2] * 4 + [1] * 4
    assert demand[start - 8 : start] == [1] * 8
    assert sum(demand) == 24


def test_spring_forward_day_has_92_slots(make_request: MakeRequest) -> None:
    request = make_request(
        {"2026-03-29": [("00:00", "00:00", 1)]},
        period_from="2026-03-23",
        period_to="2026-03-29",
        months=("2026-03",),
    )
    _, demand = build_demand(request)
    assert sum(demand) == 92


def test_fall_back_day_has_100_slots(make_request: MakeRequest) -> None:
    request = make_request(
        {"2026-10-25": [("00:00", "00:00", 1)]},
        period_from="2026-10-19",
        period_to="2026-10-25",
        months=("2026-10",),
    )
    _, demand = build_demand(request)
    assert sum(demand) == 100


def test_fixed_coverage_counts_this_stores_shifts_and_open_shifts(
    make_request: MakeRequest,
) -> None:
    own = make_fixed(1, MONDAY, "10:00", "12:00", own=True)
    other_store = make_fixed(2, MONDAY, "10:00", "12:00")
    worker = make_worker(1, fixed_shifts=[own, other_store])
    open_shift = {
        "date": MONDAY,
        "startTime": "11:00",
        "endTime": "13:00",
        "plannedBreakMinutes": 0,
    }
    request = make_request({MONDAY: [("10:00", "13:00", 3)]}, [worker], open_shifts=[open_shift])
    grid, _ = build_demand(request)
    coverage = fixed_coverage(request, grid)
    start = grid.index(to_instant(MONDAY, "10:00", request.timezone))
    assert coverage[start : start + 12] == [1] * 4 + [2] * 4 + [1] * 4
    assert sum(coverage) == 8 + 8


def test_day_envelope_spans_first_to_last_positive_slot(make_request: MakeRequest) -> None:
    request = make_request(
        {
            MONDAY: [("08:00", "11:00", 1), ("17:00", "22:00", 2)],
            "2027-01-08": [("22:00", "02:00", 1)],
        }
    )
    grid, demand = build_demand(request)
    envelopes = day_envelopes(grid, demand, request)
    assert envelopes[MONDAY] == (
        grid.index(to_instant(MONDAY, "08:00", request.timezone)),
        grid.index(to_instant(MONDAY, "22:00", request.timezone)),
    )
    assert TUESDAY not in envelopes
    friday = envelopes["2027-01-08"]
    assert friday[1] == grid.index(to_instant("2027-01-09", "02:00", request.timezone))
