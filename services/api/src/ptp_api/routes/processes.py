"""Process snapshots and the estimates built on them: Attribution and workload efficiency."""

from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import AwareDatetime

from ptp_api import attribution, processes
from ptp_api.routes.deps import Config, Db, Duration, check_window, existing_node, unprocessable
from ptp_contracts import Attribution, EfficiencyRanking, ProcessesAround

router = APIRouter(tags=["read"])

MAX_PROCESS_WINDOW = timedelta(hours=6)

ExistingNode = Annotated[UUID, Depends(existing_node)]


@router.get(
    "/v1/nodes/{node_id}/processes",
    response_model=ProcessesAround,
    summary="The top processes on one Node in [at - window, at + window]",
    responses={
        404: {"description": "No such Node"},
        422: unprocessable("Invalid parameters, or `window` out of range"),
    },
)
def node_processes(
    conn: Db,
    node_id: ExistingNode,
    at: AwareDatetime,
    window: Annotated[
        Duration,
        Query(description="Half-width of the window: ISO 8601 (`PT1M`) or seconds."),
    ] = timedelta(minutes=1),
) -> ProcessesAround:
    if window <= timedelta(0) or window > MAX_PROCESS_WINDOW:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"`window` must be positive and at most {MAX_PROCESS_WINDOW}.",
        )
    return processes.around(conn, node_id, at, window)


@router.get(
    "/v1/nodes/{node_id}/attribution",
    response_model=Attribution,
    summary="Estimated per-process share of one Node's power over [start, end)",
    description="Always an estimate (`estimate: true`), never a measurement: no Source"
    " gives per-process watts. `method` names how it was estimated.",
    responses={
        404: {"description": "No such Node"},
        422: unprocessable("Invalid parameters, or `end` not after `start`"),
    },
)
def node_attribution(
    conn: Db, settings: Config, node_id: ExistingNode, start: AwareDatetime, end: AwareDatetime
) -> Attribution:
    check_window(start, end)
    return attribution.attribute(conn, node_id, start, end, settings.attribution_snapshot_max_age_s)


@router.get(
    "/v1/efficiency",
    response_model=EfficiencyRanking,
    summary="Workloads across Nodes ranked by estimated energy per CPU-second",
    description="Built on Attribution, so it is an estimate too (`estimate: true`).",
    responses={422: unprocessable("Invalid parameters, or `end` not after `start`")},
)
def workload_efficiency(
    conn: Db, settings: Config, start: AwareDatetime, end: AwareDatetime
) -> EfficiencyRanking:
    check_window(start, end)
    return attribution.efficiency(conn, start, end, settings.attribution_snapshot_max_age_s)
