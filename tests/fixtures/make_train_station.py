"""Generate ``train_station.json``: 25 workers over four weeks for a station kiosk.

Run ``uv run python tests/fixtures/make_train_station.py`` to rewrite the file; the seed is
fixed, so the output is reproducible. All people and ids are fictional.
"""

import json
import random
from datetime import date, timedelta
from pathlib import Path

from gastroflow_scheduler.contract import ScheduleRequest

HERE = Path(__file__).resolve().parent
SEED = 42
FIRST_DAY = date(2027, 2, 1)
WEEKS = 4
PEAKS = [
    ("05:00", "09:00", 4),
    ("09:00", "11:00", 3),
    ("11:00", "15:00", 6),
    ("15:00", "18:00", 4),
    ("18:00", "22:00", 5),
    ("22:00", "00:00", 2),
]
OTHER_STORE = "00000000-0000-7000-8000-000000000099"
MINIJOB_MONTH_MAXIMUM = 2601
MINOR_ADULT_FROM = {"15": "2030-03-01", "17": "2027-09-01"}


def _uuid(kind: int, number: int) -> str:
    return f"00000000-0000-7000-8000-{kind:04d}{number:08d}"


def _clock(minutes: int) -> str:
    return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


def _ranges(rng: random.Random, earliest: int, latest: int, longest: int) -> list[dict]:
    """One or two availability ranges inside ``[earliest, latest]`` minutes of the day."""
    if rng.random() < 0.25 and latest - earliest >= 14 * 60:
        first_end = rng.randrange(earliest + 5 * 60, earliest + 8 * 60 + 1, 60)
        second_start = rng.randrange(first_end + 60, first_end + 3 * 60 + 1, 60)
        second_end = min(latest, second_start + rng.randrange(5 * 60, 8 * 60 + 1, 60))
        parts = [(earliest, first_end), (second_start, second_end)]
    else:
        length = min(latest - earliest, rng.randrange(8 * 60, longest + 1, 60))
        start = rng.randrange(earliest, latest - length + 1, 60)
        parts = [(start, start + length)]
    return [{"startTime": _clock(a), "endTime": _clock(b)} for a, b in parts]


def _availability(rng: random.Random, earliest: int, latest: int) -> list[dict]:
    entries = []
    for week in range(WEEKS):
        days = sorted(rng.sample(range(7), rng.choice([5, 6])))
        for offset in days:
            day = FIRST_DAY + timedelta(days=week * 7 + offset)
            entries.append(
                {"date": day.isoformat(), "ranges": _ranges(rng, earliest, latest, 11 * 60)}
            )
    return entries


def _week_budgets(target: int, maximum: int | None) -> list[dict]:
    return [
        {
            "weekStart": (FIRST_DAY + timedelta(days=7 * week)).isoformat(),
            "targetMinutes": target,
            "maxMinutes": maximum,
        }
        for week in range(WEEKS)
    ]


def _worker(number: int, kind: str, rng: random.Random) -> dict:
    adult_from = None
    relaxed_from = None
    earliest, latest = 5 * 60, 24 * 60
    weeks = _week_budgets(0, None)
    employment = "minijob"
    if kind == "full_time":
        employment, weeks = "full_time", _week_budgets(2400, 2400)
    elif kind == "part_time":
        employment, weeks = "part_time", _week_budgets(1200, 1320)
    elif kind.startswith("minor"):
        employment, weeks = "part_time", _week_budgets(900, None)
        age = kind.removeprefix("minor")
        adult_from = MINOR_ADULT_FROM[age]
        relaxed_from = "2026-01-01" if age == "17" else "2028-01-01"
        earliest, latest = 6 * 60, 20 * 60 if age == "15" else 22 * 60
    return {
        "memberId": _uuid(1, number),
        "adultFrom": adult_from,
        "relaxedFrom": relaxed_from,
        "employmentType": employment,
        "weeks": weeks,
        "months": [
            {"month": "2027-02", "maxMinutes": MINIJOB_MONTH_MAXIMUM if kind == "minijob" else None}
        ],
        "availability": _availability(rng, earliest, latest),
        "fixedShifts": [],
        "previousShifts": [],
    }


def _add_fixed_shifts(worker: dict, rng: random.Random, number: int) -> None:
    """Two shifts a week in another store; the worker is not available on those dates."""
    counter = 0
    for week in range(WEEKS):
        for offset in sorted(rng.sample(range(7), 2)):
            day = (FIRST_DAY + timedelta(days=week * 7 + offset)).isoformat()
            counter += 1
            worker["fixedShifts"].append(
                {
                    "id": _uuid(2, number * 100 + counter),
                    "storeId": OTHER_STORE,
                    "date": day,
                    "startTime": "10:00",
                    "endTime": "16:00",
                    "plannedBreakMinutes": 30,
                    "timeZone": "Europe/Berlin",
                    "restMinutes": 660,
                }
            )
    taken = {f["date"] for f in worker["fixedShifts"]}
    worker["availability"] = [a for a in worker["availability"] if a["date"] not in taken]


def _add_absence(worker: dict, rng: random.Random) -> None:
    first = FIRST_DAY + timedelta(days=rng.randrange(0, 21))
    gap = {(first + timedelta(days=n)).isoformat() for n in range(rng.randrange(5, 9))}
    worker["availability"] = [a for a in worker["availability"] if a["date"] not in gap]


def build() -> dict:
    """Return the request payload."""
    rng = random.Random(SEED)  # noqa: S311
    base = json.loads((HERE / "small_cafe.json").read_text())
    kinds = (
        ["full_time"] * 8 + ["part_time"] * 8 + ["minijob"] * 6 + ["minor15", "minor17", "minor17"]
    )
    workers = [_worker(10 + n, kind, rng) for n, kind in enumerate(kinds)]
    for index in rng.sample(range(16), 3):
        _add_fixed_shifts(workers[index], rng, index)
    for index in rng.sample(range(25), 4):
        _add_absence(workers[index], rng)
    end = FIRST_DAY + timedelta(days=7 * WEEKS - 1)
    payload = {
        **base,
        "period": {"from": FIRST_DAY.isoformat(), "to": end.isoformat()},
        "store": {"minShiftMinutes": 240, "maxShiftMinutes": 600, "restMinutes": 660},
        "demand": [
            {
                "date": (FIRST_DAY + timedelta(days=n)).isoformat(),
                "windows": [{"startTime": s, "endTime": e, "headcount": h} for s, e, h in PEAKS],
            }
            for n in range(7 * WEEKS)
        ],
        "existingOpenShifts": [],
        "workers": workers,
        "options": {"timeLimitSeconds": 60, "randomSeed": SEED},
    }
    ScheduleRequest.model_validate(payload)
    return payload


if __name__ == "__main__":
    (HERE / "train_station.json").write_text(json.dumps(build(), indent=1) + "\n")
