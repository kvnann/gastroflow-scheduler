import pytest
from pydantic import ValidationError

from gastroflow_scheduler.config import Settings

ENV_NAMES = (
    "REDIS_URL",
    "SOLVER_THREADS",
    "HEARTBEAT_FILE",
    "HEARTBEAT_INTERVAL_SECONDS",
    "HEARTBEAT_MAX_AGE_SECONDS",
    "LOG_LEVEL",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    settings = Settings(_env_file=None)
    assert settings.solver_threads == 4
    assert settings.heartbeat_file == "/tmp/gastroflow-scheduler/heartbeat"
    assert settings.heartbeat_interval_seconds == 10
    assert settings.heartbeat_max_age_seconds == 30
    assert settings.log_level == "INFO"
    assert str(settings.redis_url).startswith("redis://localhost:6379")


def test_redis_url_is_required() -> None:
    with pytest.raises(ValidationError, match="redis_url"):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SOLVER_THREADS", "0"),
        ("SOLVER_THREADS", "33"),
        ("HEARTBEAT_INTERVAL_SECONDS", "0"),
        ("HEARTBEAT_INTERVAL_SECONDS", "61"),
        ("LOG_LEVEL", "LOUD"),
    ],
)
def test_out_of_range_values_are_refused(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
