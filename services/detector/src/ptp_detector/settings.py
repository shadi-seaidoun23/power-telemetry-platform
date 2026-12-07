"""Typed settings, read from `PTP_*` environment variables (see `.env.example`)."""

from datetime import timedelta
from typing import Literal, Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from ptp_detector.detector import DetectorConfig

_DEFAULTS = DetectorConfig()


class DetectorSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PTP_", frozen=True)

    database_url: str = "postgresql://ptp:ptp@localhost:5432/telemetry"
    """Postgres/TimescaleDB connection URL (the API's database)."""

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    detector_window: int = Field(default=_DEFAULTS.window, ge=2)
    """Baseline length, in 1-minute points."""

    detector_threshold: float = Field(default=_DEFAULTS.threshold, gt=0)
    """A point is flagged when |z| is at least this."""

    detector_min_points: int = Field(default=_DEFAULTS.min_points, ge=2)
    """Baseline points needed before a point is scored (at most the window)."""

    detector_min_std_ratio: float = Field(default=_DEFAULTS.min_std_ratio, ge=0)
    """Floor of the baseline's standard deviation, as a fraction of |baseline mean|."""

    detector_lookback: timedelta = _DEFAULTS.lookback
    """How far back each run reads the 1-minute rollup."""

    detector_settle: timedelta = _DEFAULTS.settle
    """A 1-minute bucket is examined once it ended at least this long ago."""

    detector_interval_s: float = Field(default=60.0, gt=0)
    """Seconds between runs."""

    @model_validator(mode="after")
    def _valid_config(self) -> Self:
        self.config()  # raises ValueError, reported as a validation error
        return self

    def config(self) -> DetectorConfig:
        return DetectorConfig(
            window=self.detector_window,
            threshold=self.detector_threshold,
            min_points=self.detector_min_points,
            min_std_ratio=self.detector_min_std_ratio,
            lookback=self.detector_lookback,
            settle=self.detector_settle,
        )
