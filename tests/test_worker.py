import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import jsonschema
import pytest
from bullmq import Queue, QueueEvents
from redis_support import redis_url

from gastroflow_scheduler.config import Settings
from gastroflow_scheduler.worker import QUEUE_GENERATE, QUEUE_RESULT, run

pytestmark = pytest.mark.redis


def _run_id() -> str:
    return f"00000000-0000-7000-8000-{uuid4().int % 10**12:012d}"


async def _wait_for_result(queue: Queue, run_id: str, seconds: float = 60) -> dict[str, Any]:
    for _ in range(int(seconds * 10)):
        job = await queue.getJob(run_id)
        if job is not None:
            return job.data
        await asyncio.sleep(0.1)
    pytest.fail("no result job appeared")


@pytest.fixture
async def system_stop(
    system: tuple[Queue, Queue, str], request: pytest.FixtureRequest
) -> asyncio.Event:
    return request.node.stop


@pytest.fixture
async def system(
    tmp_path: Path, request: pytest.FixtureRequest
) -> AsyncIterator[tuple[Queue, Queue, str]]:
    url = redis_url()
    settings = Settings(
        redis_url=url,
        solver_threads=1,
        heartbeat_file=str(tmp_path / "hb"),
    )
    stop = asyncio.Event()
    task = asyncio.create_task(run(settings, stop))
    generate = Queue(QUEUE_GENERATE, {"connection": url})
    result = Queue(QUEUE_RESULT, {"connection": url})
    request.node.stop = stop
    yield generate, result, url
    stop.set()
    await task
    await generate.close()
    await result.close()


async def test_solves_a_request_and_reports_progress(
    system: tuple[Queue, Queue, str], small_cafe: dict, schemas: dict[str, dict]
) -> None:
    generate, result, url = system
    run_id = _run_id()
    small_cafe["runId"] = run_id
    small_cafe["options"] = {"timeLimitSeconds": 5, "randomSeed": 1}
    phases: list[str] = []
    events = QueueEvents(QUEUE_GENERATE, {"connection": url})
    events.on("progress", lambda args, _id: phases.append(args["data"]["phase"]))
    await generate.add("generate", small_cafe, {"jobId": run_id})
    data = await _wait_for_result(result, run_id)
    await asyncio.sleep(0.5)
    await events.close()
    jsonschema.validate(data, schemas["result"])
    assert data["status"] in {"optimal", "feasible"}
    assert "solving" in phases


async def test_invalid_request_yields_invalid_request_result(
    system: tuple[Queue, Queue, str], small_cafe: dict
) -> None:
    generate, result, _ = system
    run_id = _run_id()
    small_cafe["runId"] = run_id
    del small_cafe["store"]
    await generate.add("generate", small_cafe, {"jobId": run_id})
    data = await _wait_for_result(result, run_id)
    assert data["status"] == "error"
    assert data["error"]["code"] == "INVALID_REQUEST"


async def test_unsupported_version(system: tuple[Queue, Queue, str], small_cafe: dict) -> None:
    generate, result, _ = system
    run_id = _run_id()
    small_cafe["runId"] = run_id
    small_cafe["schemaVersion"] = 2
    await generate.add("generate", small_cafe, {"jobId": run_id})
    data = await _wait_for_result(result, run_id)
    assert data["error"]["code"] == "UNSUPPORTED_VERSION"


async def test_stop_lets_the_running_job_finish(
    system: tuple[Queue, Queue, str], small_cafe: dict, system_stop: asyncio.Event
) -> None:
    generate, result, url = system
    run_id = _run_id()
    small_cafe["runId"] = run_id
    small_cafe["options"] = {"timeLimitSeconds": 5, "randomSeed": 1}
    started = asyncio.Event()
    events = QueueEvents(QUEUE_GENERATE, {"connection": url})
    events.on("active", lambda *_: started.set())
    await generate.add("generate", small_cafe, {"jobId": run_id})
    await asyncio.wait_for(started.wait(), timeout=30)
    system_stop.set()
    data = await _wait_for_result(result, run_id)
    await events.close()
    assert data["status"] in {"optimal", "feasible"}
