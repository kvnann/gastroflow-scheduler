from support import MakeRequest, all_day, choose, make_fixed, make_worker, with_month_budget

MONDAY = "2027-01-04"
TUESDAY = "2027-01-05"
WEDNESDAY = "2027-01-06"
FOUR_HOURS = [("10:00", "14:00", 1)]


def test_only_the_available_worker_is_assigned(make_request: MakeRequest) -> None:
    workers = [make_worker(1, all_day(MONDAY)), make_worker(2, {})]
    chosen = choose(make_request({MONDAY: FOUR_HOURS}, workers))
    assert [wc.worker_index for wc in chosen] == [0]


def test_a_worker_takes_one_shift_per_date(make_request: MakeRequest) -> None:
    demand = {MONDAY: [("06:00", "10:00", 1), ("18:00", "22:00", 1)]}
    chosen = choose(make_request(demand, [make_worker(1, all_day(MONDAY))]))
    assert len(chosen) == 1


def test_rest_between_dates_is_kept(make_request: MakeRequest) -> None:
    # Monday ends at 21:15 or later and Tuesday starts by 06:45, so 11 h of rest are impossible.
    demand = {MONDAY: [("14:00", "22:00", 1)], TUESDAY: [("06:00", "10:00", 1)]}
    request = make_request(demand, [make_worker(1, all_day(MONDAY, TUESDAY))])
    assert len(choose(request)) == 1


def test_two_workers_share_dates_that_clash_for_one(make_request: MakeRequest) -> None:
    demand = {MONDAY: [("14:00", "22:00", 1)], TUESDAY: [("06:00", "14:00", 1)]}
    workers = [make_worker(1, all_day(MONDAY, TUESDAY)), make_worker(2, all_day(MONDAY, TUESDAY))]
    chosen = choose(make_request(demand, workers))
    assert {wc.candidate.date for wc in chosen} == {MONDAY, TUESDAY}
    assert len({wc.worker_index for wc in chosen}) == 2


def test_minor_with_five_fixed_days_elsewhere_gets_nothing_that_week(
    make_request: MakeRequest,
) -> None:
    fixed = [
        make_fixed(n, day, "09:00", "13:00")
        for n, day in enumerate(
            ["2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08"]
        )
    ]
    minor = make_worker(1, all_day("2027-01-09"), fixed_shifts=fixed, adult_from="2030-01-01")
    chosen = choose(make_request({"2027-01-09": [("10:00", "14:00", 1)]}, [minor]))
    assert chosen == []


def test_minor_weekly_minutes_cap_counts_fixed_work(make_request: MakeRequest) -> None:
    fixed = [make_fixed(n, day, "08:00", "20:00") for n, day in enumerate([MONDAY, TUESDAY])]
    thursday_to_sunday = ["2027-01-07", "2027-01-08", "2027-01-09", "2027-01-10"]
    minor = make_worker(
        1, all_day(*thursday_to_sunday), fixed_shifts=fixed, adult_from="2030-01-01"
    )
    demand = {day: [("08:00", "16:00", 1)] for day in thursday_to_sunday}
    chosen = choose(make_request(demand, [minor]))
    # 1440 minutes are fixed; two shifts of 420 fit under 2400, a third does not, although the
    # five-day limit would still allow it.
    assert len(chosen) == 2
    assert sum(wc.work_minutes for wc in chosen) <= 2400 - 1440


def test_minijob_month_budget_limits_minutes(make_request: MakeRequest) -> None:
    worker = make_worker(1, all_day(MONDAY, TUESDAY, WEDNESDAY))
    demand = dict.fromkeys((MONDAY, TUESDAY, WEDNESDAY), FOUR_HOURS)
    chosen = choose(with_month_budget(make_request(demand, [worker]), 300))
    assert chosen
    assert sum(wc.work_minutes for wc in chosen) <= 300


def test_contract_maximum_zero_assigns_nothing(make_request: MakeRequest) -> None:
    worker = make_worker(1, all_day(MONDAY))
    worker["weeks"] = [{"weekStart": MONDAY, "targetMinutes": 0, "maxMinutes": 0}]
    chosen = choose(make_request({MONDAY: FOUR_HOURS}, [worker]))
    assert chosen == []


def test_flexible_worker_stops_at_the_adult_weekly_cap(make_request: MakeRequest) -> None:
    days = [
        "2027-01-04",
        "2027-01-05",
        "2027-01-06",
        "2027-01-07",
        "2027-01-08",
        "2027-01-09",
        "2027-01-10",
    ]
    worker = make_worker(1, all_day(*days))
    worker["weeks"] = [{"weekStart": MONDAY, "targetMinutes": 0, "maxMinutes": None}]
    demand = {day: [("06:00", "16:00", 1)] for day in days}
    chosen = choose(make_request(demand, [worker], max_shift=600))
    assert sum(wc.work_minutes for wc in chosen) <= 2880
    # The search is cut off by a work limit and ends on a different plan per CPU architecture
    # (six 480-minute shifts on arm, five 555-minute shifts on x86). Both stay at the cap.
    assert sum(wc.work_minutes for wc in chosen) >= 2700
