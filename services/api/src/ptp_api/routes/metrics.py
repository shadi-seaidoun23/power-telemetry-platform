"""One metric of one Node over a window, raw or rolled up."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import AwareDatetime

from ptp_api import samples
from ptp_api.routes.deps import Config, Db, check_window, not_found, unprocessable
from ptp_contracts import MetricName, MetricSeries, Resolution

router = APIRouter(tags=["read"])

_COARSER_HINT: dict[Resolution, str] = {
    "raw": "Use a coarser `resolution` (`1m` or `1h`) or a shorter window.",
    "1m": "Use a coarser `resolution` (`1h`) or a shorter window.",
    "1h": "Use a shorter window.",
}


@router.get(
    "/v1/nodes/{node_id}/metrics",
    response_model=MetricSeries,
    summary="One metric of one Node over [start, end)",
    responses={
        404: {"description": "No such Node"},
        422: unprocessable("Invalid parameters, or more points than one response carries"),
    },
)
def node_metrics(
    conn: Db,
    settings: Config,
    node_id: UUID,
    metric: Annotated[MetricName, Query()],
    start: AwareDatetime,
    end: AwareDatetime,
    resolution: Resolution = "raw",
) -> MetricSeries:
    check_window(start, end)
    if not samples.node_exists(conn, node_id):
        raise not_found(node_id)
    try:
        unit, points = samples.read_series(
            conn, node_id, metric, start, end, resolution, settings.read_max_points
        )
    except samples.TooManyPoints:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"More than {settings.read_max_points} points in this window at"
            f" `{resolution}` resolution. {_COARSER_HINT[resolution]}",
        ) from None
    return MetricSeries(
        node_id=node_id,
        metric=metric,
        unit=unit,
        resolution=resolution,
        start=start,
        end=end,
        points=points,
    )
