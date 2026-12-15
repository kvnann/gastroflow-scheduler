import importlib.util
import json
import os
from pathlib import Path
from types import ModuleType

import pytest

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
