"""Seam 1: process snapshots arrive in ingest batches and come back through
`GET /v1/nodes/{id}/processes`."""

from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from ptp_contracts import NodeCredentials

pytestmark = pytest.mark.integration


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def proc(
    time: str, rank: int, pid: int, name: str, cpu: float, gpu: float | None = None
) -> dict[str, Any]:
    return {"time": time, "rank": rank, "pid": pid, "name": name, "cpu_pct": cpu, "gpu_pct": gpu}


def send(api: TestClient, node: NodeCredentials, processes: list[dict[str, Any]]) -> Any:
    body = {
        "batch_id": str(uuid4()),
        "samples": [{"time": "2026-12-02T10:00:00Z", "metric": "cpu.util_pct", "value": 5.0}],
        "processes": processes,
    }
    return api.post("/v1/ingest", json=body, headers=bearer(node.token))


def around(api: TestClient, node: NodeCredentials, at: str, window: str) -> Any:
    return api.get(f"/v1/nodes/{node.node_id}/processes", params={"at": at, "window": window})


def test_processes_sent_with_samples_come_back_around_a_moment(
    api: TestClient, node: NodeCredentials
) -> None:
    response = send(
        api,
        node,
        [
            proc("2026-12-02T10:00:00Z", 1, 400, "stress-ng", 390.0),
            proc("2026-12-02T10:00:00Z", 2, 12, "Xorg", 4.0),
            proc("2026-12-02T10:00:01Z", 1, 400, "stress-ng", 410.0),
            proc("2026-12-02T10:00:01Z", 2, 33, "firefox", 6.0),
            proc("2026-12-02T10:00:30Z", 1, 33, "firefox", 50.0),  # outside the window
        ],
    )
    assert response.status_code == 200, response.text
    assert response.json()["processes_accepted"] == 5

    response = around(api, node, "2026-12-02T10:00:01Z", "PT5S")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["start"] == "2026-12-02T09:59:56Z"
    assert body["end"] == "2026-12-02T10:00:06Z"
    assert body["snapshot_count"] == 2
    assert body["nearest"] == {
        "time": "2026-12-02T10:00:01Z",
        "processes": [
            {"rank": 1, "pid": 400, "name": "stress-ng", "cpu_pct": 410.0, "gpu_pct": None},
            {"rank": 2, "pid": 33, "name": "firefox", "cpu_pct": 6.0, "gpu_pct": None},
        ],
    }
    # Averages over the window's 2 snapshots; a process missing from one counts as 0 there.
    assert body["top"] == [
        {
            "pid": 400,
            "name": "stress-ng",
            "cpu_pct_avg": 400.0,
            "cpu_pct_max": 410.0,
            "gpu_pct_avg": None,
            "seen": 2,
        },
        {
            "pid": 33,
            "name": "firefox",
            "cpu_pct_avg": 3.0,
            "cpu_pct_max": 6.0,
            "gpu_pct_avg": None,
            "seen": 1,
        },
        {
            "pid": 12,
            "name": "Xorg",
            "cpu_pct_avg": 2.0,
            "cpu_pct_max": 4.0,
            "gpu_pct_avg": None,
            "seen": 1,
        },
    ]


def test_gpu_share_is_kept_where_the_node_has_one(api: TestClient, node: NodeCredentials) -> None:
    send(api, node, [proc("2026-12-02T11:00:00Z", 1, 7, "trainer", 100.0, gpu=80.0)])

    body = around(api, node, "2026-12-02T11:00:00Z", "60").json()

    assert body["nearest"]["processes"][0]["gpu_pct"] == 80.0
    assert body["top"][0]["gpu_pct_avg"] == 80.0


def test_no_snapshots_in_the_window_gives_an_empty_answer(
    api: TestClient, node: NodeCredentials
) -> None:
    body = around(api, node, "2026-12-02T12:00:00Z", "PT1M").json()

    assert body["snapshot_count"] == 0
    assert body["nearest"] is None
    assert body["top"] == []


def test_a_resent_batch_stores_its_processes_once(api: TestClient, node: NodeCredentials) -> None:
    body = {
        "batch_id": str(uuid4()),
        "samples": [{"time": "2026-12-02T13:00:00Z", "metric": "cpu.util_pct", "value": 5.0}],
        "processes": [proc("2026-12-02T13:00:00Z", 1, 5, "make", 90.0)],
    }
    api.post("/v1/ingest", json=body, headers=bearer(node.token))
    retry = api.post("/v1/ingest", json=body, headers=bearer(node.token))

    assert retry.json()["duplicate"] is True
    assert retry.json()["processes_accepted"] == 1
    top = around(api, node, "2026-12-02T13:00:00Z", "PT1M").json()["top"]
    assert [(p["name"], p["seen"]) for p in top] == [("make", 1)]


@pytest.mark.parametrize(
    ("bad", "field"),
    [
        pytest.param({"rank": 0}, "rank", id="rank-below-1"),
        pytest.param({"cpu_pct": -1.0}, "cpu_pct", id="negative-cpu"),
        pytest.param({"name": ""}, "name", id="empty-name"),
        pytest.param({"time": "2026-12-02T10:00:00"}, "time", id="time-without-timezone"),
    ],
)
def test_a_malformed_process_snapshot_gets_422_and_stores_nothing(
    api: TestClient, node: NodeCredentials, bad: dict[str, Any], field: str
) -> None:
    response = send(api, node, [{**proc("2026-12-02T14:00:00Z", 1, 5, "make", 90.0), **bad}])

    assert response.status_code == 422
    assert any(e["loc"][-1] == field for e in response.json()["detail"])
    assert around(api, node, "2026-12-02T14:00:00Z", "PT1M").json()["snapshot_count"] == 0


def test_too_many_process_snapshots_get_413_under_their_own_limit(
    api: TestClient, node: NodeCredentials
) -> None:
    # The test API allows 150 process snapshots and 100 Samples per batch (see conftest).
    many = [
        proc(f"2026-12-02T15:{i // 60:02d}:{i % 60:02d}Z", 1, 5, "make", 1.0) for i in range(151)
    ]

    response = send(api, node, many)

    assert response.status_code == 413
    assert "151 process snapshots; the limit is 150" in response.json()["detail"]
    assert around(api, node, "2026-12-02T15:00:00Z", "PT1M").json()["snapshot_count"] == 0


def test_process_snapshots_up_to_their_limit_are_stored(
    api: TestClient, node: NodeCredentials
) -> None:
    # More than the Sample limit (100): snapshots are not counted against it.
    allowed = [
        proc(f"2026-12-02T16:{i // 60:02d}:{i % 60:02d}Z", 1, 5, "make", 1.0) for i in range(150)
    ]

    response = send(api, node, allowed)

    assert response.status_code == 200, response.text
    assert response.json()["processes_accepted"] == 150


@pytest.mark.parametrize("window", ["INF", "-inf", "NaN"])
def test_a_window_that_is_not_a_finite_number_gets_422(
    api: TestClient, node: NodeCredentials, window: str
) -> None:
    response = around(api, node, "2026-12-02T10:00:00Z", window)

    assert response.status_code == 422


def test_processes_of_an_unknown_node_get_404(api: TestClient) -> None:
    response = api.get(
        "/v1/nodes/00000000-0000-4000-8000-000000000000/processes",
        params={"at": "2026-12-02T10:00:00Z", "window": "PT1M"},
    )

    assert response.status_code == 404
