"""FastAPI application factory."""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg import Connection
from psycopg_pool import ConnectionPool
from pydantic import AwareDatetime, ValidationError

from ptp_api import samples
from ptp_api.migrations import migrate
from ptp_api.policies import apply_retention
from ptp_api.settings import Settings
from ptp_contracts import (
    Health,
    IngestResult,
    MetricName,
    MetricSeries,
    Resolution,
    SampleBatch,
)

SERVICE_VERSION = version("ptp-api")

_bearer = HTTPBearer(auto_error=False, description="The Node's token.")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    pool = ConnectionPool(
        settings.database_url,
        open=False,
        min_size=1,
        max_size=10,
        # Autocommit: each `conn.transaction()` block is one real transaction.
        kwargs={"autocommit": True, "options": "-c TimeZone=UTC"},
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        migrate(settings.database_url)
        apply_retention(settings)
        pool.open(wait=True)
        try:
            yield
        finally:
            pool.close()

    app = FastAPI(
        title="Power & Telemetry Monitoring API", version=SERVICE_VERSION, lifespan=lifespan
    )

    def db() -> Iterator[Connection]:
        with pool.connection() as conn:
            yield conn

    Db = Annotated[Connection, Depends(db)]

    def ingesting_node(
        conn: Db, creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
    ) -> UUID:
        node_id = None if creds is None else samples.authenticate(conn, creds.credentials)
        if node_id is None:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                detail="A valid Node token is required (Authorization: Bearer <token>).",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return node_id

    @app.get("/healthz", response_model=Health, tags=["platform"])
    def healthz() -> Health:
        return Health(version=SERVICE_VERSION)

    @app.post(
        "/v1/ingest",
        response_model=IngestResult,
        tags=["ingest"],
        summary="Store a batch of Samples from the authenticated Node",
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {"schema": {"$ref": "#/components/schemas/SampleBatch"}}
                },
            }
        },
        responses={
            401: {"description": "Missing or unknown Node token"},
            413: {"description": "Batch larger than the configured limits"},
        },
    )
    async def ingest(
        request: Request,
        conn: Db,
        node_id: Annotated[UUID, Depends(ingesting_node)],
    ) -> IngestResult:
        # The body is parsed here, not by FastAPI, so that size limits answer 413 before
        # the body is read in full and validated.
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > settings.ingest_max_bytes:
            raise _too_large(f"Body is {declared} bytes; the limit is {settings.ingest_max_bytes}.")
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > settings.ingest_max_bytes:
                raise _too_large(f"Body exceeds the limit of {settings.ingest_max_bytes} bytes.")
        try:
            batch = SampleBatch.model_validate_json(body)
        except ValidationError as exc:
            raise RequestValidationError(
                exc.errors(include_url=False, include_input=False), body=None
            ) from exc
        if len(batch.samples) > settings.ingest_max_samples:
            raise _too_large(
                f"Batch has {len(batch.samples)} Samples; the limit is "
                f"{settings.ingest_max_samples}."
            )
        return await run_in_threadpool(samples.store_batch, conn, node_id, batch)

    @app.get(
        "/v1/nodes/{node_id}/metrics",
        response_model=MetricSeries,
        tags=["read"],
        summary="One metric of one Node over [start, end)",
        responses={
            404: {"description": "No such Node"},
            422: {"description": "Invalid parameters, or more points than one response carries"},
        },
    )
    def node_metrics(
        conn: Db,
        node_id: UUID,
        metric: Annotated[str, MetricName, Query()],
        start: AwareDatetime,
        end: AwareDatetime,
        resolution: Resolution = "raw",
    ) -> MetricSeries:
        if end <= start:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, detail="`end` must be after `start`."
            )
        if not samples.node_exists(conn, node_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"No Node with ID {node_id}.")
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

    return app


_COARSER_HINT: dict[Resolution, str] = {
    "raw": "Use a coarser `resolution` (`1m` or `1h`) or a shorter window.",
    "1m": "Use a coarser `resolution` (`1h`) or a shorter window.",
    "1h": "Use a shorter window.",
}


def _too_large(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail=detail)
