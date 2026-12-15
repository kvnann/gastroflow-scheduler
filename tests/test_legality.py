from support import MakeRequest, all_day, make_worker, with_month_budget

from gastroflow_scheduler.contract import ResultShift
from gastroflow_scheduler.legality import Issue, check_result, enforce

MONDAY = "2027-01-04"


def _shift(member: dict, start: str, end: str, break_minutes: int = 0) -> ResultShift:
    return ResultShift(
        date=MONDAY,
        start_time=start,
        end_time=end,
        planned_break_minutes=break_minutes,
        assignee_member_id=member["memberId"],
    )


def test_a_legal_plan_has_no_issues(make_request: MakeRequest) -> None:
    worker = make_worker(1, all_day(MONDAY))
    request = make_request({}, [worker])
    assert check_result(request, [_shift(worker, "08:00", "14:00", 0)]) == []


def test_daily_maximum_is_reported_and_released(make_request: MakeRequest) -> None:
    worker = make_worker(1, all_day(MONDAY))
    request = make_request({}, [worker])
    long_shift = _shift(worker, "08:00", "19:00", 45)
    assert check_result(request, [long_shift]) == [
        Issue("MAX_DAILY_MINUTES", worker["memberId"], MONDAY)
    ]
    plan, dropped = enforce(request, [long_shift])
    assert dropped == 1
    assert [s.assignee_member_id for s in plan] == [None]
    assert (plan[0].start_time, plan[0].end_time) == ("08:00", "19:00")
    assert check_result(request, plan) == []


def test_assignment_outside_availability_is_unavailable(make_request: MakeRequest) -> None:
    worker = make_worker(1, {MONDAY: [("08:00", "16:00")]})
    request = make_request({}, [worker])
    issues = check_result(request, [_shift(worker, "06:00", "10:00")])
    assert [i.code for i in issues] == ["UNAVAILABLE"]


def test_two_shifts_on_one_date_are_a_split_shift(make_request: MakeRequest) -> None:
    worker = make_worker(1, all_day(MONDAY))
    request = make_request({}, [worker])
    issues = check_result(
        request, [_shift(worker, "08:00", "12:00"), _shift(worker, "14:00", "18:00")]
    )
    assert [i.code for i in issues] == ["SPLIT_SHIFT"]


def test_open_shifts_are_not_checked(make_request: MakeRequest) -> None:
    worker = make_worker(1, {})
    request = make_request({}, [worker])
    open_shift = _shift(worker, "08:00", "19:00").model_copy(update={"assignee_member_id": None})
    assert check_result(request, [open_shift]) == []


def test_contract_and_minijob_budgets_are_enforced(make_request: MakeRequest) -> None:
    worker = make_worker(1, all_day(MONDAY, "2027-01-05"))
    worker["weeks"] = [{"weekStart": MONDAY, "targetMinutes": 0, "maxMinutes": 300}]
    request = with_month_budget(make_request({}, [worker]), 200)
    second = _shift(worker, "08:00", "12:00").model_copy(update={"date": "2027-01-05"})
    plan = [_shift(worker, "08:00", "12:00"), second]
    codes = {i.code for i in check_result(request, plan)}
    assert codes == {"CONTRACT_MAX", "MINIJOB_BUDGET"}
    repaired, dropped = enforce(request, plan)
    assert dropped >= 1
    assert check_result(request, repaired) == []
