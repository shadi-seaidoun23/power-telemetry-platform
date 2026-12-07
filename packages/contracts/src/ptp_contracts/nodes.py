"""Node registration, Capabilities and the Node views served back."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from ptp_contracts.samples import MetricName

NodeKind = Literal["real", "simulated"]

SourceName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=64,
        pattern=r"^[a-z0-9_]+$",
        description="The Source a metric is read from, e.g. `powercap`, `hwmon`, `psutil`.",
        examples=["powercap"],
    ),
]


class MetricCapability(BaseModel):
    """One metric a Node can report, with its unit and the Source it is read from."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: MetricName
    # No control characters: PostgreSQL text cannot hold NUL.
    unit: str = Field(min_length=1, max_length=32, pattern=r"^[^\x00-\x1f\x7f]+$", examples=["W"])
    source: SourceName


class UnavailableSource(BaseModel):
    """A Source the Collector looked for but cannot read on this Node, and why."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: SourceName
    reason: str = Field(
        min_length=1,
        max_length=512,
        pattern=r"^[^\x00]+$",
        description="Why the Source cannot be read, e.g. a missing device or a file that "
        "needs permission.",
        examples=["NVML found no NVIDIA GPU"],
    )


class Capabilities(BaseModel):
    """The Sources and metrics a Node actually has, as detected by its Collector."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    metrics: list[MetricCapability] = Field(description="Each metric once.")
    unavailable_sources: list[UnavailableSource] = Field(
        default_factory=list,
        description="Sources the Collector probed and could not use, with the reason. Optional"
        " (added after the first release): empty when the Node reported none.",
    )

    @model_validator(mode="after")
    def _metrics_are_unique(self) -> Self:
        names = [m.name for m in self.metrics]
        if len(names) != len(set(names)):
            raise ValueError("each metric may appear only once")
        return self


NodeName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$",
        description="Display name, unique across Nodes.",
        examples=["sim-1"],
    ),
]


class NodeRegistration(BaseModel):
    """Body of `POST /v1/nodes/register`.

    A new Node registers without a token. A Node that already has one re-registers with
    `Authorization: Bearer <token>`; its name, kind and Capabilities are then replaced.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: NodeName
    kind: NodeKind
    capabilities: Capabilities


class NodeCredentials(BaseModel):
    """Response of `POST /v1/nodes/register`. Keep the token: the platform stores only a hash."""

    node_id: UUID
    token: str


class Node(BaseModel):
    """A Node as served by `GET /v1/nodes` and `GET /v1/nodes/{id}`."""

    node_id: UUID
    name: str
    kind: NodeKind
    capabilities: Capabilities
    registered_at: AwareDatetime
    last_seen_at: AwareDatetime | None = Field(
        description="When the Node's last batch was ingested; null if it never sent one."
    )
    stale: bool = Field(
        description="True when nothing has been heard from the Node (since its last batch, "
        "or since it registered if it never sent one) for longer than the stale threshold."
    )
