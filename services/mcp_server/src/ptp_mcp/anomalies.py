"""The Anomaly as `GET /v1/anomalies` is expected to serve it.

Ticket 09 (the detector) owns that endpoint and is not built yet; this follows the spec's data
model and the dashboard's reading of it (ticket 13). Once 09 merges, replace this with the
contract model it adds to `ptp_contracts`.
"""

from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict


class Anomaly(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str | int
    node_id: UUID
    metric: str
    start: AwareDatetime
    end: AwareDatetime | None
    peak_z: float
    peak_value: float
