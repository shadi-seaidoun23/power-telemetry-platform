"""Anomalies found by the detector."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import AwareDatetime

from ptp_api import anomalies
from ptp_api.routes.deps import Db, check_window, unprocessable
from ptp_contracts import Anomaly

router = APIRouter(tags=["read"])


@router.get(
    "/v1/anomalies",
    response_model=list[Anomaly],
    summary="Anomalies overlapping [start, end), for one Node or the whole fleet",
    description="An Anomaly overlaps the window when it starts before `end` and ends after"
    " `start`; one still going on (`end: null`) overlaps every window after its start."
    " Oldest start first. A `node` the platform does not know has no Anomalies. Anomalies"
    " from every detector version are served (after a settings change, old and new ones"
    " side by side) unless `detector_version` names one.",
    responses={422: unprocessable("Invalid parameters, or `end` not after `start`")},
)
def list_anomalies(
    conn: Db,
    start: AwareDatetime,
    end: AwareDatetime,
    node: Annotated[UUID | None, Query(description="Only this Node's Anomalies.")] = None,
    detector_version: Annotated[
        str | None,
        Query(
            description="Only Anomalies found by this detector version (as in each"
            " Anomaly's `detector_version`). Default: every version.",
            # Printable ASCII, as every version is: a NUL byte must not reach PostgreSQL.
            pattern=r"^[ -~]{1,200}$",
        ),
    ] = None,
) -> list[Anomaly]:
    check_window(start, end)
    return anomalies.overlapping(conn, start, end, node, detector_version)
