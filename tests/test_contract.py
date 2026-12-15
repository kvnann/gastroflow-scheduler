import copy
import json
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import BaseModel, ValidationError

from gastroflow_scheduler.contract import (
    CONTRACT_VERSION,
    JOB_RESULT,
    QUEUE_GENERATE,
    QUEUE_RESULT,
    JobReturn,
    ScheduleProgress,
    ScheduleRequest,
    ScheduleResult,
)

RUN_ID = "00000000-0000-7000-8000-000000000001"
BUSINESS_ID = "00000000-0000-7000-8000-000000000002"
STORE_ID = "00000000-0000-7000-8000-000000000003"


def schema_errors(schema: dict[str, Any], payload: object) -> list[str]:
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    return [error.message for error in validator.iter_errors(payload)]


def two_month_request(small_cafe: dict) -> dict:
    """Same café, two weeks from Mon 2027-01-25 (touches January and February)."""
    request = copy.deepcopy(small_cafe)
    start = date(2027, 1, 25)
    days = [start + timedelta(days=offset) for offset in range(14)]
    request["period"] = {"from": days[0].isoformat(), "to": days[-1].isoformat()}
    request["demand"] = [{"date": day.isoformat(), "windows": []} for day in days]
    for worker in request["workers"]:
        worker["weeks"] = [
            {"weekStart": days[0].isoformat(), "targetMinutes": 0, "maxMinutes": None},
            {"weekStart": days[7].isoformat(), "targetMinutes": 0, "maxMinutes": None},
        ]
        worker["months"] = [
            {"month": "2027-01", "maxMinutes": None},
            {"month": "2027-02", "maxMinutes": None},
        ]
        worker["availability"] = []
    return request


def minimal_result(**overrides: object) -> dict:
    result = {
        "schemaVersion": 1,
        "runId": RUN_ID,
        "businessId": BUSINESS_ID,
        "storeId": STORE_ID,
        "status": "feasible",
        "error": None,
        "solveSeconds": 1.5,
        "shifts": [
            {
                "date": "2027-01-04",
                "startTime": "08:00",
                "endTime": "14:00",
                "plannedBreakMinutes": 30,
                "assigneeMemberId": None,
            }
        ],
        "summary": {
            "demandMinutes": 360,
            "coveredMinutes": 0,
            "coveragePermille": 0,
            "unfilled": [
                {"date": "2027-01-04", "startTime": "08:00", "endTime": "14:00", "missing": 1}
            ],
            "workers": [{"memberId": RUN_ID, "plannedMinutes": 0, "targetMinutes": 0}],
        },
        "legality": {"checkedShiftCount": 0, "droppedAssignments": 0},
    }
    result.update(overrides)
    return result


def test_constants() -> None:
    assert QUEUE_GENERATE == "schedule.generate"
    assert QUEUE_RESULT == "schedule.result"
    assert JOB_RESULT == "result"
    assert CONTRACT_VERSION == 1


def test_small_cafe_validates_against_schema_and_models(
    schemas: dict[str, dict], small_cafe: dict
) -> None:
    assert schema_errors(schemas["request"], small_cafe) == []
    request = ScheduleRequest.model_validate_json(json.dumps(small_cafe))
    assert request.period.from_ == "2027-01-04"
    assert request.workers[0].employment_type == "full_time"


def test_two_month_fixture_helper_is_valid(schemas: dict[str, dict], small_cafe: dict) -> None:
    request = two_month_request(small_cafe)
    assert schema_errors(schemas["request"], request) == []
    ScheduleRequest.model_validate(request)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(slotMinutes=30),
        lambda r: r["workers"][0].update(employmentType="freelancer"),
        lambda r: r["options"].update(randomSeed=2147483648),
        lambda r: r["options"].update(timeLimitSeconds=4),
        lambda r: r.update(schemaVersion=2),
        lambda r: r["demand"][0]["windows"][0].update(startTime="8:00"),
    ],
    ids=["slot", "employment", "seed", "time-limit", "version", "time-format"],
)
def test_shape_violations_fail_schema_and_models(
    schemas: dict[str, dict], small_cafe: dict, mutate: Callable[[dict], object]
) -> None:
    request = copy.deepcopy(small_cafe)
    mutate(request)
    assert schema_errors(schemas["request"], request) != []
    with pytest.raises(ValidationError):
        ScheduleRequest.model_validate(request)


def test_period_must_start_on_monday(schemas: dict[str, dict], small_cafe: dict) -> None:
    request = copy.deepcopy(small_cafe)
    request["period"] = {"from": "2027-01-05", "to": "2027-01-11"}
    assert schema_errors(schemas["request"], request) == []
    with pytest.raises(ValidationError, match="Monday"):
        ScheduleRequest.model_validate(request)


def test_period_must_end_on_sunday(schemas: dict[str, dict], small_cafe: dict) -> None:
    request = copy.deepcopy(small_cafe)
    request["period"] = {"from": "2027-01-04", "to": "2027-01-09"}
    assert schema_errors(schemas["request"], request) == []
    with pytest.raises(ValidationError, match="Sunday"):
        ScheduleRequest.model_validate(request)


def test_period_longer_than_six_weeks_is_refused(
    schemas: dict[str, dict], small_cafe: dict
) -> None:
    request = copy.deepcopy(small_cafe)
    request["period"] = {"from": "2027-01-04", "to": "2027-02-28"}
    assert schema_errors(schemas["request"], request) == []
    with pytest.raises(ValidationError, match="1 to 6 weeks"):
        ScheduleRequest.model_validate(request)


def test_period_ending_before_it_starts_is_refused(small_cafe: dict) -> None:
    request = copy.deepcopy(small_cafe)
    request["period"] = {"from": "2027-01-10", "to": "2027-01-03"}
    with pytest.raises(ValidationError):
        ScheduleRequest.model_validate(request)


def test_two_demand_entries_for_one_date_are_refused(
    schemas: dict[str, dict], small_cafe: dict
) -> None:
    request = copy.deepcopy(small_cafe)
    request["demand"][1]["date"] = request["demand"][0]["date"]
    assert schema_errors(schemas["request"], request) == []
    with pytest.raises(ValidationError, match="one entry per date"):
        ScheduleRequest.model_validate(request)


def test_demand_missing_a_date_is_refused(schemas: dict[str, dict], small_cafe: dict) -> None:
    request = copy.deepcopy(small_cafe)
    del request["demand"][3]
    assert schema_errors(schemas["request"], request) == []
    with pytest.raises(ValidationError, match="one entry per date"):
        ScheduleRequest.model_validate(request)


def test_incomplete_months_are_refused(schemas: dict[str, dict], small_cafe: dict) -> None:
    request = two_month_request(small_cafe)
    request["workers"][1]["months"] = [{"month": "2027-01", "maxMinutes": None}]
    assert schema_errors(schemas["request"], request) == []
    with pytest.raises(ValidationError, match="2027-02"):
        ScheduleRequest.model_validate(request)


def test_extra_top_level_key_is_ignored(schemas: dict[str, dict], small_cafe: dict) -> None:
    request = copy.deepcopy(small_cafe)
    request["futureField"] = {"anything": True}
    assert schema_errors(schemas["request"], request) == []
    parsed = ScheduleRequest.model_validate(request)
    assert not hasattr(parsed, "futureField")


def test_models_are_frozen(small_cafe: dict) -> None:
    request = ScheduleRequest.model_validate(small_cafe)
    with pytest.raises(ValidationError):
        request.run_id = RUN_ID


def test_result_serialises_to_valid_schema_json(schemas: dict[str, dict]) -> None:
    result = ScheduleResult.model_validate(minimal_result())
    dumped = result.model_dump(mode="json", by_alias=True)
    assert schema_errors(schemas["result"], dumped) == []
    assert dumped == minimal_result()


def test_result_can_be_built_with_python_names(schemas: dict[str, dict]) -> None:
    result = ScheduleResult(
        schema_version=1,
        run_id=RUN_ID,
        business_id=BUSINESS_ID,
        store_id=STORE_ID,
        status="no_solution",
        error=None,
        solve_seconds=0,
        shifts=[],
        summary=None,
        legality={"checked_shift_count": 0, "dropped_assignments": 0},
    )
    dumped = result.model_dump(mode="json", by_alias=True)
    assert schema_errors(schemas["result"], dumped) == []


def test_error_result_with_error_object_is_valid(schemas: dict[str, dict]) -> None:
    payload = minimal_result(
        status="error",
        error={"code": "SOLVER_ERROR", "message": "boom"},
        shifts=[],
        summary=None,
    )
    assert schema_errors(schemas["result"], payload) == []
    ScheduleResult.model_validate(payload)


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "error", "error": None},
        {"status": "feasible", "error": {"code": "SOLVER_ERROR", "message": "boom"}},
    ],
    ids=["error-without-error", "error-with-ok-status"],
)
def test_status_error_mismatch_is_refused_by_models_only(
    schemas: dict[str, dict], overrides: dict
) -> None:
    payload = minimal_result(**overrides)
    assert schema_errors(schemas["result"], payload) == []
    with pytest.raises(ValidationError, match="error"):
        ScheduleResult.model_validate(payload)


def test_result_rejects_unknown_keys(schemas: dict[str, dict]) -> None:
    payload = minimal_result(extra=1)
    assert schema_errors(schemas["result"], payload) != []
    with pytest.raises(ValidationError):
        ScheduleResult.model_validate(payload)


def test_progress_validates_against_schema(schemas: dict[str, dict]) -> None:
    progress = ScheduleProgress(
        run_id=RUN_ID, business_id=BUSINESS_ID, store_id=STORE_ID, phase="solving", percent=40
    )
    assert schema_errors(schemas["progress"], progress.model_dump(mode="json", by_alias=True)) == []
    with pytest.raises(ValidationError):
        ScheduleProgress.model_validate(
            {
                "runId": RUN_ID,
                "businessId": BUSINESS_ID,
                "storeId": STORE_ID,
                "phase": "solving",
                "percent": 101,
            }
        )


def test_job_return() -> None:
    assert JobReturn(run_id=RUN_ID, status="feasible").model_dump(by_alias=True) == {
        "runId": RUN_ID,
        "status": "feasible",
    }


def resolve(node: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        node = defs[node["$ref"].rsplit("/", 1)[-1]]
    if "anyOf" in node:
        branches = [resolve(b, defs) for b in node["anyOf"] if b.get("type") != "null"]
        if len(branches) == 1:
            return branches[0]
    return node


def compare(
    published: dict[str, Any], model: dict[str, Any], defs: dict[str, Any], path: str
) -> None:
    published = resolve(published, {})
    model = resolve(model, defs)
    if "properties" in published or "properties" in model:
        assert set(published.get("properties", {})) == set(model.get("properties", {})), path
        assert set(published.get("required", [])) == set(model.get("required", [])), path
        for name, child in published.get("properties", {}).items():
            compare(child, model["properties"][name], defs, f"{path}.{name}")
    if "items" in published or "items" in model:
        compare(published["items"], model["items"], defs, f"{path}[]")


@pytest.mark.parametrize(
    ("schema_name", "model"),
    [("request", ScheduleRequest), ("result", ScheduleResult), ("progress", ScheduleProgress)],
)
def test_property_names_and_required_sets_match_published_schema(
    schemas: dict[str, dict], schema_name: str, model: type[BaseModel]
) -> None:
    generated = model.model_json_schema(by_alias=True)
    compare(schemas[schema_name], generated, generated.get("$defs", {}), schema_name)


def test_unknown_time_zone_is_refused(small_cafe: dict) -> None:
    from gastroflow_scheduler.contract import ScheduleRequest  # noqa: PLC0415

    small_cafe["timezone"] = "Europe/Gastroflow"
    with pytest.raises(ValidationError, match="unknown time zone"):
        ScheduleRequest.model_validate(small_cafe)
