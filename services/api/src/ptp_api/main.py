"""FastAPI application factory."""

import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import timedelta
from importlib.metadata import version
from typing import Annotated, Any
from uuid import UUID, uuid4

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from psycopg import Connection
from psycopg_pool import ConnectionPool
from pydantic import AwareDatetime, BeforeValidator, ValidationError

from ptp_api import anomalies, attribution, logs, nodes, processes, samples
from ptp_api.migrations import migrate
from ptp_api.policies import apply_retention
from ptp_api.settings import Settings
from ptp_api.telemetry import ApiMetrics
from ptp_contracts import (
    Anomaly,
    Attribution,
    EfficiencyRanking,
    Health,
    IngestResult,
    MetricComparison,
    MetricName,
    MetricSeries,
    Node,
    NodeCredentials,
    NodeRegistration,
    ProcessesAround,
    Readiness,
    Resolution,
    SampleBatch,
)

log = logging.getLogger(__name__)

SERVICE_VERSION = version("ptp-api")

# A caller-chosen X-Request-ID is kept if it looks like an ID; otherwise one is made up.
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def _seconds_or_iso(value: object) -> object:
    """Query strings arrive as text; a plain number there means seconds."""
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return value
    return value


Duration = Annotated[timedelta, BeforeValidator(_seconds_or_iso)]
"""A duration given as ISO 8601 (`PT1M`) or a number of seconds (`60`)."""

_bearer = HTTPBearer(auto_error=False, description="The Node's token.")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    metrics = ApiMetrics()
    pool = ConnectionPool(
        settings.database_url,
        open=False,
        min_size=1,
        max_size=10,
        timeout=settings.db_timeout_s,
        # Checked on checkout, so a connection broken while the database was away is
        # replaced rather than handed to a request.
        check=ConnectionPool.check_connection,
        # Autocommit: each `conn.transaction()` block is one real transaction.
        kwargs={
            "autocommit": True,
            "options": "-c TimeZone=UTC",
            "connect_timeout": max(1, round(settings.db_timeout_s)),
        },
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

    @app.exception_handler(psycopg.OperationalError)
    async def database_unavailable(request: Request, exc: psycopg.OperationalError) -> Response:
        # Raised when no connection can be had (PoolTimeout) or one drops mid-request.
        metrics.db_unavailable.inc()
        log.error("database unavailable: %s", exc, extra={"error": type(exc).__name__})
        return JSONResponse(
            {"detail": "The database is unavailable; retry later."},
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            headers={"Retry-After": "5"},
        )

    @app.middleware("http")
    async def observe(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        request_id = request.headers.get("x-request-id", "")
        if not _REQUEST_ID.match(request_id):
            request_id = uuid4().hex
        logs.start_request(request_id)
        response = await call_next(request)
        elapsed = time.perf_counter() - started
        response.headers["X-Request-ID"] = request_id
        route = request.scope.get("route")
        template = getattr(route, "path", "unmatched")
        log.info(
            "%s %s %d",
            request.method,
            request.url.path,
            response.status_code,
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round(elapsed * 1000, 2),
            },
        )
        metrics.request_latency.labels(request.method, template, str(response.status_code)).observe(
            elapsed
        )
        if template == "/v1/ingest" and response.status_code >= 400:
            metrics.ingest_batches.labels("rejected").inc()
        return response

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
        logs.bind(node_id=str(node_id))
        return node_id

    @app.get("/healthz", response_model=Health, tags=["platform"])
    def healthz() -> Health:
        return Health(version=SERVICE_VERSION)

    @app.get(
        "/readyz",
        response_model=Readiness,
        response_model_exclude_none=True,
        tags=["platform"],
        responses={503: {"model": Readiness, "description": "The database is unreachable"}},
    )
    def readyz(response: Response) -> Readiness:
        try:
            with pool.connection() as conn:
                conn.execute("SELECT 1")
        except psycopg.OperationalError as exc:
            metrics.db_unavailable.inc()
            log.warning("not ready: database unavailable: %s", exc)
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return Readiness(status="unavailable", detail="The database is unreachable.")
        return Readiness(status="ready")

    @app.get("/metrics", tags=["platform"], response_class=Response)
    def prometheus_metrics() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    @app.post(
        "/v1/nodes/register",
        response_model=NodeCredentials,
        status_code=status.HTTP_201_CREATED,
        tags=["nodes"],
        summary="Register a Node with its Capabilities, or re-register it with its token",
        # The token is optional: without one a new Node is registered.
        openapi_extra={"security": [{"HTTPBearer": []}, {}]},
        responses={
            200: {"description": "Re-registered: the Node's Capabilities were replaced"},
            400: {"description": "Body could not be decoded (not UTF-8)"},
            401: {"description": "The token given belongs to no Node"},
            409: {"description": "Name taken by another Node, or a unit differs from the catalog"},
        },
    )
    def register_node(
        conn: Db,
        reg: NodeRegistration,
        response: Response,
        creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> NodeCredentials:
        try:
            result, created = nodes.register(
                conn, reg, None if creds is None else creds.credentials
            )
        except nodes.UnknownToken:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                detail="The token belongs to no Node; register without one to get a new Node.",
                headers={"WWW-Authenticate": "Bearer"},
            ) from None
        except nodes.NameTaken:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail=f"A Node named {reg.name!r} already exists; re-register it with its"
                " token, or choose another name.",
            ) from None
        except nodes.UnitConflict as exc:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail="Units differ from the metric catalog: "
                + "; ".join(
                    f"{metric} is in {known!r}, not {declared!r}"
                    for metric, known, declared in exc.conflicts
                ),
            ) from None
        if not created:
            response.status_code = status.HTTP_200_OK
        return result

    @app.get(
        "/v1/nodes",
        response_model=list[Node],
        tags=["read"],
        summary="Every Node: kind, Capabilities, last-seen time and whether it is stale",
    )
    def list_nodes(conn: Db) -> list[Node]:
        return nodes.list_all(conn, stale_after_s=settings.node_stale_after_s)

    @app.get(
        "/v1/nodes/{node_id}",
        response_model=Node,
        tags=["read"],
        summary="One Node: kind, Capabilities, last-seen time and whether it is stale",
        responses={404: {"description": "No such Node"}},
    )
    def node_detail(conn: Db, node_id: UUID) -> Node:
        node = nodes.get(conn, node_id, stale_after_s=settings.node_stale_after_s)
        if node is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"No Node with ID {node_id}.")
        return node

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
            422: {
                "description": "Body is not a valid SampleBatch",
                "content": {
                    "application/json": {
                        "schema": {"$ref": "#/components/schemas/HTTPValidationError"}
                    }
                },
            },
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
        if len(batch.processes) > settings.ingest_max_samples:
            raise _too_large(
                f"Batch has {len(batch.processes)} process snapshots; the limit is "
                f"{settings.ingest_max_samples}."
            )
        result = await run_in_threadpool(samples.store_batch, conn, node_id, batch)
        ahead_s = (max(s.time for s in batch.samples) - result.committed_at).total_seconds()
        if ahead_s > settings.clock_skew_threshold_s and not result.duplicate:
            metrics.clock_skew_batches.inc()
            log.warning(
                "clock skew: batch %s has a Sample %.1f s ahead of server time",
                batch.batch_id,
                ahead_s,
                extra={"batch_id": str(batch.batch_id), "ahead_s": round(ahead_s, 3)},
            )
        if result.duplicate:
            metrics.ingest_batches.labels("duplicate").inc()
        else:
            metrics.stored([s.time for s in batch.samples], result.committed_at)
        log.info(
            "batch %s: %d Samples %s",
            batch.batch_id,
            result.accepted,
            "already stored (duplicate)" if result.duplicate else "stored",
            extra={
                "batch_id": str(batch.batch_id),
                "samples": result.accepted,
                "duplicate": result.duplicate,
            },
        )
        return result

    @app.get(
        "/v1/nodes/{node_id}/metrics",
        response_model=MetricSeries,
        tags=["read"],
        summary="One metric of one Node over [start, end)",
        responses={
            404: {"description": "No such Node"},
            422: _unprocessable("Invalid parameters, or more points than one response carries"),
        },
    )
    def node_metrics(
        conn: Db,
        node_id: UUID,
        metric: Annotated[MetricName, Query()],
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

    @app.get(
        "/v1/compare",
        response_model=MetricComparison,
        tags=["read"],
        summary="One metric across Nodes over [start, end), ranked by average",
        description="Computed from raw Samples, so `p95` is exact. Nodes with no Samples of the"
        " metric in the window are left out.",
        responses={422: _unprocessable("Invalid parameters, or `end` not after `start`")},
    )
    def compare_nodes(
        conn: Db,
        metric: Annotated[str, MetricName, Query()],
        start: AwareDatetime,
        end: AwareDatetime,
    ) -> MetricComparison:
        _check_window(start, end)
        unit, stats = samples.compare(conn, metric, start, end)
        return MetricComparison(metric=metric, unit=unit, start=start, end=end, nodes=stats)

    def existing_node(conn: Db, node_id: UUID) -> UUID:
        if not samples.node_exists(conn, node_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"No Node with ID {node_id}.")
        return node_id

    @app.get(
        "/v1/nodes/{node_id}/processes",
        response_model=ProcessesAround,
        tags=["read"],
        summary="The top processes on one Node in [at - window, at + window]",
        responses={
            404: {"description": "No such Node"},
            422: _unprocessable("Invalid parameters, or `window` out of range"),
        },
    )
    def node_processes(
        conn: Db,
        node_id: Annotated[UUID, Depends(existing_node)],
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

    @app.get(
        "/v1/nodes/{node_id}/attribution",
        response_model=Attribution,
        tags=["read"],
        summary="Estimated per-process share of one Node's power over [start, end)",
        description="Always an estimate (`estimate: true`), never a measurement: no Source"
        " gives per-process watts. `method` names how it was estimated.",
        responses={
            404: {"description": "No such Node"},
            422: _unprocessable("Invalid parameters, or `end` not after `start`"),
        },
    )
    def node_attribution(
        conn: Db,
        node_id: Annotated[UUID, Depends(existing_node)],
        start: AwareDatetime,
        end: AwareDatetime,
    ) -> Attribution:
        _check_window(start, end)
        return attribution.attribute(
            conn, node_id, start, end, settings.attribution_snapshot_max_age_s
        )

    @app.get(
        "/v1/efficiency",
        response_model=EfficiencyRanking,
        tags=["read"],
        summary="Workloads across Nodes ranked by estimated energy per CPU-second",
        description="Built on Attribution, so it is an estimate too (`estimate: true`).",
        responses={422: _unprocessable("Invalid parameters, or `end` not after `start`")},
    )
    def workload_efficiency(
        conn: Db, start: AwareDatetime, end: AwareDatetime
    ) -> EfficiencyRanking:
        _check_window(start, end)
        return attribution.efficiency(conn, start, end, settings.attribution_snapshot_max_age_s)

    @app.get(
        "/v1/anomalies",
        response_model=list[Anomaly],
        tags=["read"],
        summary="Anomalies overlapping [start, end), for one Node or the whole fleet",
        description="An Anomaly overlaps the window when it starts before `end` and ends after"
        " `start`; one still going on (`end: null`) overlaps every window after its start."
        " Oldest start first. A `node` the platform does not know has no Anomalies.",
        responses={422: _unprocessable("Invalid parameters, or `end` not after `start`")},
    )
    def list_anomalies(
        conn: Db,
        start: AwareDatetime,
        end: AwareDatetime,
        node: Annotated[UUID | None, Query(description="Only this Node's Anomalies.")] = None,
    ) -> list[Anomaly]:
        _check_window(start, end)
        return anomalies.overlapping(conn, start, end, node)

    default_openapi = app.openapi

    def openapi() -> dict[str, Any]:
        # `/v1/ingest` parses its body itself, so FastAPI does not add the body's models to
        # the components its request body refers to; they are added here.
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema = default_openapi()  # cached on the app, so this runs once
        body = SampleBatch.model_json_schema(ref_template="#/components/schemas/{model}")
        components = schema["components"]["schemas"]
        components.update(body.pop("$defs", {}))
        components["SampleBatch"] = body
        return schema

    app.openapi = openapi  # type: ignore[method-assign]
    return app


MAX_PROCESS_WINDOW = timedelta(hours=6)


def _unprocessable(description: str) -> dict[str, Any]:
    """A 422: FastAPI's own list of errors, or a sentence for a rule checked by hand."""
    return {
        "description": description,
        "content": {
            "application/json": {
                "schema": {
                    "anyOf": [
                        {"$ref": "#/components/schemas/HTTPValidationError"},
                        {
                            "type": "object",
                            "properties": {"detail": {"type": "string"}},
                            "required": ["detail"],
                        },
                    ]
                }
            }
        },
    }


def _check_window(start: AwareDatetime, end: AwareDatetime) -> None:
    if end <= start:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="`end` must be after `start`."
        )


_COARSER_HINT: dict[Resolution, str] = {
    "raw": "Use a coarser `resolution` (`1m` or `1h`) or a shorter window.",
    "1m": "Use a coarser `resolution` (`1h`) or a shorter window.",
    "1h": "Use a shorter window.",
}


def _too_large(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail=detail)
