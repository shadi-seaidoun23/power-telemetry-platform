"""Typed settings, read from `PTP_*` environment variables (see `.env.example`)."""

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PTP_", frozen=True)

    database_url: str = "postgresql://ptp:ptp@localhost:5432/telemetry"
    """Postgres/TimescaleDB connection URL."""

    log_level: LogLevel = "INFO"

    host: str = "127.0.0.1"
    """Interface the API listens on (Compose sets 0.0.0.0 inside the container)."""

    port: int = 8000

    ingest_max_samples: int = 5000
    """Largest number of Samples one `POST /v1/ingest` batch may carry (else 413)."""

    ingest_max_bytes: int = 1_048_576
    """Largest `POST /v1/ingest` body in bytes (else 413)."""

    node_stale_after_s: float = Field(default=60.0, gt=0)
    """A Node silent for longer than this many seconds is reported as stale."""
