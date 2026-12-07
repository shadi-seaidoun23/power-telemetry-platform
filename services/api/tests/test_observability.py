"""Seam 1: the platform reports on itself through `/metrics`, `/readyz` and its JSON logs."""

import io
import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from ptp_api.latency_report import summarize
from ptp_api.logs import configure_logging
from ptp_api.main import create_app
from ptp_api.settings import Settings
from ptp_contracts import NodeCredentials

pytestmark = pytest.mark.integration


@pytest.fixture
def own_api(api: TestClient, api_settings: Settings) -> Iterator[TestClient]:
    """An API of its own, so its counters start at zero (same database as `api`)."""
    with TestClient(create_app(api_settings)) as client:
        yield client


def batch_at(*times: datetime, metric: str = "cpu.util_pct") -> dict[str, Any]:
    return {
        "batch_id": str(uuid4()),
        "samples": [{"time": t.isoformat(), "metric": metric, "value": 1.0} for t in times],
    }


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def scrape(api: TestClient) -> dict[str, float]:
    """Every sample on `/metrics` keyed by `name{label="value",...}` (labels sorted)."""
    response = api.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    values: dict[str, float] = {}
    for family in text_string_to_metric_families(response.text):
        for s in family.samples:
            labels = ",".join(f'{k}="{v}"' for k, v in sorted(s.labels.items()))
            values[f"{s.name}{{{labels}}}"] = s.value
    return values


E2E = "ptp_ingest_end_to_end_latency_seconds"


def test_end_to_end_latency_from_sample_time_to_commit_is_a_histogram(
    own_api: TestClient, node: NodeCredentials
) -> None:
    now = datetime.now(UTC)
    # Taken about 3 s and about 40 s before they are committed.
    body = batch_at(now - timedelta(seconds=3), now - timedelta(seconds=40))

    assert own_api.post("/v1/ingest", json=body, headers=bearer(node.token)).status_code == 200

    m = scrape(own_api)
    assert m[f"{E2E}_count{{}}"] == 2
    assert m[f'{E2E}_bucket{{le="2.5"}}'] == 0
    assert m[f'{E2E}_bucket{{le="5.0"}}'] == 1
    assert m[f'{E2E}_bucket{{le="30.0"}}'] == 1
    assert m[f'{E2E}_bucket{{le="60.0"}}'] == 2
    assert 43 <= m[f"{E2E}_sum{{}}"] < 50


def test_latency_quantiles_in_the_usual_range_are_reported_to_within_a_quarter_second(
    own_api: TestClient, node: NodeCredentials
) -> None:
    # Batches leave the edge every 5 s, so Samples usually land 0.5-10 s after being taken.
    now = datetime.now(UTC)
    body = batch_at(*[now - timedelta(seconds=3.1)] * 10)

    assert own_api.post("/v1/ingest", json=body, headers=bearer(node.token)).status_code == 200

    p50 = summarize(own_api.get("/metrics").text).p50_s
    assert p50 is not None
    assert abs(p50 - 3.1) <= 0.25


def test_ingest_counts_and_samples_per_minute_leave_out_duplicates(
    own_api: TestClient, node: NodeCredentials
) -> None:
    now = datetime.now(UTC)
    first = batch_at(now, now, now)
    second = batch_at(now, now)

    for body in (first, first, second):
        assert own_api.post("/v1/ingest", json=body, headers=bearer(node.token)).status_code == 200

    m = scrape(own_api)
    assert m["ptp_ingest_samples_total{}"] == 5
    assert m['ptp_ingest_batches_total{outcome="stored"}'] == 2
    assert m['ptp_ingest_batches_total{outcome="duplicate"}'] == 1
    assert m["ptp_ingest_samples_per_minute{}"] == 5


def test_rejected_batches_are_counted(own_api: TestClient, node: NodeCredentials) -> None:
    body = batch_at(datetime.now(UTC))

    assert own_api.post("/v1/ingest", json=body).status_code == 401
    assert (
        own_api.post("/v1/ingest", json={"samples": []}, headers=bearer(node.token)).status_code
        == 422
    )

    m = scrape(own_api)
    assert m['ptp_ingest_batches_total{outcome="rejected"}'] == 2
    assert m["ptp_ingest_samples_total{}"] == 0


def test_request_latency_is_recorded_per_route_template(
    own_api: TestClient, node: NodeCredentials
) -> None:
    own_api.get(
        f"/v1/nodes/{node.node_id}/metrics",
        params={
            "metric": "cpu.util_pct",
            "start": "2026-12-01T10:00:00Z",
            "end": "2026-12-01T11:00:00Z",
        },
    )

    m = scrape(own_api)
    key = (
        'ptp_http_request_duration_seconds_count{method="GET",'
        'route="/v1/nodes/{node_id}/metrics",status="200"}'
    )
    assert m[key] == 1


def test_batches_from_a_clock_far_ahead_of_server_time_are_counted_and_still_stored(
    own_api: TestClient, node: NodeCredentials
) -> None:
    now = datetime.now(UTC)
    slightly_ahead = batch_at(now + timedelta(seconds=2))  # ordinary NTP-level drift
    far_ahead = batch_at(now, now + timedelta(minutes=10))  # threshold is 60 s by default

    for body in (slightly_ahead, far_ahead):
        assert own_api.post("/v1/ingest", json=body, headers=bearer(node.token)).status_code == 200

    m = scrape(own_api)
    assert m["ptp_ingest_clock_skew_batches_total{}"] == 1
    assert m["ptp_ingest_samples_total{}"] == 3


@pytest.fixture
def json_logs() -> Iterator[io.StringIO]:
    """The API's log output, as configured for production, captured in memory."""
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    out = io.StringIO()
    configure_logging("INFO", stream=out)
    yield out
    root.handlers[:], root.level = saved


def log_lines(out: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in out.getvalue().splitlines()]


def test_every_ingest_log_line_is_json_with_the_request_id_and_node_id(
    own_api: TestClient, node: NodeCredentials, json_logs: io.StringIO
) -> None:
    skewed = batch_at(datetime.now(UTC) + timedelta(minutes=10))

    response = own_api.post("/v1/ingest", json=skewed, headers=bearer(node.token))

    request_id = response.headers["x-request-id"]
    lines = [line for line in log_lines(json_logs) if line.get("request_id") == request_id]
    messages = " | ".join(line["message"] for line in lines)
    assert "clock skew" in messages
    assert "stored" in messages
    assert any(line.get("status") == 200 and line.get("path") == "/v1/ingest" for line in lines)
    for line in lines:
        assert line["node_id"] == str(node.node_id)
        assert {"time", "level", "logger", "message"} <= line.keys()


def test_a_request_id_sent_by_the_caller_is_kept(
    own_api: TestClient, node: NodeCredentials, json_logs: io.StringIO
) -> None:
    body = batch_at(datetime.now(UTC))

    response = own_api.post(
        "/v1/ingest", json=body, headers={**bearer(node.token), "X-Request-ID": "trace-abc-123"}
    )

    assert response.headers["x-request-id"] == "trace-abc-123"
    assert any(line.get("request_id") == "trace-abc-123" for line in log_lines(json_logs))


def test_the_latency_report_reads_the_live_metrics(
    own_api: TestClient, node: NodeCredentials
) -> None:
    now = datetime.now(UTC)
    body = batch_at(*(now - timedelta(seconds=3) for _ in range(4)))
    assert own_api.post("/v1/ingest", json=body, headers=bearer(node.token)).status_code == 200

    summary = summarize(own_api.get("/metrics").text)

    assert summary.samples == 4
    assert summary.samples_per_minute == 4
    assert summary.p50_s is not None and 2.5 < summary.p50_s <= 5
