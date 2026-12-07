"""`POST /v1/ingest`: a Node's batch of Samples (and process snapshots), stored once."""

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from ptp_api import samples
from ptp_api.routes.deps import Config, Db, Metrics, ingesting_node
from ptp_api.settings import Settings
from ptp_api.telemetry import ApiMetrics
from ptp_contracts import IngestResult, SampleBatch

log = logging.getLogger(__name__)

router = APIRouter(tags=["ingest"])


@router.post(
    "/v1/ingest",
    response_model=IngestResult,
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
                "application/json": {"schema": {"$ref": "#/components/schemas/HTTPValidationError"}}
            },
        },
    },
)
async def ingest(
    request: Request,
    conn: Db,
    settings: Config,
    metrics: Metrics,
    node_id: Annotated[UUID, Depends(ingesting_node)],
) -> IngestResult:
    # The body is parsed here, not by FastAPI, so that size limits answer 413 before
    # the body is read in full and validated.
    body = await _read_body(request, settings.ingest_max_bytes)
    batch = _parse(body)
    _check_counts(batch, settings)
    result = await run_in_threadpool(samples.store_batch, conn, node_id, batch)
    _record(batch, result, settings, metrics)
    return result


async def _read_body(request: Request, max_bytes: int) -> bytes:
    """The body, refused with 413 as soon as it is known to exceed `max_bytes`."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise _too_large(f"Body is {declared} bytes; the limit is {max_bytes}.")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > max_bytes:
            raise _too_large(f"Body exceeds the limit of {max_bytes} bytes.")
    return bytes(body)


def _parse(body: bytes) -> SampleBatch:
    """The body as a SampleBatch, or FastAPI's usual 422."""
    try:
        return SampleBatch.model_validate_json(body)
    except ValidationError as exc:
        raise RequestValidationError(
            exc.errors(include_url=False, include_input=False), body=None
        ) from exc


def _check_counts(batch: SampleBatch, settings: Settings) -> None:
    """413 if the batch carries more Samples or process snapshots than allowed."""
    if len(batch.samples) > settings.ingest_max_samples:
        raise _too_large(
            f"Batch has {len(batch.samples)} Samples; the limit is {settings.ingest_max_samples}."
        )
    if len(batch.processes) > settings.ingest_max_processes:
        raise _too_large(
            f"Batch has {len(batch.processes)} process snapshots; the limit is "
            f"{settings.ingest_max_processes}."
        )


def _record(
    batch: SampleBatch, result: IngestResult, settings: Settings, metrics: ApiMetrics
) -> None:
    """Count and log the stored batch, flagging Collector clock skew."""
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


def _too_large(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail=detail)
