"""BullMQ worker: consume ``schedule.generate``, solve, publish to ``schedule.result``."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from bullmq import Queue, Worker
from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic.alias_generators import to_camel

from gastroflow_scheduler import heartbeat, logs
from gastroflow_scheduler.config import Settings
from gastroflow_scheduler.contract import (
    JobReturn,
    Legality,
    ResultError,
    ScheduleProgress,
    ScheduleRequest,
    ScheduleResult,
    Uuid,
)
from gastroflow_scheduler.solve import solve

logger = logging.getLogger(__name__)

QUEUE_GENERATE = "schedule.generate"
QUEUE_RESULT = "schedule.result"
RESULT_JOB_NAME = "result"
SCHEMA_VERSION = 1
PROGRESS_INTERVAL_SECONDS = 2.0
LOCK_DURATION_MS = 120_000
RESULT_ATTEMPTS = 3
RESULT_BACKOFF_MS = 5_000
COMPLETED_RETENTION_SECONDS = 24 * 60 * 60
FAILED_RETENTION_SECONDS = 7 * 24 * 60 * 60

Processor = Callable[[Any, str], Awaitable[dict[str, Any]]]


class _Ids(BaseModel):
    """The identifiers a result needs, readable even when the rest of the request is not."""

    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True, extra="ignore")

    run_id: Uuid
    business_id: Uuid
    store_id: Uuid


def _failure(ids: _Ids, code: str, message: str) -> ScheduleResult:
    return ScheduleResult(
        schema_version=SCHEMA_VERSION,
        run_id=ids.run_id,
        business_id=ids.business_id,
        store_id=ids.store_id,
        status="error",
        error=ResultError(code=code, message=message[:500]),  # type: ignore[arg-type]
        solve_seconds=0,
        shifts=[],
        summary=None,
        legality=Legality(checked_shift_count=0, dropped_assignments=0),
    )


def _parse(data: object) -> ScheduleRequest | ScheduleResult:
    """Validate a job payload.

    Returns:
        The request, or an error result when the payload is unusable but identifiable.

    Raises:
        ValidationError: The payload has no readable run, business and store id.
    """
    try:
        ids = _Ids.model_validate(data)
    except ValidationError as error:
        # Field names only: pydantic's own text repeats the start of the payload.
        fields = ", ".join(str(e["loc"][0]) if e["loc"] else "payload" for e in error.errors())
        msg = f"unreadable ids: {fields}"
        raise ValueError(msg) from None
    if isinstance(data, dict) and data.get("schemaVersion") != SCHEMA_VERSION:
        return _failure(ids, "UNSUPPORTED_VERSION", f"schemaVersion {data.get('schemaVersion')!r}")
    try:
        return ScheduleRequest.model_validate(data)
    except ValidationError as error:
        # Locations only: input values would leak availability and similar private data.
        where = "; ".join(".".join(str(p) for p in e["loc"]) for e in error.errors()[:5])
        return _failure(ids, "INVALID_REQUEST", f"invalid request: {where}")


def build_processor(result_queue: Queue, threads: int) -> Processor:
    """Create the job processor for the generate queue.

    Args:
        result_queue: Queue that receives the result jobs.
        threads: CP-SAT worker threads.

    Returns:
        An async function ``(job, token) -> dict`` for ``Worker``.
    """

    async def process(job: Any, token: str) -> dict[str, Any]:  # noqa: ANN401
        loop = asyncio.get_running_loop()
        parsed = _parse(job.data)
        if isinstance(parsed, ScheduleResult):
            result = parsed
        else:
            request = parsed
            last: list[Any] = [0.0, ""]
            guard = threading.Lock()  # the solver callback and its timer both report

            def report(phase: str, percent: int) -> None:
                now = time.monotonic()
                with guard:
                    if phase == last[1] and now - last[0] < PROGRESS_INTERVAL_SECONDS:
                        return
                    last[:] = [now, phase]
                progress = ScheduleProgress(
                    run_id=request.run_id,
                    business_id=request.business_id,
                    store_id=request.store_id,
                    phase=phase,  # type: ignore[arg-type]
                    percent=percent,
                )
                future = asyncio.run_coroutine_threadsafe(
                    job.updateProgress(progress.model_dump(mode="json")), loop
                )
                future.add_done_callback(_log_progress_failure)

            logger.info("solving", extra={"run_id": request.run_id, "store_id": request.store_id})
            result = await asyncio.to_thread(
                solve, request, threads=threads, deterministic=False, on_progress=report
            )
        await result_queue.add(
            RESULT_JOB_NAME,
            result.model_dump(mode="json"),
            {
                "jobId": result.run_id,
                "attempts": RESULT_ATTEMPTS,
                "backoff": {"type": "exponential", "delay": RESULT_BACKOFF_MS},
                "removeOnComplete": {"age": COMPLETED_RETENTION_SECONDS},
                "removeOnFail": {"age": FAILED_RETENTION_SECONDS},
            },
        )
        logger.info(
            "result published",
            extra={"run_id": result.run_id, "store_id": result.store_id, "status": result.status},
        )
        return JobReturn(run_id=result.run_id, status=result.status).model_dump(mode="json")

    return process


def _log_progress_failure(future: Any) -> None:  # noqa: ANN401
    if future.exception() is not None:
        logger.warning("progress update failed: %s", type(future.exception()).__name__)


async def run(settings: Settings, stop: asyncio.Event) -> None:
    """Run the worker and the heartbeat until ``stop`` is set, then close both.

    Args:
        settings: Validated settings.
        stop: Set to shut down after the current job.
    """
    url = str(settings.redis_url)
    result_queue = Queue(QUEUE_RESULT, {"connection": url})
    worker = Worker(
        QUEUE_GENERATE,
        build_processor(result_queue, settings.solver_threads),
        {
            "connection": url,
            "concurrency": 1,
            "lockDuration": LOCK_DURATION_MS,
            "maxStalledCount": 1,
        },
    )
    worker.on("error", lambda e: logger.error("worker error: %s", type(e).__name__))
    beat = asyncio.create_task(
        heartbeat.run(url, Path(settings.heartbeat_file), settings.heartbeat_interval_seconds, stop)
    )
    logger.info("scheduler started")
    try:
        await stop.wait()
    finally:
        logger.info("scheduler stopping")
        await worker.close()
        await result_queue.close()
        beat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beat


async def _main() -> None:
    settings = Settings()  # type: ignore[call-arg]
    logs.configure(settings.log_level)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await run(settings, stop)


def main() -> None:
    """Entry point of ``python -m gastroflow_scheduler``."""
    asyncio.run(_main())
