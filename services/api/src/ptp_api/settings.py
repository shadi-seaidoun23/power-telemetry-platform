"""Typed settings, read from `PTP_*` environment variables (see `.env.example`)."""

from datetime import timedelta
from typing import Literal, Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Refresh policy start offsets, as set in migration 0006_downsampling_and_retention.
ROLLUP_1M_REFRESH_WINDOW = timedelta(days=3)
ROLLUP_1H_REFRESH_WINDOW = timedelta(days=7)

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

    ingest_max_processes: int = 5000
    """Largest number of process snapshots one `POST /v1/ingest` batch may carry (else 413)."""

    ingest_max_bytes: int = 1_048_576
    """Largest `POST /v1/ingest` body in bytes (else 413)."""

    read_max_points: int = 10_000
    """Most points one `GET /v1/nodes/{id}/metrics` response may carry (else 422)."""

    # Retention, applied as TimescaleDB policies at API startup. Values are durations,
    # e.g. P7D (ISO 8601) or a number of seconds. Why these numbers: docs/adr/0001, "Addendum".
    retention_raw: timedelta = timedelta(days=7)
    """How long raw Samples are kept."""

    retention_1m: timedelta = timedelta(days=90)
    """How long the 1-minute rollup is kept."""

    retention_1h: timedelta = timedelta(days=365)
    """How long the 1-hour rollup is kept."""

    clock_skew_threshold_s: float = 60.0
    """A batch with a Sample this many seconds ahead of server time is logged and counted."""

    db_timeout_s: float = 5.0
    """How long a request waits for a database connection before answering 503."""

    node_stale_after_s: float = Field(default=60.0, gt=0)
    """A Node silent for longer than this many seconds is reported as stale."""

    attribution_snapshot_max_age_s: float = Field(default=10.0, gt=0)
    """Attribution matches a power Sample to a process snapshot at most this many seconds
    away; power with none that close stays unattributed."""

    @model_validator(mode="after")
    def _retention_outlasts_refresh_windows(self) -> Self:
        # A rollup refresh recomputes its window from the source; if the source were
        # already dropped there, the refresh would empty those buckets.
        if self.retention_raw <= ROLLUP_1M_REFRESH_WINDOW:
            raise ValueError(
                f"retention_raw must be longer than {ROLLUP_1M_REFRESH_WINDOW.days} days,"
                " the 1-minute rollup's refresh window"
            )
        if self.retention_1m <= ROLLUP_1H_REFRESH_WINDOW:
            raise ValueError(
                f"retention_1m must be longer than {ROLLUP_1H_REFRESH_WINDOW.days} days,"
                " the 1-hour rollup's refresh window"
            )
        return self
