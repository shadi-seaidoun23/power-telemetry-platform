"""Seam 1 end to end: a Simulated node's Samples, sent by the edge sender, read back via `/v1`."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from ptp_api.nodes import NodeCredentials
from ptp_sender import BatchingSender, IngestClient
from ptp_simulator import IdleScenario, run

pytestmark = pytest.mark.integration

T0 = datetime(2026, 11, 30, 9, tzinfo=UTC)


class FakeTime:
    def __init__(self) -> None:
        self.elapsed = 0.0

    def wall(self) -> datetime:
        return T0 + timedelta(seconds=self.elapsed)

    def monotonic(self) -> float:
        return self.elapsed

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds


def test_an_idle_simulated_node_run_is_readable_through_the_api(
    api: TestClient, node: NodeCredentials
) -> None:
    time = FakeTime()
    sender = BatchingSender(IngestClient(api, node.token).send, clock=time.monotonic)

    run(IdleScenario(seed=3), sender, duration_s=15, wall=time.wall, sleep=time.sleep)

    response = api.get(
        f"/v1/nodes/{node.node_id}/metrics",
        params={
            "metric": "cpu.package.power_w",
            "start": T0.isoformat(),
            "end": (T0 + timedelta(minutes=1)).isoformat(),
        },
    )
    assert response.status_code == 200
    points = response.json()["points"]
    assert [datetime.fromisoformat(p["time"]) for p in points] == [
        T0 + timedelta(seconds=i) for i in range(15)
    ]
    assert all(3.0 <= p["value"] <= 20.0 for p in points)
