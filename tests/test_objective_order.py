from support import MakeRequest, all_day, make_worker

from gastroflow_scheduler.contract import ScheduleRequest, ScheduleResult
from gastroflow_scheduler.solve import solve

MONDAY = "2027-01-04"
TUESDAY = "2027-01-05"
MORNING = [("10:00", "14:00", 1)]


def _run(request: ScheduleRequest) -> ScheduleResult:
    result = solve(request, threads=1, deterministic=True)
    assert result.status == "optimal"
    return result


def _target(worker: dict, minutes: int) -> dict:
    worker["weeks"] = [{"weekStart": MONDAY, "targetMinutes": minutes, "maxMinutes": None}]
    return worker


def _assigned(result: ScheduleResult) -> list[tuple[str, str | None]]:
    return [(s.date, s.assignee_member_id) for s in result.shifts if s.assignee_member_id]


def test_coverage_beats_staying_at_target(make_request: MakeRequest) -> None:
    worker = _target(make_worker(1, all_day(MONDAY, TUESDAY)), 240)
    result = _run(make_request({MONDAY: MORNING, TUESDAY: MORNING}, [worker]))
    assert {date for date, _ in _assigned(result)} == {MONDAY, TUESDAY}
    assert result.summary is not None
    assert result.summary.coverage_permille == 1000


def test_worker_below_target_gets_the_shift(make_request: MakeRequest) -> None:
    first = _target(make_worker(1, all_day(MONDAY)), 240)
    second = _target(make_worker(2, all_day(MONDAY, TUESDAY)), 240)
    result = _run(make_request({MONDAY: MORNING, TUESDAY: MORNING}, [second, first]))
    assert dict(_assigned(result)) == {MONDAY: first["memberId"], TUESDAY: second["memberId"]}


def test_one_long_shift_beats_two_short_ones(make_request: MakeRequest) -> None:
    workers = [make_worker(1, all_day(MONDAY)), make_worker(2, all_day(MONDAY))]
    result = _run(make_request({MONDAY: [("08:00", "16:00", 1)]}, workers))
    assert len(_assigned(result)) == 1


def test_previous_shift_is_reproduced(make_request: MakeRequest) -> None:
    first = make_worker(1, all_day(MONDAY))
    second = make_worker(2, all_day(MONDAY))
    second["previousShifts"] = [{"date": MONDAY, "startTime": "10:00", "endTime": "14:00"}]
    result = _run(make_request({MONDAY: MORNING}, [first, second]))
    assert _assigned(result) == [(MONDAY, second["memberId"])]
    assert (result.shifts[0].start_time, result.shifts[0].end_time) == ("10:00", "14:00")
