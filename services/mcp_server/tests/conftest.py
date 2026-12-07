"""Seam 3: the MCP server, called through the SDK's in-memory client, against a running API.

The API runs for real (uvicorn on a free port, against the session's Testcontainers
TimescaleDB), so every tool call crosses a real socket, exactly as from Claude Desktop.
"""

import socket
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from itertools import count
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest
import uvicorn
from fastapi import FastAPI, Request
from mcp import Client

from ptp_api.main import create_app
from ptp_api.settings import Settings
from ptp_mcp.server import build_server

pytestmark = pytest.mark.integration


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


@contextmanager
def serve(app: FastAPI) -> Iterator[str]:
    """Serves `app` with uvicorn in a thread on a free port; yields its base URL."""
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert time.monotonic() < deadline, "API did not start"
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=30)


@pytest.fixture(scope="session")
def api_url(api_settings: Settings) -> Iterator[str]:
    """The real API, as the MCP server would reach it."""
    with serve(create_app(api_settings)) as url:
        yield url


@pytest.fixture
def live_api(api_url: str, pause_policies: Callable[[], None]) -> str:
    pause_policies()  # this app's startup scheduled the policy jobs again
    return api_url


@pytest.fixture
async def mcp(live_api: str) -> AsyncIterator[Client]:
    async with Client(build_server(live_api)) as client:
        yield client


_names = count(1)


@dataclass
class SeededNode:
    node_id: UUID
    name: str
    token: str

    def ingest(
        self,
        api_url: str,
        samples: list[tuple[datetime, str, float]],
        processes: list[dict[str, Any]] | None = None,
    ) -> None:
        body = {
            "batch_id": str(uuid4()),
            "samples": [{"time": t.isoformat(), "metric": m, "value": v} for t, m, v in samples],
            "processes": processes or [],
        }
        response = httpx2.post(
            f"{api_url}/v1/ingest", json=body, headers={"Authorization": f"Bearer {self.token}"}
        )
        assert response.status_code == 200, response.text


METRICS = [
    {"name": "cpu.package.power_w", "unit": "W", "source": "powercap"},
    {"name": "cpu.util_pct", "unit": "%", "source": "psutil"},
    {"name": "cpu.temp_c", "unit": "°C", "source": "hwmon"},
]


@pytest.fixture
def register(live_api: str) -> Callable[..., SeededNode]:
    """Registers a Simulated node with a unique name through the API."""

    def _register(
        prefix: str = "mcp-node",
        metrics: list[dict[str, str]] = METRICS,
        unavailable: list[dict[str, str]] | None = None,
    ) -> SeededNode:
        name = f"{prefix}-{next(_names)}-{uuid4().hex[:6]}"
        capabilities: dict[str, Any] = {"metrics": metrics}
        if unavailable is not None:
            capabilities["unavailable_sources"] = unavailable
        response = httpx2.post(
            f"{live_api}/v1/nodes/register",
            json={"name": name, "kind": "simulated", "capabilities": capabilities},
        )
        assert response.status_code == 201, response.text
        creds = response.json()
        return SeededNode(UUID(creds["node_id"]), name, creds["token"])

    return _register


def _without_anomalies(app: FastAPI) -> FastAPI:
    """`app` without its `GET /v1/anomalies`, like an API older than the detector (09)."""
    app.router.routes[:] = [
        r for r in app.router.routes if getattr(r, "path", None) != "/v1/anomalies"
    ]
    return app


@pytest.fixture
def anomalies_api(
    api_settings: Settings, pause_policies: Callable[[], None]
) -> Iterator[tuple[str, list[dict[str, Any]], list[dict[str, str]]]]:
    """The real API with a stand-in `GET /v1/anomalies`, which serves the Anomalies a test
    puts in the returned list and records each query it gets (to check what the tools ask).
    Tests of what the real detector finds use `live_api` and run it instead."""
    served: list[dict[str, Any]] = []
    queries: list[dict[str, str]] = []
    app = _without_anomalies(create_app(api_settings))

    @app.get("/v1/anomalies")
    def anomalies(request: Request) -> list[dict[str, Any]]:
        queries.append(dict(request.query_params))
        node = request.query_params.get("node")
        return [a for a in served if node is None or a["node_id"] == node]

    with serve(app) as url:
        pause_policies()
        yield url, served, queries


@pytest.fixture
def api_without_anomalies(
    api_settings: Settings, pause_policies: Callable[[], None]
) -> Iterator[str]:
    """An API that does not serve `GET /v1/anomalies` (404), as before ticket 09."""
    with serve(_without_anomalies(create_app(api_settings))) as url:
        pause_policies()
        yield url
