"""Typed client for the public `/v1` API: the MCP server's only data source (ADR-0003)."""

from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx2
from pydantic import TypeAdapter

from ptp_contracts import (
    Attribution,
    EfficiencyRanking,
    MetricComparison,
    MetricSeries,
    Node,
    ProcessesAround,
    Resolution,
)
from ptp_mcp.anomalies import Anomaly

_nodes = TypeAdapter(list[Node])
_anomalies = TypeAdapter(list[Anomaly])


class ApiError(Exception):
    """The API answered with an error status; `detail` is its explanation."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


class ApiUnreachable(Exception):
    """The API could not be reached at all (down, wrong URL, timeout)."""


class FleetApi:
    """One method per `/v1` read endpoint, returning the shared contract models."""

    def __init__(self, base_url: str, timeout_s: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s

    async def list_nodes(self) -> list[Node]:
        return _nodes.validate_python(await self._get("/v1/nodes"))

    async def node(self, node_id: UUID) -> Node:
        return Node.model_validate(await self._get(f"/v1/nodes/{node_id}"))

    async def metrics(
        self, node_id: UUID, metric: str, start: datetime, end: datetime, resolution: Resolution
    ) -> MetricSeries:
        params = {"metric": metric, "resolution": resolution, **_window(start, end)}
        return MetricSeries.model_validate(await self._get(f"/v1/nodes/{node_id}/metrics", params))

    async def compare(self, metric: str, start: datetime, end: datetime) -> MetricComparison:
        params = {"metric": metric, **_window(start, end)}
        return MetricComparison.model_validate(await self._get("/v1/compare", params))

    async def anomalies(
        self, start: datetime, end: datetime, node_id: UUID | None = None
    ) -> list[Anomaly] | None:
        """Anomalies in the window, or None where this API does not serve them (404)."""
        params = _window(start, end)
        if node_id is not None:
            params["node"] = str(node_id)
        try:
            return _anomalies.validate_python(await self._get("/v1/anomalies", params))
        except ApiError as e:
            # Tools resolve the Node first, so a 404 here means the route itself is missing.
            if e.status == 404:
                return None
            raise

    async def processes(self, node_id: UUID, at: datetime, window_s: float) -> ProcessesAround:
        params = {"at": at.isoformat(), "window": str(window_s)}
        return ProcessesAround.model_validate(
            await self._get(f"/v1/nodes/{node_id}/processes", params)
        )

    async def attribution(self, node_id: UUID, start: datetime, end: datetime) -> Attribution:
        return Attribution.model_validate(
            await self._get(f"/v1/nodes/{node_id}/attribution", _window(start, end))
        )

    async def efficiency(self, start: datetime, end: datetime) -> EfficiencyRanking:
        return EfficiencyRanking.model_validate(
            await self._get("/v1/efficiency", _window(start, end))
        )

    async def _get(self, path: str, params: Mapping[str, str] | None = None) -> Any:
        try:
            async with httpx2.AsyncClient(base_url=self.base_url, timeout=self._timeout_s) as http:
                response = await http.get(path, params=params)
        except httpx2.HTTPError as e:
            raise ApiUnreachable(
                f"Could not reach the platform API at {self.base_url} ({type(e).__name__})."
            ) from e
        if response.is_success:
            return response.json()
        raise ApiError(response.status_code, _detail(response))


def _window(start: datetime, end: datetime) -> dict[str, str]:
    return {"start": start.isoformat(), "end": end.isoformat()}


def _detail(response: httpx2.Response) -> str:
    """The API's own explanation: FastAPI's `detail`, flattened if it is a validation list."""
    try:
        detail = response.json().get("detail")
    except ValueError:
        return response.text or response.reason_phrase
    if isinstance(detail, list):
        return "; ".join(
            f"{'.'.join(str(p) for p in d.get('loc', [])[1:])}: {d.get('msg')}" for d in detail
        )
    return str(detail)
