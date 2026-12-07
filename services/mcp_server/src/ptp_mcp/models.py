"""Tool results: what the agent sees, typed so its answers rest on exact numbers."""

from collections.abc import Mapping
from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, Field

from ptp_contracts import (
    Attribution,
    MetricSeries,
    Node,
    NodeKind,
    ProcessesAround,
    Resolution,
    RollupPoint,
    UnavailableSource,
)
from ptp_mcp.anomalies import Anomaly


class NodeSummary(BaseModel):
    id: UUID
    name: str
    kind: NodeKind
    last_seen: datetime | None = Field(description="Last batch ingested; null if never.")
    stale: bool = Field(description="Nothing heard for longer than the platform's threshold.")
    metrics: list[str] = Field(description="Metric names this Node reports.")

    @classmethod
    def of(cls, node: Node) -> Self:
        return cls(
            id=node.node_id,
            name=node.name,
            kind=node.kind,
            last_seen=node.last_seen_at,
            stale=node.stale,
            metrics=[m.name for m in node.capabilities.metrics],
        )


class NodeList(BaseModel):
    nodes: list[NodeSummary]


class MetricInfo(BaseModel):
    name: str
    unit: str


class SourceCapability(BaseModel):
    source: str = Field(description="Where the metrics are read from, e.g. `powercap`.")
    metrics: list[MetricInfo]


class NodeDescription(BaseModel):
    id: UUID
    name: str
    kind: NodeKind
    registered_at: datetime
    last_seen: datetime | None = Field(description="Last batch ingested; null if never.")
    stale: bool
    sources: list[SourceCapability] = Field(
        description="The Node's Capabilities: the only metrics it can report, by Source."
    )
    unavailable_sources: list[UnavailableSource] = Field(
        default_factory=list,
        description="Sources the Node's Collector looked for and could not use, with the "
        "reason (e.g. no GPU, or a counter that needs permission). Empty if none were reported.",
    )

    @classmethod
    def of(cls, node: Node) -> Self:
        by_source: dict[str, list[MetricInfo]] = {}
        for m in node.capabilities.metrics:
            by_source.setdefault(m.source, []).append(MetricInfo(name=m.name, unit=m.unit))
        return cls(
            id=node.node_id,
            name=node.name,
            kind=node.kind,
            registered_at=node.registered_at,
            last_seen=node.last_seen_at,
            stale=node.stale,
            sources=[SourceCapability(source=s, metrics=ms) for s, ms in sorted(by_source.items())],
            unavailable_sources=node.capabilities.unavailable_sources,
        )


class MetricPoint(BaseModel):
    t: datetime = Field(description="Sample time, or start of the rollup bucket.")
    avg: float
    min: float
    max: float
    count: int = Field(description="Samples behind this point (1 at `raw` resolution).")


class MetricPoints(BaseModel):
    node_id: UUID
    node: str
    metric: str
    unit: str | None
    resolution: Resolution
    start: datetime
    end: datetime
    points: list[MetricPoint] = Field(description="Oldest first.")

    @classmethod
    def of(cls, node: Node, series: MetricSeries) -> Self:
        points = [
            MetricPoint(t=p.time, avg=p.value, min=p.min, max=p.max, count=p.count)
            if isinstance(p, RollupPoint)
            else MetricPoint(t=p.time, avg=p.value, min=p.value, max=p.value, count=1)
            for p in series.points
        ]
        return cls(
            node_id=node.node_id,
            node=node.name,
            metric=series.metric,
            unit=series.unit,
            resolution=series.resolution,
            start=series.start,
            end=series.end,
            points=points,
        )


class AnomalyItem(BaseModel):
    node_id: UUID
    node: str = Field(description="The Node's name.")
    metric: str
    start: datetime
    end: datetime | None = Field(description="Null while the Anomaly is still going on.")
    peak_z: float = Field(description="Highest z-score against the rolling baseline.")
    peak_value: float = Field(description="The metric's value at the peak, in its unit.")


NOT_AVAILABLE = (
    "Anomaly detection is not available on this platform yet (the API does not serve"
    " `/v1/anomalies`). Look at the metrics directly, e.g. with `get_metrics` or"
    " `compare_nodes`."
)


class AnomalyReport(BaseModel):
    available: bool = Field(description="False where the platform does not detect Anomalies.")
    note: str | None = Field(default=None, description="Why `available` is false.")
    start: datetime
    end: datetime
    anomalies: list[AnomalyItem] = Field(description="Latest start first.")

    @classmethod
    def of(
        cls,
        start: datetime,
        end: datetime,
        found: list[Anomaly] | None,
        names: Mapping[UUID, str],
    ) -> Self:
        if found is None:
            return cls(available=False, note=NOT_AVAILABLE, start=start, end=end, anomalies=[])
        items = [
            AnomalyItem(
                node_id=a.node_id,
                node=names.get(a.node_id, str(a.node_id)),
                metric=a.metric,
                start=a.start,
                end=a.end,
                peak_z=a.peak_z,
                peak_value=a.peak_value,
            )
            for a in sorted(found, key=lambda a: a.start, reverse=True)
        ]
        return cls(available=True, start=start, end=end, anomalies=items)


class EventsAround(BaseModel):
    node_id: UUID
    node: str
    timestamp: datetime
    start: datetime = Field(description="`timestamp - window`.")
    end: datetime = Field(description="`timestamp + window`.")
    anomalies: AnomalyReport = Field(description="This Node's Anomalies in [start, end).")
    processes: ProcessesAround = Field(
        description="Top processes in [start, end] (`top`, busiest first) and the snapshot"
        " nearest `timestamp`."
    )
    attribution: Attribution = Field(
        description="Estimated per-process share of the Node's power over [start, end):"
        " an estimate (`estimate: true`), never a measurement."
    )
