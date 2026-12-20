from datetime import timedelta

from support import MakeRequest

from gastroflow_scheduler.contract import ScheduleRequest
from gastroflow_scheduler.demand import SlotGrid, build_demand
from gastroflow_scheduler.open_shifts import from_uncovered
from gastroflow_scheduler.timeutil import to_instant

MONDAY = "2027-01-04"


def _marked(
    request: ScheduleRequest, runs: list[tuple[str, str, int]]
) -> tuple[SlotGrid, list[int]]:
    grid, _ = build_demand(request)
    uncovered = [0] * grid.count
    for start, end, missing in runs:
        first = grid.index(to_instant(MONDAY, start, request.timezone))
        last = grid.index(to_instant(MONDAY, end, request.timezone))
        for slot in range(first, last):
            uncovered[slot] = missing
    return grid, uncovered


def _shapes(shifts: list) -> list[tuple[str, str]]:
    return [(s.start_time, s.end_time) for s in shifts]


def test_layers_split_by_maximum_and_follow_the_missing_count(make_request: MakeRequest) -> None:
    request = make_request({MONDAY: [("08:00", "14:00", 1)]}, min_shift=120, max_shift=180)
    origin = to_instant(MONDAY, "08:00", request.timezone)
    grid = SlotGrid(origin, 60, 6)
    shifts = from_uncovered(grid, [0, 2, 2, 1, 1, 0], request)
    assert _shapes(shifts) == [("09:00", "11:00"), ("09:00", "11:00"), ("11:00", "13:00")]
    assert all(s.assignee_member_id is None and s.planned_break_minutes == 0 for s in shifts)
    assert all(s.date == MONDAY for s in shifts)


def test_a_long_run_is_split_into_equal_parts(make_request: MakeRequest) -> None:
    request = make_request({MONDAY: [("05:00", "00:00", 1)]}, min_shift=240, max_shift=600)
    grid, uncovered = _marked(request, [("06:00", "20:00", 1)])
    shifts = from_uncovered(grid, uncovered, request)
    assert _shapes(shifts) == [("06:00", "13:00"), ("13:00", "20:00")]
    assert [s.planned_break_minutes for s in shifts] == [30, 30]


def test_a_short_gap_is_extended_inside_the_demand_envelope(make_request: MakeRequest) -> None:
    request = make_request({MONDAY: [("08:00", "16:00", 1)]}, min_shift=240, max_shift=600)
    grid, uncovered = _marked(request, [("15:00", "16:00", 1)])
    assert _shapes(from_uncovered(grid, uncovered, request)) == [("12:00", "16:00")]
    grid, uncovered = _marked(request, [("10:00", "11:00", 1)])
    assert _shapes(from_uncovered(grid, uncovered, request)) == [("10:00", "14:00")]


def test_nothing_missing_gives_no_open_shifts(make_request: MakeRequest) -> None:
    request = make_request({MONDAY: [("08:00", "16:00", 1)]})
    grid, uncovered = _marked(request, [])
    assert from_uncovered(grid, uncovered, request) == []
    assert timedelta(minutes=grid.slot_minutes)
