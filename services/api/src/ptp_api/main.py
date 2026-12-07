"""FastAPI application factory: builds the shared state and wires the routers in `routes`."""

import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import psycopg
from fastapi import FastAPI, Request, Response, status
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool

from ptp_api import logs
from ptp_api.migrations import migrate
from ptp_api.policies import apply_retention
from ptp_api.routes import anomalies, compare, ingest, metrics, nodes, platform, processes
from ptp_api.routes.deps import Platform
from ptp_api.routes.platform import SERVICE_VERSION
from ptp_api.settings import Settings
from ptp_api.telemetry import ApiMetrics
from ptp_contracts import SampleBatch

log = logging.getLogger(__name__)

# A caller-chosen X-Request-ID is kept if it looks like an ID; otherwise one is made up.
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")

_ROUTERS = (
    platform.router,
    nodes.router,
    ingest.router,
    metrics.router,
    compare.router,
    processes.router,
    anomalies.router,
)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    state = Platform(settings=settings, pool=_pool(settings), metrics=ApiMetrics())

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        migrate(settings.database_url)
        apply_retention(settings)
        state.pool.open(wait=True)
        try:
            yield
        finally:
            state.pool.close()

    app = FastAPI(
        title="Power & Telemetry Monitoring API", version=SERVICE_VERSION, lifespan=lifespan
    )
    app.state.platform = state
    _add_observability(app, state.metrics)
    for router in _ROUTERS:
        app.include_router(router)
    _document_ingest_body(app)
    return app


def _pool(settings: Settings) -> ConnectionPool:
    return ConnectionPool(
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


def _add_observability(app: FastAPI, metrics: ApiMetrics) -> None:
    """Request logs, request IDs, latency metrics and the 503 for a missing database."""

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


def _document_ingest_body(app: FastAPI) -> None:
    # `/v1/ingest` parses its body itself, so FastAPI does not add the body's models to
    # the components its request body refers to; they are added here.
    default_openapi = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema = default_openapi()  # cached on the app, so this runs once
        body = SampleBatch.model_json_schema(ref_template="#/components/schemas/{model}")
        components = schema["components"]["schemas"]
        components.update(body.pop("$defs", {}))
        components["SampleBatch"] = body
        return schema

    app.openapi = openapi  # type: ignore[method-assign]
