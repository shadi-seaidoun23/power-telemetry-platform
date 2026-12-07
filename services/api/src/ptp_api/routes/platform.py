"""Liveness, readiness and the API's own Prometheus metrics."""

import logging
from importlib.metadata import version
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, Response, status
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from ptp_api.routes.deps import Metrics, Platform, platform
from ptp_contracts import Health, Readiness

log = logging.getLogger(__name__)

SERVICE_VERSION = version("ptp-api")

router = APIRouter(tags=["platform"])


@router.get("/healthz", response_model=Health)
def healthz() -> Health:
    return Health(version=SERVICE_VERSION)


@router.get(
    "/readyz",
    response_model=Readiness,
    response_model_exclude_none=True,
    responses={503: {"model": Readiness, "description": "The database is unreachable"}},
)
def readyz(response: Response, state: Annotated[Platform, Depends(platform)]) -> Readiness:
    try:
        with state.pool.connection() as conn:
            conn.execute("SELECT 1")
    except psycopg.OperationalError as exc:
        state.metrics.db_unavailable.inc()
        log.warning("not ready: database unavailable: %s", exc)
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return Readiness(status="unavailable", detail="The database is unreachable.")
    return Readiness(status="ready")


@router.get("/metrics", response_class=Response)
def prometheus_metrics(metrics: Metrics) -> Response:
    return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)
