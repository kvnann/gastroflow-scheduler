import json
from pathlib import Path

import pytest

from gastroflow_scheduler.contract import LaborRuleSet
from gastroflow_scheduler.labor import (
    HARD_CODES,
    LaborShift,
    MinorStatus,
    check_shift,
    suggested_break_minutes,
)


@pytest.fixture(scope="module")
def vectors(contracts_dir: Path) -> dict:
    return json.loads((contracts_dir / "labor-rule-vectors.v1.json").read_text())


def _shift(raw: dict) -> LaborShift:
    return LaborShift(
        id=raw["id"],
        store_id=raw["storeId"],
        date=raw["date"],
        start_time=raw["startTime"],
        end_time=raw["endTime"],
        planned_break_minutes=raw["plannedBreakMinutes"],
        time_zone=raw["timeZone"],
        rest_minutes=raw["restMinutes"],
    )


def _case_ids(vectors: dict) -> list[str]:
    return [case["name"] for case in vectors["cases"]]


def test_vector_file_version(vectors: dict) -> None:
    assert vectors["version"] == 1
    assert len(vectors["cases"]) > 0
    assert len(vectors["breaks"]) > 0


def test_hard_codes_follow_domain_order() -> None:
    assert HARD_CODES == (
        "MAX_DAILY_MINUTES",
        "REST_PERIOD",
        "BREAK_TOO_SHORT",
        "OVERLAP",
        "MINOR_NIGHT",
        "MINOR_WEEKLY_MAX",
        "MINOR_MAX_DAYS",
    )


def test_every_case_matches(vectors: dict) -> None:
    failures = []
    for case in vectors["cases"]:
        rules = LaborRuleSet.model_validate(case["rules"])
        minor = MinorStatus(adult_from=case["adultFrom"], relaxed_from=case["relaxedFrom"])
        actual = check_shift(
            _shift(case["candidate"]), [_shift(o) for o in case["others"]], minor, rules
        )
        expected = (
            None
            if case["expected"] is None
            else [v for v in case["expected"] if v["code"] in HARD_CODES]
        )
        got = (
            None
            if actual is None
            else [
                {
                    "code": v.code,
                    "severity": v.severity,
                    "limit": v.limit,
                    "actual": v.actual,
                    "conflictingShiftId": v.conflicting_shift_id,
                }
                for v in actual
            ]
        )
        if got != expected:
            failures.append((case["name"], got, expected))
    assert not failures


def test_every_break_matches(vectors: dict) -> None:
    rules_by_id = {
        case["rules"]["id"]: LaborRuleSet.model_validate(case["rules"]) for case in vectors["cases"]
    }
    for entry in vectors["breaks"]:
        rules = rules_by_id[entry["ruleSetId"]]
        actual = suggested_break_minutes(entry["spanMinutes"], entry["minor"], rules)
        assert actual == entry["expected"], entry


def test_minor_status_thresholds() -> None:
    status = MinorStatus(adult_from="2027-06-01", relaxed_from="2025-06-01")
    assert status.is_minor("2027-05-31")
    assert not status.is_minor("2027-06-01")
    assert status.relaxed("2025-06-01")
    assert not status.relaxed("2025-05-31")
    unknown = MinorStatus(adult_from=None, relaxed_from=None)
    assert not unknown.is_minor("2000-01-01")
    assert not unknown.relaxed("2100-01-01")
