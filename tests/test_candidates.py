from support import MakeRequest, make_fixed, make_worker

from gastroflow_scheduler.candidates import Candidate, day_candidates, worker_candidates
from gastroflow_scheduler.contract import ScheduleRequest
from gastroflow_scheduler.demand import SlotGrid, build_demand
from gastroflow_scheduler.timeutil import minutes_of_day

MONDAY = "2027-01-04"
TUESDAY = "2027-01-05"
STARTS = {"08:00", "08:15", "08:30", "08:45", "11:00", "11:15", "11:30", "11:45"}
ENDS = {"13:15", "13:30", "13:45", "14:00", "15:15", "15:30", "15:45", "16:00"}
LUNCH_AND_DAY = [("11:00", "14:00", 2), ("08:00", "16:00", 1)]
EVENING = [("10:00", "23:00", 1), ("12:00", "20:00", 1), ("14:00", "22:00", 1)]


def _all_day(*dates: str) -> dict[str, list[tuple[str, str]]]:
    return {day: [("00:00", "00:00")] for day in dates}


def _setup(
    make_request: MakeRequest, demand: dict, workers: list[dict]
) -> tuple[ScheduleRequest, SlotGrid, list[int], dict[str, list[Candidate]]]:
    request = make_request(demand, workers)
    grid, curve = build_demand(request)
    days = day_candidates(request, grid, curve)
    return request, grid, curve, days


def test_candidates_start_after_demand_rises_and_end_before_it_falls(
    make_request: MakeRequest,
) -> None:
    _, _, _, days = _setup(make_request, {MONDAY: LUNCH_AND_DAY}, [])
    assert list(days) == [MONDAY]
    candidates = days[MONDAY]
    assert candidates
    assert {c.start for c in candidates} == STARTS
    assert {c.end for c in candidates} == ENDS
    assert all(240 <= c.span_minutes <= 480 for c in candidates)
    assert all(c.end_slot - c.start_slot == c.span_minutes // 15 for c in candidates)
    assert len({c.id for c in candidates}) == len(candidates)


def test_ids_are_unique_across_dates(make_request: MakeRequest) -> None:
    _, _, _, days = _setup(make_request, {MONDAY: LUNCH_AND_DAY, TUESDAY: LUNCH_AND_DAY}, [])
    ids = [c.id for candidates in days.values() for c in candidates]
    assert len(ids) == len(set(ids))


def test_worker_gets_only_candidates_inside_availability(make_request: MakeRequest) -> None:
    worker = make_worker(1, {MONDAY: [("09:00", "17:00")]})
    request, grid, _, days = _setup(make_request, {MONDAY: LUNCH_AND_DAY}, [worker])
    result = worker_candidates(request, grid, days)
    assert result
    assert all(wc.worker_index == 0 for wc in result)
    assert all(wc.candidate.start >= "09:00" for wc in result)
    assert not any(wc.candidate.start == "08:00" for wc in result)


def test_worker_without_availability_gets_nothing(make_request: MakeRequest) -> None:
    worker = make_worker(1, {TUESDAY: [("00:00", "00:00")]})
    request, grid, _, days = _setup(make_request, {MONDAY: LUNCH_AND_DAY}, [worker])
    assert worker_candidates(request, grid, days) == []


def test_break_is_the_smallest_legal_one(make_request: MakeRequest) -> None:
    worker = make_worker(1, _all_day(MONDAY))
    request, grid, _, days = _setup(make_request, {MONDAY: LUNCH_AND_DAY}, [worker])
    result = worker_candidates(request, grid, days)
    for wc in result:
        assert wc.work_minutes == wc.candidate.span_minutes - wc.break_minutes
        assert wc.break_minutes == (0 if wc.candidate.span_minutes <= 360 else 30)
    assert {wc.break_minutes for wc in result} == {0, 30}


def test_minor_candidates_end_by_20_and_never_cross_midnight(make_request: MakeRequest) -> None:
    minor = make_worker(1, _all_day(MONDAY), adult_from="2029-06-01", relaxed_from="2027-06-01")
    demand = {MONDAY: EVENING}
    request, grid, _, days = _setup(make_request, demand, [minor])
    result = worker_candidates(request, grid, days)
    assert result
    assert all(minutes_of_day(wc.candidate.end) <= 20 * 60 for wc in result)
    assert all(wc.candidate.end > wc.candidate.start for wc in result)
    assert all(wc.work_minutes <= 480 for wc in result)


def test_relaxed_minor_may_work_until_22(make_request: MakeRequest) -> None:
    minor = make_worker(1, _all_day(MONDAY), adult_from="2029-06-01", relaxed_from="2026-06-01")
    demand = {MONDAY: EVENING}
    request, grid, _, days = _setup(make_request, demand, [minor])
    ends = [minutes_of_day(wc.candidate.end) for wc in worker_candidates(request, grid, days)]
    assert max(ends) == 22 * 60
    assert min(wc.candidate.start for wc in worker_candidates(request, grid, days)) >= "10:00"


def test_minor_with_five_working_days_gets_no_sixth(make_request: MakeRequest) -> None:
    days_off = ["2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08", "2027-01-09"]
    fixed = [
        make_fixed(n, day, "09:00", "13:00", break_minutes=0) for n, day in enumerate(days_off)
    ]
    minor = make_worker(
        1, _all_day(MONDAY), fixed, adult_from="2029-06-01", relaxed_from="2027-06-01"
    )
    request, grid, _, days = _setup(make_request, {MONDAY: LUNCH_AND_DAY}, [minor])
    assert worker_candidates(request, grid, days) == []


def test_minor_weekly_minutes_count_fixed_shifts_in_other_stores(make_request: MakeRequest) -> None:
    fixed = [
        make_fixed(n, day, "08:00", "17:00")
        for n, day in enumerate(["2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08"])
    ]
    minor = make_worker(
        1, _all_day(MONDAY), fixed, adult_from="2029-06-01", relaxed_from="2027-06-01"
    )
    request, grid, _, days = _setup(make_request, {MONDAY: LUNCH_AND_DAY}, [minor])
    result = worker_candidates(request, grid, days)
    assert result
    assert all(wc.work_minutes <= 2400 - 4 * 540 for wc in result)


def test_rest_period_after_a_late_shift_in_another_store(make_request: MakeRequest) -> None:
    late = make_fixed(1, MONDAY, "18:00", "02:00", break_minutes=30, rest_minutes=660)
    worker = make_worker(1, _all_day(TUESDAY), [late])
    demand = {TUESDAY: [("08:00", "20:00", 1), ("13:00", "20:00", 1)]}
    request, grid, _, days = _setup(make_request, demand, [worker])
    starts = {wc.candidate.start for wc in worker_candidates(request, grid, days)}
    assert starts
    assert min(starts) == "13:00"


def test_fixed_shift_on_the_same_date_limits_work_and_forbids_overlap(
    make_request: MakeRequest,
) -> None:
    fixed = make_fixed(1, MONDAY, "06:00", "11:00")
    worker = make_worker(1, _all_day(MONDAY), [fixed])
    request, grid, _, days = _setup(make_request, {MONDAY: LUNCH_AND_DAY}, [worker])
    result = worker_candidates(request, grid, days)
    assert result
    assert all(wc.work_minutes <= 300 for wc in result)
    assert all(wc.candidate.start >= "11:00" for wc in result)


def test_candidate_cap_keeps_the_best_and_is_deterministic(make_request: MakeRequest) -> None:
    windows = []
    for n in range(24):
        start = 6 * 60 + n * 45
        end = start + 45
        windows.append(
            (
                f"{start // 60 % 24:02d}:{start % 60:02d}",
                f"{end // 60 % 24:02d}:{end % 60:02d}",
                1 + n % 2,
            )
        )
    request = make_request({MONDAY: windows}, [], min_shift=60, max_shift=1200)
    grid, curve = build_demand(request)
    capped = day_candidates(request, grid, curve)[MONDAY]
    again = day_candidates(request, grid, curve)[MONDAY]
    everything = day_candidates(request, grid, curve, cap=100_000)[MONDAY]
    assert len(capped) == 600
    assert capped == again
    assert len(everything) > 600

    def rank(c: Candidate) -> tuple[int, int, int]:
        return (-sum(curve[c.start_slot : c.end_slot]), c.start_slot, c.span_minutes)

    best = sorted(everything, key=rank)[:600]
    key = lambda c: (c.date, c.start_slot, c.end_slot)  # noqa: E731
    assert sorted(map(key, capped)) == sorted(map(key, best))


def test_fall_back_day_candidates_name_real_instants(make_request: MakeRequest) -> None:
    from gastroflow_scheduler.timeutil import shift_interval  # noqa: PLC0415

    sunday = "2026-10-25"
    demand = {sunday: [("00:00", "00:00", 1), ("01:00", "06:00", 1)]}
    request = make_request(
        demand, [], period_from="2026-10-19", period_to="2026-10-25", months=("2026-10",)
    )
    grid, curve = build_demand(request)
    candidates = day_candidates(request, grid, curve)[sunday]
    assert candidates
    for c in candidates:
        interval = shift_interval(c.date, c.start, c.end, request.timezone)
        assert interval is not None
        assert interval.start == grid.instant(c.start_slot)
        assert interval.end == grid.instant(c.end_slot)
