"""Seam 1 end to end: the API goes away mid-run and comes back; no Sample within the cap is lost.

The API runs for real (uvicorn on a free port, against Testcontainers TimescaleDB), is stopped
while a Simulated node keeps running, and is started again on the same port. The node's own
clock is faked so the run takes a moment, but every request crosses a real socket.
"""

import socket
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
import pytest
import uvicorn

from ptp_api.main import create_app
from ptp_api.nodes import NodeCredentials
from ptp_api.settings import Settings
from ptp_contracts import Sample
from ptp_sender import SenderConfig, build_sender
from ptp_simulator import IdleScenario, run

pytestmark = pytest.mark.integration

T0 = datetime(2026, 11, 29, 8, tzinfo=UTC)
METRICS = ("cpu.package.power_w", "cpu.util_pct", "cpu.temp_c", "mem.used_pct")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


class LiveApi:
    """The real API served by uvicorn in a thread; `stop` and `start` it like a deploy would."""

    def __init__(self, settings: Settings, port: int) -> None:
        self.settings = settings
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        config = uvicorn.Config(
            create_app(self.settings), host="127.0.0.1", port=self.port, log_level="warning"
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 30
        while not self._server.started:
            assert time.monotonic() < deadline, "API did not start"
            time.sleep(0.05)

    def stop(self) -> None:
        assert self._server is not None and self._thread is not None
        self._server.should_exit = True
        self._thread.join(timeout=30)
        assert not self._thread.is_alive(), "API did not stop"

    def is_up(self) -> bool:
        try:
            return httpx2.get(f"{self.url}/healthz", timeout=1).status_code == 200
        except httpx2.HTTPError:
            return False


@pytest.fixture
def live_api(api_settings: Settings) -> Iterator[LiveApi]:
    server = LiveApi(api_settings, free_port())
    server.start()
    yield server
    if server.is_up():
        server.stop()


class FakeTime:
    """The Node's clocks and sleep, advancing together without waiting."""

    def __init__(self) -> None:
        self.elapsed = 0.0

    def wall(self) -> datetime:
        return T0 + timedelta(seconds=self.elapsed)

    def monotonic(self) -> float:
        return self.elapsed

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds


class OutageAt:
    """The idle scenario, but the API is stopped at `down_at` s and started again at `up_at` s."""

    def __init__(self, api: LiveApi, time: FakeTime, down_at: float, up_at: float) -> None:
        self._idle = IdleScenario(seed=11)
        self._api, self._time = api, time
        self._down_at, self._up_at = down_at, up_at
        self.saw_outage = False

    def samples_at(self, t: datetime) -> list[Sample]:
        if self._time.elapsed == self._down_at:
            self._api.stop()
            assert not self._api.is_up()
            self.saw_outage = True
        if self._time.elapsed == self._up_at:
            self._api.start()
        return self._idle.samples_at(t)


def stored_times(http: httpx2.Client, node: NodeCredentials, metric: str) -> list[datetime]:
    response = http.get(
        f"/v1/nodes/{node.node_id}/metrics",
        params={
            "metric": metric,
            "start": T0.isoformat(),
            "end": (T0 + timedelta(hours=1)).isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    return [datetime.fromisoformat(p["time"]) for p in response.json()["points"]]


def test_the_api_stops_mid_run_and_restarts_and_no_sample_is_lost(
    live_api: LiveApi, node: NodeCredentials, tmp_path: Path
) -> None:
    time = FakeTime()
    scenario = OutageAt(live_api, time, down_at=12.0, up_at=47.0)
    config = SenderConfig(spool_dir=tmp_path, retry_base_delay_s=1.0, retry_max_delay_s=8.0)

    with httpx2.Client(base_url=live_api.url, timeout=5) as http:
        sender, delivery = build_sender(config, http, node.token, clock=time.monotonic)
        run(scenario, sender, duration_s=75, wall=time.wall, sleep=time.sleep)

        assert scenario.saw_outage
        assert delivery.send_failures > 0  # it really did hit the outage...
        assert delivery.spool_depth == 0  # ...and the spool drained once the API was back
        assert delivery.dropped_batches == 0
        assert delivery.rejected_batches == 0
        expected = [T0 + timedelta(seconds=i) for i in range(75)]
        for metric in METRICS:
            assert stored_times(http, node, metric) == expected, metric


class LosesResponses(httpx2.BaseTransport):
    """Delivers each of the first `n` requests to the API, then drops the connection before
    the response gets back, as a network cut at the wrong moment would."""

    def __init__(self, n: int) -> None:
        self._inner = httpx2.HTTPTransport()
        self._left = n

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        response = self._inner.handle_request(request)
        if self._left > 0:
            self._left -= 1
            response.read()
            response.close()
            raise httpx2.ReadError("connection reset", request=request)
        return response

    def close(self) -> None:
        self._inner.close()


def test_a_batch_resent_after_its_response_was_lost_is_stored_once(
    live_api: LiveApi, node: NodeCredentials, tmp_path: Path
) -> None:
    time = FakeTime()
    config = SenderConfig(spool_dir=tmp_path, retry_base_delay_s=1.0, retry_max_delay_s=2.0)

    with httpx2.Client(base_url=live_api.url, transport=LosesResponses(2), timeout=5) as http:
        sender, delivery = build_sender(config, http, node.token, clock=time.monotonic)
        run(IdleScenario(seed=4), sender, duration_s=20, wall=time.wall, sleep=time.sleep)

    assert delivery.send_failures == 2
    assert delivery.spool_depth == 0
    with httpx2.Client(base_url=live_api.url) as http:
        for metric in METRICS:
            assert stored_times(http, node, metric) == [
                T0 + timedelta(seconds=i) for i in range(20)
            ], metric
