"""Seam 1: one metric compared across Nodes over a window (`GET /v1/compare`)."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient

from ptp_contracts import NodeCredentials

pytestmark = pytest.mark.integration

T0 = datetime(2026, 10, 3, 3, tzinfo=UTC)


def send(api: TestClient, node: NodeCredentials, metric: str, values: list[float]) -> None:
    """One Sample per second from T0."""
    body = {
        "batch_id": str(uuid4()),
        "samples": [
            {"time": (T0 + timedelta(seconds=i)).isoformat(), "metric": metric, "value": v}
            for i, v in enumerate(values)
        ],
    }
    response = api.post("/v1/ingest", json=body, headers={"Authorization": f"Bearer {node.token}"})
    assert response.status_code == 200, response.text


def compare(api: TestClient, metric: str, seconds: int) -> httpx2.Response:
    return api.get(
        "/v1/compare",
        params={
            "metric": metric,
            "start": T0.isoformat(),
            "end": (T0 + timedelta(seconds=seconds)).isoformat(),
        },
    )


def register(api: TestClient) -> NodeCredentials:
    response = api.post(
        "/v1/nodes/register",
        json={
            "name": f"compare-{uuid4().hex[:8]}",
            "kind": "simulated",
            "capabilities": {
                "metrics": [{"name": "cpu.package.power_w", "unit": "W", "source": "powercap"}]
            },
        },
    )
    assert response.status_code == 201, response.text
    return NodeCredentials.model_validate(response.json())


def test_compare_ranks_nodes_by_average_with_p95_and_extremes(api: TestClient) -> None:
    quiet, busy, silent = register(api), register(api), register(api)
    send(api, busy, "cpu.package.power_w", [float(v) for v in range(1, 21)])  # 1..20 W
    send(api, quiet, "cpu.package.power_w", [5.0] * 10)
    send(api, silent, "cpu.util_pct", [50.0])  # no power Samples: left out

    response = compare(api, "cpu.package.power_w", 20)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["metric"] == "cpu.package.power_w"
    assert body["unit"] == "W"
    mine = [n for n in body["nodes"] if n["node_id"] in {str(busy.node_id), str(quiet.node_id)}]
    assert [n["node_id"] for n in body["nodes"]] == [n["node_id"] for n in mine]
    # busy: avg (1+20)/2 = 10.5; p95 (continuous) = 1 + 0.95 * 19 = 19.05.
    assert mine == [
        {
            "node_id": str(busy.node_id),
            "name": mine[0]["name"],
            "avg": 10.5,
            "p95": pytest.approx(19.05),
            "min": 1.0,
            "max": 20.0,
            "sample_count": 20,
        },
        {
            "node_id": str(quiet.node_id),
            "name": mine[1]["name"],
            "avg": 5.0,
            "p95": 5.0,
            "min": 5.0,
            "max": 5.0,
            "sample_count": 10,
        },
    ]


def test_compare_counts_only_samples_in_the_window(api: TestClient, node: NodeCredentials) -> None:
    send(api, node, "cpu.temp_c", [40.0, 41.0, 90.0])  # the 90 is at T0 + 2 s, outside [T0, T0+2s)

    response = compare(api, "cpu.temp_c", 2)

    assert response.status_code == 200, response.text
    (mine,) = [n for n in response.json()["nodes"] if n["node_id"] == str(node.node_id)]
    assert (mine["max"], mine["sample_count"]) == (41.0, 2)


def test_compare_refuses_an_empty_window(api: TestClient) -> None:
    response = compare(api, "cpu.package.power_w", 0)

    assert response.status_code == 422


@pytest.mark.parametrize("metric", ["cpu\x00power", "Not A Metric", ""])
def test_compare_refuses_a_malformed_metric_name(api: TestClient, metric: str) -> None:
    # Regression: a NUL byte got past validation to PostgreSQL and gave a 500.
    response = compare(api, metric, 20)

    assert response.status_code == 422, response.text
