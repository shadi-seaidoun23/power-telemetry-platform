"""One metric across the fleet, ranked."""

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import AwareDatetime

from ptp_api import samples
from ptp_api.routes.deps import Db, check_window, unprocessable
from ptp_contracts import MetricComparison, MetricName

router = APIRouter(tags=["read"])


@router.get(
    "/v1/compare",
    response_model=MetricComparison,
    summary="One metric across Nodes over [start, end), ranked by average",
    description="Computed from raw Samples, so `p95` is exact. Nodes with no Samples of the"
    " metric in the window are left out.",
    responses={422: unprocessable("Invalid parameters, or `end` not after `start`")},
)
def compare_nodes(
    conn: Db,
    metric: Annotated[MetricName, Query()],
    start: AwareDatetime,
    end: AwareDatetime,
) -> MetricComparison:
    check_window(start, end)
    unit, stats = samples.compare(conn, metric, start, end)
    return MetricComparison(metric=metric, unit=unit, start=start, end=end, nodes=stats)
