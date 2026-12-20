import importlib.util
import json
import os
from datetime import date, timedelta
from pathlib import Path
from types import ModuleType

import pytest
from support import MakeRequest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
REQUIRED_SCHEMAS = (
    "schedule-request.v1.json",
    "schedule-result.v1.json",
    "schedule-progress.v1.json",
    "labor-rule-vectors.v1.json",
)


@pytest.fixture(scope="session")
def fetch_contract_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "fetch_contract", ROOT / "scripts" / "fetch_contract.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def contracts_dir(fetch_contract_module: ModuleType) -> Path:
    """Directory with the published JSON Schema files; fetched when the cache is missing."""
    version = fetch_contract_module.load_config()["version"]
    target = ROOT / ".cache" / "contracts" / version
    if all((target / name).is_file() for name in REQUIRED_SCHEMAS):
        return target
    token = os.environ.get("NODE_AUTH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        pytest.fail(
            f"Contract schemas {version} are not cached in {target}. Set NODE_AUTH_TOKEN "
            "(a token with read:packages) and run `uv run python scripts/fetch_contract.py`."
        )
    fetch_contract_module.fetch(version, target, token)
    return target


@pytest.fixture(scope="session")
def schemas(contracts_dir: Path) -> dict[str, dict]:
    return {
        name: json.loads((contracts_dir / f"schedule-{name}.v1.json").read_text())
        for name in ("request", "result", "progress")
    }


@pytest.fixture
def small_cafe() -> dict:
    return json.loads((FIXTURES / "small_cafe.json").read_text())


@pytest.fixture
def make_request(small_cafe: dict) -> MakeRequest:
    """Build a validated request from the small cafe fixture with custom demand and workers."""
    from gastroflow_scheduler.contract import ScheduleRequest  # noqa: PLC0415

    def build(
        demand: dict[str, list[tuple[str, str, int]]],
        workers: list[dict] | None = None,
        *,
        period_from: str = "2027-01-04",
        period_to: str = "2027-01-10",
        min_shift: int = 240,
        max_shift: int = 480,
        open_shifts: list[dict] | None = None,
        months: tuple[str, ...] = ("2027-01",),
    ) -> ScheduleRequest:
        payload = json.loads(json.dumps(small_cafe))
        payload["period"] = {"from": period_from, "to": period_to}
        start = date.fromisoformat(period_from)
        days = (date.fromisoformat(period_to) - start).days + 1
        dates = [(start + timedelta(days=n)).isoformat() for n in range(days)]
        payload["demand"] = [
            {
                "date": day,
                "windows": [
                    {"startTime": s, "endTime": e, "headcount": n}
                    for s, e, n in demand.get(day, [])
                ],
            }
            for day in dates
        ]
        payload["store"]["minShiftMinutes"] = min_shift
        payload["store"]["maxShiftMinutes"] = max_shift
        payload["existingOpenShifts"] = open_shifts or []
        payload["workers"] = workers if workers is not None else []
        for worker in payload["workers"]:
            worker["months"] = [{"month": m, "maxMinutes": None} for m in months]
        return ScheduleRequest.model_validate(payload)

    return build
