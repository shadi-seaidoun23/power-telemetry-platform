"""The time an edge program stamps on what it sends."""

from datetime import datetime, timedelta
from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, Field

MAX_UTC_OFFSET = timedelta(hours=14)


def _real_utc_offset(time: datetime) -> datetime:
    # Real offsets run from -12:00 to +14:00; PostgreSQL refuses those past ±15:59.
    offset = time.utcoffset()
    if offset is not None and abs(offset) > MAX_UTC_OFFSET:
        raise ValueError("UTC offset must be within ±14:00")
    return time


CollectorTime = Annotated[
    AwareDatetime,
    # Strict: a date-time string, as the schema says; lax mode would take a Unix timestamp.
    Field(strict=True),
    AfterValidator(_real_utc_offset),
]
"""A timezone-aware instant taken on the Collector's clock, with a real UTC offset."""
