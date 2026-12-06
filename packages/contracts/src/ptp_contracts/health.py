"""Platform health models."""

from typing import Literal

from pydantic import BaseModel


class Health(BaseModel):
    """Body of `GET /healthz`: the process is up, and which version it runs."""

    status: Literal["ok"] = "ok"
    version: str
