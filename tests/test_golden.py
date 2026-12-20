import json
import os
from pathlib import Path

from support import MakeRequest, make_worker

from gastroflow_scheduler.contract import ScheduleRequest, ScheduleResult
from gastroflow_scheduler.legality import check_result
from gastroflow_scheduler.solve import solve

GOLDEN = Path(__file__).resolve().parent / "golden"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
DAYS = ["2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08", "2027-01-09"]
COVERAGE_TOLERANCE = 5  # permille
OPEN_SHIFT_TOLERANCE = 4
# Share of the planned minutes over all workers. The search stops at a work limit, not at a
# proof, and its path differs between CPU architectures (single workers differ by a whole shift,
# the total by under 1% on this fixture).
PLANNED_TOLERANCE = 0.02
# Deterministic seconds, not wall time: with one worker this is about ten seconds.
TRAIN_STATION_BUDGET = 10


def metrics(result: ScheduleResult) -> dict:
    """The numbers a golden file keeps; assignments are never compared."""
    assert result.summary is not None
    return {
        "coveragePermille": result.summary.coverage_permille,
        "demandMinutes": result.summary.demand_minutes,
        "coveredMinutes": result.summary.covered_minutes,
        "openShifts": sum(1 for s in result.shifts if s.assignee_member_id is None),
        "plannedMinutes": {w.member_id: w.planned_minutes for w in result.summary.workers},
    }


def _golden(name: str, actual: dict) -> dict:
    path = GOLDEN / f"{name}.summary.json"
    if os.environ.get("UPDATE_GOLDEN") == "1":
        path.write_text(json.dumps(actual, indent=1, sort_keys=True) + "\n")
    return json.loads(path.read_text())


def _small_cafe(make_request: MakeRequest) -> ScheduleRequest:
    demand = {day: [("08:00", "16:00", 1), ("11:00", "14:00", 2)] for day in DAYS}
    availability = {day: [("07:00", "17:00")] for day in DAYS}
    workers = [make_worker(n, availability) for n in range(1, 5)]
    for worker, target in zip(workers, [2400, 1200, 1200, 0], strict=True):
        worker["weeks"] = [{"weekStart": DAYS[0], "targetMinutes": target, "maxMinutes": None}]
    return make_request(demand, workers)


def test_small_cafe_is_fully_covered_and_matches_the_golden_file(make_request: MakeRequest) -> None:
    request = _small_cafe(make_request)
    result = solve(request, threads=1, deterministic=True)
    assert result.status in ("optimal", "feasible")
    assert check_result(request, result.shifts) == []
    actual = metrics(result)
    assert actual["coveragePermille"] == 1000
    assert actual["openShifts"] == 0
    assert actual == _golden("small_cafe", actual)


def test_train_station_matches_the_golden_file_within_tolerance() -> None:
    payload = json.loads((FIXTURES / "train_station.json").read_text())
    payload["options"]["timeLimitSeconds"] = TRAIN_STATION_BUDGET
    request = ScheduleRequest.model_validate(payload)
    result = solve(request, threads=1, deterministic=True)
    assert result.status in ("optimal", "feasible")
    assert check_result(request, result.shifts) == []
    assert result.legality.dropped_assignments == 0
    actual = metrics(result)
    expected = _golden("train_station", actual)
    assert abs(actual["coveragePermille"] - expected["coveragePermille"]) <= COVERAGE_TOLERANCE
    assert abs(actual["openShifts"] - expected["openShifts"]) <= OPEN_SHIFT_TOLERANCE
    assert actual["plannedMinutes"].keys() == expected["plannedMinutes"].keys()
    planned = sum(actual["plannedMinutes"].values())
    golden_total = sum(expected["plannedMinutes"].values())
    assert abs(planned - golden_total) <= golden_total * PLANNED_TOLERANCE
