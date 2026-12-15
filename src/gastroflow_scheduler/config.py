"""Environment configuration, validated when the process starts."""

from typing import Annotated, Literal

from pydantic import Field, RedisDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings read from environment variables."""

    model_config = SettingsConfigDict(extra="ignore", frozen=True)

    redis_url: RedisDsn
    solver_threads: Annotated[int, Field(ge=1, le=32)] = 4
    heartbeat_file: str = "/tmp/gastroflow-scheduler/heartbeat"  # noqa: S108
    heartbeat_interval_seconds: Annotated[float, Field(ge=1, le=60)] = 10
    heartbeat_max_age_seconds: Annotated[float, Field(gt=0)] = 30
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
