"""What every router needs: the app's settings, connection pool and metrics, and the
request dependencies and response helpers built on them."""

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg import Connection
from psycopg_pool import ConnectionPool
from pydantic import AwareDatetime, BeforeValidator

from ptp_api import logs, samples
from ptp_api.settings import Settings
from ptp_api.telemetry import ApiMetrics


@dataclass(frozen=True)
class Platform:
    """The per-app state routes share; kept on `app.state.platform`."""

    settings: Settings
    pool: ConnectionPool
    metrics: ApiMetrics


def platform(request: Request) -> Platform:
    state: Platform = request.app.state.platform
    return state


def settings(request: Request) -> Settings:
    return platform(request).settings


def api_metrics(request: Request) -> ApiMetrics:
    return platform(request).metrics


def db(request: Request) -> Iterator[Connection]:
    with platform(request).pool.connection() as conn:
        yield conn


Db = Annotated[Connection, Depends(db)]
Config = Annotated[Settings, Depends(settings)]
Metrics = Annotated[ApiMetrics, Depends(api_metrics)]

bearer = HTTPBearer(auto_error=False, description="The Node's token.")
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


def ingesting_node(conn: Db, creds: Bearer) -> UUID:
    """The Node whose token the request carries; 401 without a known one."""
    node_id = None if creds is None else samples.authenticate(conn, creds.credentials)
    if node_id is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            detail="A valid Node token is required (Authorization: Bearer <token>).",
            headers={"WWW-Authenticate": "Bearer"},
        )
    logs.bind(node_id=str(node_id))
    return node_id


def existing_node(conn: Db, node_id: UUID) -> UUID:
    """The path's Node ID; 404 if the platform does not know it."""
    if not samples.node_exists(conn, node_id):
        raise not_found(node_id)
    return node_id


def _seconds_or_iso(value: object) -> object:
    """Query strings arrive as text; a plain finite number there means seconds. Anything else
    stays text, so `INF` or `NaN` fails validation as text (a 422 whose body can be JSON)."""
    if isinstance(value, str):
        try:
            seconds = float(value)
        except ValueError:
            return value
        return seconds if math.isfinite(seconds) else value
    return value


_NUMBER = re.compile(r"^\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?\s*$")


def _not_a_number(value: object) -> object:
    """Pydantic would read a bare number as Unix seconds; the document says `date-time`."""
    if isinstance(value, str) and _NUMBER.match(value):
        raise ValueError("expected an ISO 8601 date-time with a timezone, not a number")
    return value


Instant = Annotated[AwareDatetime, BeforeValidator(_not_a_number)]
"""A query-string moment: ISO 8601 with a timezone, e.g. `2026-12-07T09:00:00Z`."""

Duration = Annotated[timedelta, BeforeValidator(_seconds_or_iso)]
"""A duration given as ISO 8601 (`PT1M`) or a number of seconds (`60`)."""


def not_found(node_id: UUID) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"No Node with ID {node_id}.")


def check_window(start: AwareDatetime, end: AwareDatetime) -> None:
    if end <= start:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="`end` must be after `start`."
        )


def unprocessable(description: str) -> dict[str, Any]:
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
