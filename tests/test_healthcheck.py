import os
import time
from pathlib import Path

import pytest

from gastroflow_scheduler.healthcheck import main


@pytest.fixture
def beat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "heartbeat"
    monkeypatch.setenv("HEARTBEAT_FILE", str(path))
    monkeypatch.setenv("HEARTBEAT_MAX_AGE_SECONDS", "30")
    return path


def test_fresh_file_is_healthy(beat: Path) -> None:
    beat.touch()
    assert main() == 0


def test_old_file_is_unhealthy(beat: Path) -> None:
    beat.touch()
    old = time.time() - 60
    os.utime(beat, (old, old))
    assert main() == 1


def test_missing_file_is_unhealthy(beat: Path) -> None:
    assert main() == 1
