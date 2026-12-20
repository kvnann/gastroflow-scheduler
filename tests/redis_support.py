"""Shared Redis access for the tests that need a server."""

import os

import pytest


def redis_url() -> str:
    """Return ``REDIS_URL``; fail in CI when it is missing, otherwise skip."""
    url = os.environ.get("REDIS_URL")
    if url:
        return url
    if os.environ.get("CI") == "true":
        pytest.fail("REDIS_URL is required in CI")
    pytest.skip("REDIS_URL is not set")
