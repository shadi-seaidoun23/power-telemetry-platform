"""Process snapshots sent alongside Samples, and the Attribution estimates built on them."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field

from ptp_contracts.times import CollectorTime


def _integral_float_to_int(value: object) -> object:
    return int(value) if isinstance(value, float) and value.is_integer() else value


JsonInt = Annotated[int, BeforeValidator(_integral_float_to_int), Field(strict=True)]
"""A JSON integer as JSON Schema means it (`5` or `5.0`), but not `true` or `"5"`."""


class ProcessSnapshot(BaseModel):
    """One of a Node's top processes at one instant, as seen by its Collector.

    Edge programs send the top 5 by CPU (and GPU where the Node has one) each interval.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    time: CollectorTime = Field(description="When the Collector took the snapshot.")
    # Bounds are the columns' (smallint, integer).
    rank: JsonInt = Field(ge=1, le=32_767, description="1 = the busiest process at that instant.")
    pid: JsonInt = Field(ge=0, le=2_147_483_647)
    # PostgreSQL text cannot hold NUL.
    name: str = Field(
        min_length=1,
        max_length=256,
        pattern=r"^[^\x00]+$",
        description="Process name, e.g. `python3`.",
    )
    cpu_pct: float = Field(
        ge=0,
        allow_inf_nan=False,
        strict=True,
        description="CPU use in percent of one core (psutil semantics), so it can exceed 100.",
    )
    gpu_pct: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
        strict=True,
        description="GPU use in percent, or null where the Node has no per-process GPU data.",
    )


class ProcessAtInstant(BaseModel):
    rank: int
    pid: int
    name: str
    cpu_pct: float
    gpu_pct: float | None


class InstantSnapshot(BaseModel):
    """Every process recorded at one instant, busiest first."""

    time: AwareDatetime
    processes: list[ProcessAtInstant]


class ProcessActivity(BaseModel):
    """One process over a window of snapshots."""

    pid: int
    name: str
    cpu_pct_avg: float = Field(
        description="Average over the window's snapshots; where the process is missing from a"
        " snapshot (not in its top N) it counts as 0."
    )
    cpu_pct_max: float
    gpu_pct_avg: float | None = Field(description="As `cpu_pct_avg`; null without GPU data.")
    seen: int = Field(description="Number of the window's snapshots this process is in.")


class ProcessesAround(BaseModel):
    """Response of `GET /v1/nodes/{id}/processes`: the top processes in [at - window, at +
    window]."""

    node_id: UUID
    at: AwareDatetime
    start: AwareDatetime
    end: AwareDatetime
    snapshot_count: int = Field(description="Distinct snapshot instants in the window.")
    nearest: InstantSnapshot | None = Field(description="The snapshot closest to `at`.")
    top: list[ProcessActivity] = Field(description="Busiest first, by `cpu_pct_avg`.")


ATTRIBUTION_METHOD = "cpu-gpu-time-share"

ATTRIBUTION_METHOD_DESCRIPTION = (
    "Each power Sample is matched to the process snapshot nearest in time (within"
    " {max_age_s:g} s). CPU power (`cpu.package.power_w`) is split across that snapshot's"
    " processes in proportion to their CPU use; GPU power (`gpu.N.power_w`) in proportion to"
    " their GPU use, or CPU use where the snapshot has no GPU data. Only the top processes are"
    " in a snapshot, so idle power and the power of smaller processes are spread over them."
    " Power Samples with no snapshot nearby stay unattributed. Energy assumes the power"
    " Samples cover the window evenly. No Source measures per-process power: this is an"
    " estimate."
)


class ProcessShare(BaseModel):
    """One process's estimated share of a Node's power over a window."""

    pid: int
    name: str
    share: float = Field(description="Fraction of the window's average power, 0 to 1.")
    power_w: float = Field(description="Estimated average power over the window, in W.")
    energy_j: float = Field(description="Estimated energy over the window, in J.")
    cpu_seconds: float = Field(description="CPU time over the window, in core-seconds.")


class Attribution(BaseModel):
    """Response of `GET /v1/nodes/{id}/attribution`: an estimate, never a measurement."""

    node_id: UUID
    start: AwareDatetime
    end: AwareDatetime
    estimate: Literal[True] = True
    method: str = Field(description="Name of the estimation method.")
    method_description: str
    power_metrics: list[str] = Field(description="The power metrics that were split.")
    power_w: float = Field(description="The Node's average power over the window, in W.")
    energy_j: float = Field(description="`power_w` times the window's length, in J.")
    unattributed_power_w: float = Field(
        description="Power from Samples with no process snapshot nearby, in W."
    )
    processes: list[ProcessShare] = Field(
        description="Largest first. Their `power_w` plus `unattributed_power_w` is `power_w`."
    )


class WorkloadEfficiency(BaseModel):
    """One workload (all processes of one name, across Nodes) over a window."""

    name: str
    energy_j: float = Field(description="Estimated energy, in J (see Attribution).")
    cpu_seconds: float
    joules_per_cpu_second: float
    node_ids: list[UUID]


class EfficiencyRanking(BaseModel):
    """Response of `GET /v1/efficiency`: workloads, least efficient first."""

    start: AwareDatetime
    end: AwareDatetime
    estimate: Literal[True] = True
    method: str
    workloads: list[WorkloadEfficiency] = Field(
        description="By `joules_per_cpu_second`, highest first. Workloads with no CPU time are"
        " left out."
    )
