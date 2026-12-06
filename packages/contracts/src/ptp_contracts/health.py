"""Platform health models."""

from typing import Literal

from pydantic import BaseModel


class Health(BaseModel):
    """Body of `GET /healthz`: the process is up, and which version it runs."""

    status: Literal["ok"] = "ok"
    version: str


class Readiness(BaseModel):
    """Body of `GET /readyz`: whether the API can reach its database right now."""

    status: Literal["ready", "unavailable"]
    detail: str | None = None
