"""Typed settings, read from `PTP_*` environment variables (see `.env.example`)."""

from typing import Literal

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

    clock_skew_threshold_s: float = 60.0
    """A batch with a Sample this many seconds ahead of server time is logged and counted."""

    db_timeout_s: float = 5.0
    """How long a request waits for a database connection before answering 503."""
