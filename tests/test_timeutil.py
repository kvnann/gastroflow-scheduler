import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gastroflow_scheduler.timeutil import (
    add_days,
    iso_week_start,
    iso_weekday,
    minutes_of_day,
    shift_interval,
    to_instant,
)

TZ = "Europe/Berlin"


@pytest.fixture(scope="module")
def vectors(contracts_dir: Path) -> dict:
    return json.loads((contracts_dir / "labor-rule-vectors.v1.json").read_text())


def test_instants_match_the_published_vectors(vectors: dict) -> None:
    assert vectors["version"] == 1
    assert vectors["instants"]
    for case in vectors["instants"]:
        expected = datetime.fromisoformat(case["expected"])
        actual = to_instant(case["date"], case["time"], case["timeZone"])
        assert actual == expected, case
        assert actual.utcoffset() == UTC.utcoffset(None)


def test_gap_start_has_no_length() -> None:
    assert shift_interval("2026-03-29", "02:00", "03:00", TZ) is None


@pytest.mark.parametrize(
    ("date", "minutes"),
    [("2026-03-28", 420), ("2026-10-24", 540), ("2026-06-01", 480)],
)
def test_overnight_shift_counts_real_minutes(date: str, minutes: int) -> None:
    interval = shift_interval(date, "22:00", "06:00", TZ)
    assert interval is not None
    assert interval.minutes == minutes


def test_end_equal_to_start_ends_next_day() -> None:
    interval = shift_interval("2026-06-01", "08:00", "08:00", TZ)
    assert interval is not None
    assert interval.minutes == 1440


def test_calendar_helpers() -> None:
    assert iso_weekday("2027-01-04") == 1
    assert iso_weekday("2027-01-10") == 7
    assert iso_week_start("2027-01-10") == "2027-01-04"
    assert iso_week_start("2027-01-04") == "2027-01-04"
    assert add_days("2026-12-31", 1) == "2027-01-01"
    assert add_days("2026-03-01", -1) == "2026-02-28"
    assert minutes_of_day("06:45") == 405


@pytest.mark.parametrize("bad", ["24:00", "6:00", "12:60", "ab:cd"])
def test_malformed_times_are_rejected(bad: str) -> None:
    with pytest.raises(ValueError, match="wall-clock"):
        minutes_of_day(bad)
