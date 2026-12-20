import json
import time
from pathlib import Path

import pytest

from gastroflow_scheduler.contract import ScheduleRequest
from gastroflow_scheduler.legality import check_result
from gastroflow_scheduler.solve import solve

TESTS = Path(__file__).resolve().parent
PRODUCTION_THREADS = 4
WALL_LIMIT_SECONDS = 65
COVERAGE_MARGIN = 20  # permille below the golden coverage


@pytest.mark.slow
def test_train_station_solves_within_the_production_limit() -> None:
    request = ScheduleRequest.model_validate_json(
        (TESTS / "fixtures/train_station.json").read_text()
    )
    assert request.options.time_limit_seconds == 60
    golden = json.loads((TESTS / "golden/train_station.summary.json").read_text())

    started = time.perf_counter()
    result = solve(request, threads=PRODUCTION_THREADS, deterministic=False)
    elapsed = time.perf_counter() - started

    assert elapsed <= WALL_LIMIT_SECONDS
    assert result.status in ("optimal", "feasible")
    assert result.summary is not None
    assert result.summary.coverage_permille >= golden["coveragePermille"] - COVERAGE_MARGIN
    assert result.legality.dropped_assignments == 0
    assert check_result(request, result.shifts) == []
