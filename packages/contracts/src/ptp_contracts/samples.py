"""Sample batches sent by edge programs, and metric series served back."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from ptp_contracts.processes import ProcessSnapshot
from ptp_contracts.times import CollectorTime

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


class Sample(BaseModel):
    """One metric value from one Node at one instant, as taken by its Collector."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    time: CollectorTime = Field(description="When the Collector took the Sample (with timezone).")
    metric: MetricName
    # Strict: a JSON number only; lax mode would take `true` or `"1.5"`.
    value: float = Field(allow_inf_nan=False, strict=True)


class SampleBatch(BaseModel):
    """Body of `POST /v1/ingest`. The sending Node is the one the token belongs to."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    batch_id: UUID = Field(
        description="Chosen by the sender; a batch sent again with the same ID is stored once."
    )
    samples: list[Sample] = Field(min_length=1)
    processes: list[ProcessSnapshot] = Field(
        default_factory=list,
        description="The Node's top processes at the instants of this batch (may be empty).",
    )


class IngestResult(BaseModel):
    """Response of `POST /v1/ingest`."""

    batch_id: UUID
    accepted: int = Field(description="Samples stored by the request that first committed it.")
    processes_accepted: int = Field(
        default=0, description="Process snapshots stored by the request that first committed it."
    )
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


class NodeMetricStats(BaseModel):
    """One Node's raw Samples of a metric over a window, summarised."""

    node_id: UUID
    name: str
    avg: float
    p95: float = Field(description="95th percentile (continuous) of the raw Samples.")
    min: float
    max: float
    sample_count: int


class MetricComparison(BaseModel):
    """Response of `GET /v1/compare`: one metric across Nodes over [start, end)."""

    metric: str
    unit: str | None = Field(description="Unit from the metric catalog, when known.")
    start: AwareDatetime
    end: AwareDatetime
    nodes: list[NodeMetricStats] = Field(
        description="Highest `avg` first. Nodes with no Samples of the metric in the window are"
        " left out."
    )
