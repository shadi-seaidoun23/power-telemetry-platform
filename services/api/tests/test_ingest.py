"""Seam 1: a Node sends Samples to `POST /v1/ingest` and reads them back through `/v1`."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from ptp_api.nodes import NodeCredentials

pytestmark = pytest.mark.integration

WINDOW = {"start": "2026-12-01T10:00:00Z", "end": "2026-12-01T11:00:00Z"}


def batch(*samples: tuple[str, str, float]) -> dict[str, Any]:
    return {
        "batch_id": str(uuid4()),
        "samples": [{"time": t, "metric": m, "value": v} for t, m, v in samples],
    }


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def read_series(api: TestClient, node: NodeCredentials, metric: str) -> list[dict[str, Any]]:
    response = api.get(f"/v1/nodes/{node.node_id}/metrics", params={"metric": metric, **WINDOW})
    assert response.status_code == 200, response.text
    points: list[dict[str, Any]] = response.json()["points"]
    return points


def test_ingested_samples_come_back_at_raw_resolution_with_collector_time(
    api: TestClient, node: NodeCredentials
) -> None:
    body = batch(
        ("2026-12-01T10:00:01.250000Z", "cpu.package.power_w", 7.5),
        ("2026-12-01T10:00:00+02:00", "cpu.package.power_w", 99.0),  # 08:00Z, outside window
        ("2026-12-01T10:00:00Z", "cpu.package.power_w", 8.25),
        ("2026-12-01T10:00:00Z", "cpu.util_pct", 3.0),
    )

    response = api.post("/v1/ingest", json=body, headers=bearer(node.token))

    assert response.status_code == 200, response.text
    assert response.json()["accepted"] == 4
    assert read_series(api, node, "cpu.package.power_w") == [
        {"time": "2026-12-01T10:00:00Z", "value": 8.25},
        {"time": "2026-12-01T10:00:01.250000Z", "value": 7.5},
    ]


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="missing"),
        pytest.param(bearer("not-a-real-token"), id="wrong"),
        pytest.param({"Authorization": "Basic dXNlcjpwYXNz"}, id="not-bearer"),
    ],
)
def test_ingest_without_a_valid_node_token_is_rejected_and_stores_nothing(
    api: TestClient, node: NodeCredentials, headers: dict[str, str]
) -> None:
    body = batch(("2026-12-01T10:00:00Z", "cpu.package.power_w", 8.0))

    response = api.post("/v1/ingest", json=body, headers=headers)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert "token" in response.json()["detail"]
    assert read_series(api, node, "cpu.package.power_w") == []


def test_sending_the_same_batch_twice_stores_it_once(
    api: TestClient, node: NodeCredentials
) -> None:
    body = batch(
        ("2026-12-01T10:00:00Z", "cpu.package.power_w", 8.0),
        ("2026-12-01T10:00:01Z", "cpu.package.power_w", 9.0),
    )

    first = api.post("/v1/ingest", json=body, headers=bearer(node.token))
    retry = api.post("/v1/ingest", json=body, headers=bearer(node.token))

    assert first.json()["duplicate"] is False
    assert retry.status_code == 200
    assert retry.json()["duplicate"] is True
    assert retry.json()["committed_at"] == first.json()["committed_at"]
    assert [p["value"] for p in read_series(api, node, "cpu.package.power_w")] == [8.0, 9.0]


def test_ingest_records_when_the_batch_committed(api: TestClient, node: NodeCredentials) -> None:
    before = datetime.now(UTC)
    body = batch(("2026-12-01T10:00:00Z", "cpu.package.power_w", 8.0))

    response = api.post("/v1/ingest", json=body, headers=bearer(node.token))

    committed_at = datetime.fromisoformat(response.json()["committed_at"])
    assert before - timedelta(seconds=5) <= committed_at <= datetime.now(UTC) + timedelta(seconds=5)


def many_samples(n: int) -> dict[str, Any]:
    start = datetime(2026, 12, 1, 10, tzinfo=UTC)
    return batch(
        *(((start + timedelta(seconds=i)).isoformat(), "cpu.util_pct", 1.0) for i in range(n))
    )


@pytest.mark.parametrize(
    ("body", "limit_in_detail"),
    [
        # The test API allows 100 Samples and 64,000 bytes per batch (see conftest).
        pytest.param(many_samples(101), "101 Samples; the limit is 100", id="too-many-samples"),
        pytest.param(many_samples(2000), "the limit is 64000", id="too-many-bytes"),
    ],
)
def test_oversized_batch_gets_413_and_stores_nothing(
    api: TestClient, node: NodeCredentials, body: dict[str, Any], limit_in_detail: str
) -> None:
    response = api.post("/v1/ingest", json=body, headers=bearer(node.token))

    assert response.status_code == 413
    assert limit_in_detail in response.json()["detail"]
    assert read_series(api, node, "cpu.util_pct") == []


@pytest.mark.parametrize(
    ("content", "bad_field"),
    [
        pytest.param(b'{"batch_id": "', None, id="not-json"),
        pytest.param(b'{"samples": []}', "batch_id", id="no-batch-id"),
        pytest.param(
            b'{"batch_id": "5b3c1f0e-3a52-4ac4-9e57-4c1a3f0f6a10", "samples": '
            b'[{"time": "2026-12-01T10:00:00", "metric": "cpu.util_pct", "value": 1}]}',
            "time",
            id="time-without-timezone",
        ),
        pytest.param(
            b'{"batch_id": "5b3c1f0e-3a52-4ac4-9e57-4c1a3f0f6a10", "samples": '
            b'[{"time": "2026-12-01T10:00:00Z", "metric": "CPU Power!", "value": 1}]}',
            "metric",
            id="bad-metric-name",
        ),
        pytest.param(
            b'{"batch_id": "5b3c1f0e-3a52-4ac4-9e57-4c1a3f0f6a10", "samples": '
            b'[{"time": "2026-12-01T10:00:00Z", "metric": "cpu.util_pct", "value": "high"}]}',
            "value",
            id="value-not-a-number",
        ),
    ],
)
def test_malformed_batch_gets_422_naming_the_problem(
    api: TestClient, node: NodeCredentials, content: bytes, bad_field: str | None
) -> None:
    response = api.post(
        "/v1/ingest",
        content=content,
        headers={**bearer(node.token), "Content-Type": "application/json"},
    )

    assert response.status_code == 422
    errors = response.json()["detail"]
    assert errors and all("msg" in e for e in errors)
    if bad_field is not None:
        assert any(e["loc"][-1] == bad_field for e in errors)
    assert read_series(api, node, "cpu.util_pct") == []


def test_reading_an_unknown_node_gets_404(api: TestClient) -> None:
    response = api.get(
        "/v1/nodes/00000000-0000-4000-8000-000000000000/metrics",
        params={"metric": "cpu.util_pct", **WINDOW},
    )

    assert response.status_code == 404


def test_reading_with_end_before_start_gets_422(api: TestClient, node: NodeCredentials) -> None:
    response = api.get(
        f"/v1/nodes/{node.node_id}/metrics",
        params={"metric": "cpu.util_pct", "start": WINDOW["end"], "end": WINDOW["start"]},
    )

    assert response.status_code == 422
