"""Seam 1 end to end: a Simulated node registers, sends Samples through the edge sender, and
both show up through `/v1`."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ptp_sender import SenderConfig
from ptp_simulator import IdleScenario, start

pytestmark = pytest.mark.integration

T0 = datetime(2026, 11, 30, 9, tzinfo=UTC)
IDLE_METRICS = [
    "cpu.freq_mhz",
    "cpu.package.power_w",
    "cpu.temp_c",
    "cpu.util_pct",
    "mem.used_pct",
]


class FakeTime:
    def __init__(self) -> None:
        self.elapsed = 0.0

    def wall(self) -> datetime:
        return T0 + timedelta(seconds=self.elapsed)

    def monotonic(self) -> float:
        return self.elapsed

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds


def start_idle(api: TestClient, name: str, credentials: Path, duration_s: float = 15) -> str:
    time = FakeTime()
    creds, delivery = start(
        api,
        IdleScenario(seed=3),
        name=name,
        credentials_file=credentials,
        config=SenderConfig(spool_dir=credentials.with_suffix(".spool")),
        duration_s=duration_s,
        wall=time.wall,
        sleep=time.sleep,
        clock=time.monotonic,
    )
    assert delivery.spool_depth == 0
    return str(creds.node_id)


def nodes_named(api: TestClient, name: str) -> list[dict[str, Any]]:
    return [n for n in api.get("/v1/nodes").json() if n["name"] == name]


def test_a_simulated_node_registers_on_startup_and_its_run_is_readable(
    api: TestClient, tmp_path: Path
) -> None:
    node_id = start_idle(api, "sim-e2e", tmp_path / "sim-e2e.json")

    node = api.get(f"/v1/nodes/{node_id}").json()
    assert node["kind"] == "simulated"
    assert sorted(m["name"] for m in node["capabilities"]["metrics"]) == IDLE_METRICS
    assert node["last_seen_at"] is not None
    response = api.get(
        f"/v1/nodes/{node_id}/metrics",
        params={
            "metric": "cpu.package.power_w",
            "start": T0.isoformat(),
            "end": (T0 + timedelta(minutes=1)).isoformat(),
        },
    )
    assert response.status_code == 200
    series = response.json()
    assert series["unit"] == "W"
    assert [datetime.fromisoformat(p["time"]) for p in series["points"]] == [
        T0 + timedelta(seconds=i) for i in range(15)
    ]
    assert all(3.0 <= p["value"] <= 20.0 for p in series["points"])


def test_a_restarted_simulated_node_re_registers_as_the_same_node(
    api: TestClient, tmp_path: Path
) -> None:
    credentials = tmp_path / "sim-restart.json"

    first = start_idle(api, "sim-restart", credentials, duration_s=1)
    second = start_idle(api, "sim-restart", credentials, duration_s=1)

    assert second == first
    assert [n["node_id"] for n in nodes_named(api, "sim-restart")] == [first]


def test_a_simulated_node_whose_saved_token_is_unknown_registers_anew(
    api: TestClient, tmp_path: Path
) -> None:
    # As after `make down V=1`: the platform forgot the Node, the edge still has its file.
    credentials = tmp_path / "sim-forgotten.json"
    credentials.write_text(
        json.dumps({"node_id": "00000000-0000-4000-8000-000000000000", "token": "forgotten"})
    )

    node_id = start_idle(api, "sim-forgotten", credentials, duration_s=1)

    assert [n["node_id"] for n in nodes_named(api, "sim-forgotten")] == [node_id]
    assert json.loads(credentials.read_text())["node_id"] == node_id


def test_a_simulated_nodes_top_processes_and_attribution_are_readable(
    api: TestClient, tmp_path: Path
) -> None:
    node_id = start_idle(api, "sim-processes", tmp_path / "sim-processes.json")

    around = api.get(
        f"/v1/nodes/{node_id}/processes",
        params={"at": (T0 + timedelta(seconds=7)).isoformat(), "window": "PT2S"},
    ).json()
    window = {"start": T0.isoformat(), "end": (T0 + timedelta(seconds=15)).isoformat()}
    attribution = api.get(f"/v1/nodes/{node_id}/attribution", params=window).json()

    assert around["snapshot_count"] == 5
    assert around["nearest"]["time"] == "2026-11-30T09:00:07Z"
    assert [p["rank"] for p in around["nearest"]["processes"]] == [1, 2, 3, 4, 5]
    assert attribution["estimate"] is True
    assert attribution["unattributed_power_w"] == 0.0
    assert sum(p["power_w"] for p in attribution["processes"]) == pytest.approx(
        attribution["power_w"], abs=0.01
    )
