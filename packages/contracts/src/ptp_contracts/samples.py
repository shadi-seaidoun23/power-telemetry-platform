"""Sample batches sent by edge programs, and metric series served back."""

from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

MetricName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=128,
        pattern=r"^[a-z0-9_]+(\.[a-z0-9_]+)*$",
        description="Dotted metric name, e.g. `cpu.package.power_w` or `gpu.0.temp_c`.",
        examples=["cpu.package.power_w"],
    ),
]

MAX_UTC_OFFSET = timedelta(hours=14)


class Sample(BaseModel):
    """One metric value from one Node at one instant, as taken by its Collector."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Strict fields take only what the schema promises: a date-time string, a JSON number.
    # Lax mode would also take a Unix timestamp as `time` and `true` or `"1.5"` as `value`.
    time: AwareDatetime = Field(
        strict=True, description="When the Collector took the Sample (with timezone)."
    )
    metric: MetricName
    value: float = Field(allow_inf_nan=False, strict=True)

    @field_validator("time")
    @classmethod
    def _real_utc_offset(cls, time: datetime) -> datetime:
        # Real offsets run from -12:00 to +14:00; PostgreSQL refuses those past ±15:59.
        offset = time.utcoffset()
        if offset is not None and abs(offset) > MAX_UTC_OFFSET:
            raise ValueError("UTC offset must be within ±14:00")
        return time


class SampleBatch(BaseModel):
    """Body of `POST /v1/ingest`. The sending Node is the one the token belongs to."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    batch_id: UUID = Field(
        description="Chosen by the sender; a batch sent again with the same ID is stored once."
    )
    samples: list[Sample] = Field(min_length=1)


class IngestResult(BaseModel):
    """Response of `POST /v1/ingest`."""

    batch_id: UUID
    accepted: int = Field(description="Samples stored by the request that first committed it.")
    duplicate: bool = Field(description="True when this batch ID had already been stored.")
    committed_at: AwareDatetime = Field(description="Server time the batch was committed.")


Resolution = Literal["raw", "1m", "1h"]
"""`raw` serves stored Samples; `1m` and `1h` serve the rollups (one point per bucket)."""


class SeriesPoint(BaseModel):
    """One raw Sample."""

    time: AwareDatetime
    value: float


class RollupPoint(BaseModel):
    """One 1-minute or 1-hour bucket of Samples."""

    time: AwareDatetime = Field(description="Start of the bucket.")
    value: float = Field(description="Average of the bucket's Samples.")
    min: float
    max: float
    count: int = Field(description="Number of Samples in the bucket.")


class MetricSeries(BaseModel):
    """Response of `GET /v1/nodes/{id}/metrics`: one metric of one Node over [start, end)."""

    node_id: UUID
    metric: str
    unit: str | None = Field(description="Unit from the metric catalog, when known.")
    resolution: Resolution
    start: AwareDatetime
    end: AwareDatetime
    points: list[SeriesPoint] | list[RollupPoint] = Field(
        description="Oldest first. Raw Samples, or for `1m`/`1h` the buckets that start"
        " in [start, end)."
    )
