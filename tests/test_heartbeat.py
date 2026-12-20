import asyncio
from pathlib import Path

import pytest
from redis_support import redis_url

from gastroflow_scheduler import heartbeat
from gastroflow_scheduler.contract import ScheduleRequest
from gastroflow_scheduler.solve import solve

FIXTURES = Path(__file__).parent / "fixtures"


def _mtimes(path: Path, seen: set[int]) -> None:
    if path.exists():
        seen.add(path.stat().st_mtime_ns)


@pytest.mark.redis
async def test_heartbeat_advances_while_solving(tmp_path: Path) -> None:
    request = ScheduleRequest.model_validate_json((FIXTURES / "train_station.json").read_text())
    request = request.model_copy(
        update={"options": request.options.model_copy(update={"time_limit_seconds": 6})}
    )
    path = tmp_path / "hb" / "heartbeat"
    stop = asyncio.Event()
    beat = asyncio.create_task(heartbeat.run(redis_url(), path, 0.5, stop))
    solving = asyncio.create_task(asyncio.to_thread(solve, request, threads=1, deterministic=False))
    seen: set[int] = set()
    for _ in range(50):
        _mtimes(path, seen)
        await asyncio.sleep(0.1)
        if solving.done() and len(seen) >= 3:
            break
    stop.set()
    await beat
    await solving
    assert len(seen) >= 3


async def test_heartbeat_is_not_touched_without_redis(tmp_path: Path) -> None:
    path = tmp_path / "heartbeat"
    stop = asyncio.Event()
    beat = asyncio.create_task(heartbeat.run("redis://127.0.0.1:1/0", path, 0.2, stop))
    await asyncio.sleep(1)
    stop.set()
    await beat
    assert not path.exists()
