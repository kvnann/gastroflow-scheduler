"""Liveness signal: touch a file while Redis answers, so a container health check can read it."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING

from redis import asyncio as aioredis

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)


async def run(redis_url: str, path: Path, interval: float, stop: asyncio.Event) -> None:
    """Ping Redis and touch ``path`` every ``interval`` seconds until ``stop`` is set.

    The file is only touched after a successful ping, so a lost Redis connection turns the
    container unhealthy.

    Args:
        redis_url: Redis connection URL.
        path: Heartbeat file; its directory is created when missing.
        interval: Seconds between beats.
        stop: Set to end the loop.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    client = aioredis.from_url(redis_url)
    try:
        while not stop.is_set():
            try:
                await asyncio.wait_for(client.ping(), timeout=max(interval, 1.0))
                path.touch()
            except Exception as error:
                logger.warning("heartbeat skipped: %s", type(error).__name__)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=interval)
    finally:
        await client.aclose()
