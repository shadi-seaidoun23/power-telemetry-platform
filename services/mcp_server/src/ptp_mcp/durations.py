"""Windows as an agent writes them: `90s`, `15m`, `1h`, `2d`, or ISO 8601 (`PT1H`)."""

import re
from datetime import timedelta

from pydantic import TypeAdapter, ValidationError

_SHORT = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(s|m|h|d|w)\s*$", re.IGNORECASE)
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
_iso = TypeAdapter(timedelta)


def parse_window(text: str) -> timedelta:
    """A positive duration; raises ValueError (with examples) for anything else."""
    short = _SHORT.match(text)
    if short:
        window = timedelta(**{_UNITS[short[2].lower()]: float(short[1])})
    else:
        try:
            window = _iso.validate_python(text.strip())
        except ValidationError:
            window = timedelta(0)
    if window <= timedelta(0):
        raise ValueError(
            f"Cannot read window {text!r}: give a positive duration such as `90s`, `15m`,"
            " `1h`, `2d` or ISO 8601 `PT1H`."
        )
    return window
