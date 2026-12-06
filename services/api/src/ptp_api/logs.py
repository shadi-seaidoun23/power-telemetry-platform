"""Structured JSON logs: one object per line, carrying the request and Node IDs when known."""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, TextIO

# The current request's IDs. A mutable dict, so that IDs learned in a dependency that runs
# in a worker thread (such as the Node ID) are seen by every later line of the request.
_request_ids: ContextVar[dict[str, str] | None] = ContextVar("request_ids", default=None)

# Attributes every LogRecord has; anything else was passed with `extra=` and is logged.
_STANDARD = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime", "taskName"}


def start_request(request_id: str) -> None:
    _request_ids.set({"request_id": request_id})


def bind(**ids: str) -> None:
    """Attach IDs (e.g. `node_id`) to every later log line of the current request."""
    current = _request_ids.get()
    if current is not None:
        current.update(ids)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        line.update(_request_ids.get() or {})
        line.update({k: v for k, v in record.__dict__.items() if k not in _STANDARD})
        if record.exc_info:
            line["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(line, default=str)


def configure_logging(level: str, stream: TextIO | None = None) -> None:
    """Send every log record (uvicorn's included) to `stream` as JSON lines."""
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
