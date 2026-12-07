"""Anomalies found by the detector, as `GET /v1/anomalies` serves them."""

from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field

from ptp_contracts.samples import MetricName


class Anomaly(BaseModel):
    """A stretch of time where a Node's metric departed from its own recent behaviour by more
    than the detector's threshold, found in the 1-minute rollups."""

    id: UUID
    node_id: UUID
    metric: MetricName
    start: AwareDatetime = Field(description="Start of the first 1-minute bucket flagged.")
    end: AwareDatetime | None = Field(
        description="End of the last 1-minute bucket flagged (exclusive); null while the"
        " Anomaly is still going on."
    )
    peak_z: float = Field(description="The z-score furthest from 0 (signed: negative for a drop).")
    peak_value: float = Field(description="The 1-minute average at the peak, in the metric's unit.")
    baseline_mean: float = Field(description="Mean of the rolling baseline it departed from.")
    baseline_std: float = Field(
        description="Standard deviation used for the z-score (floored at a small fraction of"
        " the mean, so a near-constant metric does not flag tiny changes)."
    )
    detector_version: str = Field(description="Algorithm and settings that found it.")
