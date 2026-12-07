"""Seam 1 + Seam 4: a fleet of Simulated nodes against the real API. The ground-truth file
names Nodes the API knows, and the Injected faults show up in what `/v1` serves back."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ptp_sender import SenderConfig
from ptp_simulator import FaultSchedule, GroundTruth, plan_fleet, start_fleet

pytestmark = pytest.mark.integration

T0 = datetime(2026, 11, 29, 8, tzinfo=UTC)
RUN_S = 480


class FakeTime:
    def __init__(self) -> None:
        self.elapsed = 0.0

    def wall(self) -> datetime:
        return T0 + timedelta(seconds=self.elapsed)

    def monotonic(self) -> float:
        return self.elapsed

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds


def stored(api: TestClient, node_id: str, metric: str) -> list[tuple[datetime, float]]:
    """Raw Samples over the run, read 100 s at a time (raw reads are capped per request)."""
    points: list[tuple[datetime, float]] = []
    for offset in range(0, RUN_S, 100):
        response = api.get(
            f"/v1/nodes/{node_id}/metrics",
            params={
                "metric": metric,
                "start": (T0 + timedelta(seconds=offset)).isoformat(),
                "end": (T0 + timedelta(seconds=min(RUN_S, offset + 100))).isoformat(),
            },
        )
        assert response.status_code == 200, response.text
        points += [
            (datetime.fromisoformat(p["time"]), p["value"]) for p in response.json()["points"]
        ]
    return points


def test_a_fleets_ground_truth_matches_what_the_api_stored(api: TestClient, tmp_path: Path) -> None:
    time = FakeTime()
    truth_file = tmp_path / "ground-truth.json"
    schedule = FaultSchedule(first_at_s=180, duration_s=120, every_s=400, jitter_s=20)
    start_fleet(
        api,
        plan_fleet(
            nodes=5,
            scenarios=["idle", "steady-load", "power-spike", "thermal-throttle", "goes-offline"],
            name="fleet",
            seed=21,
            schedule=schedule,
        ),
        credentials_dir=tmp_path / "creds",
        config=SenderConfig(spool_dir=tmp_path / "spool", retry_max_delay_s=10),
        ground_truth_file=truth_file,
        duration_s=RUN_S,
        wall=time.wall,
        sleep=time.sleep,
        clock=time.monotonic,
    )
    truth = GroundTruth.model_validate_json(truth_file.read_bytes())

    known = {n["node_id"]: n for n in api.get("/v1/nodes").json()}
    for node in truth.nodes:
        assert known[str(node.node_id)]["name"] == node.name
        assert known[str(node.node_id)]["kind"] == "simulated"
    assert sorted(f.kind for f in truth.faults) == ["offline", "power-spike", "thermal-throttle"]

    for fault in truth.faults:
        node_id = str(fault.node_id)
        # Every second was stored once, the offline Node's too (drained from its spool).
        power = stored(api, node_id, "cpu.package.power_w")
        assert [t for t, _ in power] == [T0 + timedelta(seconds=i) for i in range(RUN_S)]
        during = [v for t, v in power if fault.start <= t < fault.end]
        before = [v for t, v in power if t < fault.start - timedelta(seconds=30)]
        if fault.kind == "power-spike":
            assert min(during) > 60 > 25 > max(before)
            # Ticket 07's Attribution over the spike points at the fault's workload.
            attribution = api.get(
                f"/v1/nodes/{node_id}/attribution",
                params={"start": fault.start.isoformat(), "end": fault.end.isoformat()},
            ).json()
            top = max(attribution["processes"], key=lambda p: p["share"])
            assert top["name"] == fault.workload == "blender"
            assert top["share"] > 0.8
        if fault.kind == "thermal-throttle":
            temp = stored(api, node_id, "cpu.temp_c")
            settled = [v for t, v in temp if fault.start + timedelta(minutes=1) <= t < fault.end]
            assert min(settled) > 84
            assert max(v for t, v in temp if t < fault.start) < 80
