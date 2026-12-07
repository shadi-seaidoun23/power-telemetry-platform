"""Seam 1: Attribution and efficiency, estimated from power Samples and process snapshots
through `/v1`. Expected numbers are worked by hand in the comments."""

import random
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from ptp_contracts import NodeCredentials

pytestmark = pytest.mark.integration

T0 = datetime(2026, 12, 3, 10, tzinfo=UTC)


def at(seconds: float) -> str:
    return (T0 + timedelta(seconds=seconds)).isoformat()


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def send(
    api: TestClient,
    node: NodeCredentials,
    samples: list[tuple[float, str, float]],
    processes: list[tuple[float, int, str, float, float | None]],
) -> None:
    """samples: (second, metric, value); processes: (second, pid, name, cpu %, gpu %)."""
    ranks: dict[float, int] = {}
    procs = []
    for second, pid, name, cpu, gpu in processes:
        ranks[second] = ranks.get(second, 0) + 1
        procs.append(
            {
                "time": at(second),
                "rank": ranks[second],
                "pid": pid,
                "name": name,
                "cpu_pct": cpu,
                "gpu_pct": gpu,
            }
        )
    body = {
        "batch_id": str(uuid4()),
        "samples": [{"time": at(s), "metric": m, "value": v} for s, m, v in samples],
        "processes": procs,
    }
    response = api.post("/v1/ingest", json=body, headers=bearer(node.token))
    assert response.status_code == 200, response.text


def attribution(api: TestClient, node: NodeCredentials, start: float, end: float) -> Any:
    response = api.get(
        f"/v1/nodes/{node.node_id}/attribution", params={"start": at(start), "end": at(end)}
    )
    assert response.status_code == 200, response.text
    return response.json()


def by_name(body: Any) -> dict[str, dict[str, Any]]:
    return {p["name"]: p for p in body["processes"]}


CPU = "cpu.package.power_w"


def test_power_is_split_by_cpu_share_at_each_moment(api: TestClient, node: NodeCredentials) -> None:
    # 20 W while Xorg (10 %) and firefox (30 %) run; 60 W while stress-ng (300 %) and firefox
    # (100 %) run. Per Sample: 5/15, 5/15, then 45/15, 45/15 W. Over the 4 Samples:
    # Xorg 2.5 W, firefox 15 W, stress-ng 22.5 W; total 40 W; 4 s gives 160 J.
    send(
        api,
        node,
        [(0, CPU, 20.0), (1, CPU, 20.0), (2, CPU, 60.0), (3, CPU, 60.0)],
        [
            (0, 33, "firefox", 30.0, None),
            (0, 12, "Xorg", 10.0, None),
            (1, 33, "firefox", 30.0, None),
            (1, 12, "Xorg", 10.0, None),
            (2, 400, "stress-ng", 300.0, None),
            (2, 33, "firefox", 100.0, None),
            (3, 400, "stress-ng", 300.0, None),
            (3, 33, "firefox", 100.0, None),
        ],
    )

    body = attribution(api, node, 0, 4)

    assert body["estimate"] is True
    assert body["method"] == "cpu-gpu-time-share"
    assert "estimate" in body["method_description"]
    assert body["power_metrics"] == [CPU]
    assert body["power_w"] == 40.0
    assert body["energy_j"] == 160.0
    assert body["unattributed_power_w"] == 0.0
    assert [p["name"] for p in body["processes"]] == ["stress-ng", "firefox", "Xorg"]
    assert by_name(body)["stress-ng"] == {
        "pid": 400,
        "name": "stress-ng",
        "share": 0.5625,
        "power_w": 22.5,
        "energy_j": 90.0,
        "cpu_seconds": 6.0,  # 3 cores for 2 of the 4 seconds
    }
    assert by_name(body)["firefox"]["power_w"] == 15.0
    assert by_name(body)["firefox"]["cpu_seconds"] == 2.6  # 0.3 + 0.3 + 1 + 1
    assert by_name(body)["Xorg"]["power_w"] == 2.5


def test_gpu_power_is_split_by_gpu_share_where_available(
    api: TestClient, node: NodeCredentials
) -> None:
    # CPU 10 W split 50/50 by CPU use; GPU 100 W split 90/10 by GPU use.
    send(
        api,
        node,
        [(0, CPU, 10.0), (0, "gpu.0.power_w", 100.0), (1, CPU, 10.0), (1, "gpu.0.power_w", 100.0)],
        [
            (0, 7, "trainer", 100.0, 90.0),
            (0, 8, "python3", 100.0, 10.0),
            (1, 7, "trainer", 100.0, 90.0),
            (1, 8, "python3", 100.0, 10.0),
        ],
    )

    body = attribution(api, node, 0, 2)

    assert body["power_metrics"] == [CPU, "gpu.0.power_w"]
    assert body["power_w"] == 110.0
    assert by_name(body)["trainer"]["power_w"] == 95.0
    assert by_name(body)["python3"]["power_w"] == 15.0


def test_gpu_power_falls_back_to_cpu_share_without_gpu_data(
    api: TestClient, node: NodeCredentials
) -> None:
    send(
        api,
        node,
        [(0, "gpu.0.power_w", 40.0)],
        [(0, 7, "game", 75.0, None), (0, 8, "discord", 25.0, None)],
    )

    body = attribution(api, node, 0, 1)

    assert by_name(body)["game"]["power_w"] == 30.0
    assert by_name(body)["discord"]["power_w"] == 10.0


def test_power_with_no_snapshot_nearby_stays_unattributed(
    api: TestClient, node: NodeCredentials
) -> None:
    # The 20 W Sample is 30 s from the only snapshot, beyond the 10 s matching limit.
    send(api, node, [(0, CPU, 10.0), (30, CPU, 20.0)], [(0, 5, "make", 50.0, None)])

    body = attribution(api, node, 0, 60)

    assert body["power_w"] == 15.0
    assert by_name(body)["make"]["power_w"] == 5.0
    assert body["unattributed_power_w"] == 10.0


def test_attribution_sums_to_the_windows_total_power_within_rounding(
    api: TestClient, node: NodeCredentials
) -> None:
    rng = random.Random(7)
    names = ["stress-ng", "firefox", "Xorg", "code", "python3", "systemd", "pipewire"]
    samples: list[tuple[float, str, float]] = []
    processes: list[tuple[float, int, str, float, float | None]] = []
    for second in range(300):
        samples.append((second, CPU, round(rng.uniform(5, 120), 3)))
        if second % 7 != 0:  # some seconds have no snapshot at all
            for name in rng.sample(names, 5):
                processes.append((second, names.index(name) + 100, name, rng.uniform(0, 400), None))
    for first in range(0, 300, 20):  # within the test API's 100 items per batch
        send(
            api,
            node,
            [x for x in samples if first <= x[0] < first + 20],
            [x for x in processes if first <= x[0] < first + 20],
        )

    body = attribution(api, node, 0, 300)

    attributed = sum(p["power_w"] for p in body["processes"])
    assert attributed + body["unattributed_power_w"] == pytest.approx(body["power_w"], abs=0.01)
    assert sum(p["share"] for p in body["processes"]) == pytest.approx(1.0, abs=0.01)
    assert sum(p["energy_j"] for p in body["processes"]) == pytest.approx(body["energy_j"], abs=1.0)
    assert body["power_w"] == pytest.approx(sum(v for _, _, v in samples) / 300, abs=0.001)


def test_a_node_without_power_metrics_has_nothing_to_split(
    api: TestClient, node: NodeCredentials
) -> None:
    send(api, node, [(0, "cpu.util_pct", 50.0)], [(0, 5, "make", 50.0, None)])

    body = attribution(api, node, 0, 10)

    assert body["estimate"] is True
    assert body["power_metrics"] == []
    assert body["power_w"] == 0.0
    assert body["processes"] == []


def test_attribution_of_an_unknown_node_gets_404(api: TestClient) -> None:
    response = api.get(
        "/v1/nodes/00000000-0000-4000-8000-000000000000/attribution",
        params={"start": at(0), "end": at(60)},
    )

    assert response.status_code == 404


def test_attribution_with_end_before_start_gets_422(api: TestClient, node: NodeCredentials) -> None:
    response = api.get(
        f"/v1/nodes/{node.node_id}/attribution", params={"start": at(60), "end": at(0)}
    )

    assert response.status_code == 422


def register(api: TestClient, name: str) -> NodeCredentials:
    response = api.post(
        "/v1/nodes/register",
        json={"name": name, "kind": "simulated", "capabilities": {"metrics": []}},
    )
    assert response.status_code == 201, response.text
    return NodeCredentials.model_validate(response.json())


def test_efficiency_ranks_workloads_across_nodes_by_energy_per_cpu_second(
    api: TestClient,
) -> None:
    # A day no other test writes to, since efficiency spans every Node.
    day = 86400 * 5
    hot, cool = register(api, "eff-hot"), register(api, "eff-cool")
    # hot: 100 W, render alone at 1 core -> render 200 J and 2 CPU-s over 2 s.
    send(
        api,
        hot,
        [(day, CPU, 100.0), (day + 1, CPU, 100.0)],
        [(day, 1, "render", 100.0, None), (day + 1, 1, "render", 100.0, None)],
    )
    # cool: 20 W, render and build at 1 core each -> 20 J and 2 CPU-s each.
    # idle-thing has no CPU time, so it can't be ranked.
    send(
        api,
        cool,
        [(day, CPU, 20.0), (day + 1, CPU, 20.0)],
        [
            (day, 2, "render", 100.0, None),
            (day, 3, "build", 100.0, None),
            (day, 4, "idle-thing", 0.0, None),
            (day + 1, 2, "render", 100.0, None),
            (day + 1, 3, "build", 100.0, None),
        ],
    )

    response = api.get("/v1/efficiency", params={"start": at(day), "end": at(day + 2)})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["estimate"] is True
    assert body["method"] == "cpu-gpu-time-share"
    # render: (200 + 20) J / (2 + 2) CPU-s = 55; build: 20 / 2 = 10.
    assert [
        (w["name"], w["energy_j"], w["cpu_seconds"], w["joules_per_cpu_second"])
        for w in body["workloads"]
    ] == [("render", 220.0, 4.0, 55.0), ("build", 20.0, 2.0, 10.0)]
    assert sorted(body["workloads"][0]["node_ids"]) == sorted([str(hot.node_id), str(cool.node_id)])
    assert body["workloads"][1]["node_ids"] == [str(cool.node_id)]


def test_efficiency_with_end_before_start_gets_422(api: TestClient) -> None:
    response = api.get("/v1/efficiency", params={"start": at(60), "end": at(0)})

    assert response.status_code == 422
