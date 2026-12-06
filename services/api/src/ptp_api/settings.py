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
