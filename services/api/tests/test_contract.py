"""Seam 1 contract: the running API keeps the promises of its own OpenAPI document.

Schemathesis generates requests from `/openapi.json` (valid and invalid ones) and checks each
response against the document: status codes, content types, response schemas, and that
invalid input is refused. The API runs for real (uvicorn on a free port) against the
Testcontainers TimescaleDB. Ingest and re-registration need a Node's bearer token, so every
request carries the token of a Node registered for this test.
"""

import socket
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx2
import pytest
import schemathesis
import uvicorn
from fastapi.testclient import TestClient
from schemathesis import Case
from schemathesis.checks import CheckFunction
from schemathesis.specs.openapi.checks import positive_data_acceptance, unsupported_method
from schemathesis.specs.openapi.schemas import OpenApiSchema

from ptp_api.main import create_app
from ptp_api.settings import Settings
from ptp_contracts import NodeCredentials
from ptp_contracts.times import MAX_UTC_OFFSET

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def live_api_url(api_settings: Settings) -> Iterator[str]:
    """A second API instance, served over a real socket so Schemathesis tests HTTP as sent."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(create_app(api_settings), host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert time.monotonic() < deadline, "API did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=30)


@pytest.fixture(scope="module")
def contract_node(live_api_url: str) -> NodeCredentials:
    response = httpx2.post(
        f"{live_api_url}/v1/nodes/register",
        json={
            "name": "contract-node",
            "kind": "simulated",
            "capabilities": {
                "metrics": [{"name": "cpu.package.power_w", "unit": "W", "source": "powercap"}]
            },
        },
    )
    assert response.status_code == 201, response.text
    return NodeCredentials.model_validate(response.json())


@pytest.fixture
def contract_schema(
    live_api_url: str, contract_node: NodeCredentials, pause_policies: object
) -> OpenApiSchema:
    # This instance's startup scheduled the policy jobs again (see conftest).
    assert callable(pause_policies)
    pause_policies()
    return schemathesis.openapi.from_url(f"{live_api_url}/openapi.json")


schema = schemathesis.pytest.from_fixture("contract_schema")


@schema.parametrize()
def test_api_conforms_to_its_openapi_document(
    case: Case[Any], contract_node: NodeCredentials
) -> None:
    case.call_and_validate(
        headers={"Authorization": f"Bearer {contract_node.token}"},
        excluded_checks=deliberate_exceptions(case),
    )


def deliberate_exceptions(case: Case[Any]) -> list[CheckFunction]:
    """Checks that cannot hold for this case, each for a reason the document cannot express.

    Also listed in the Comments of ticket 12.
    """
    excluded: list[CheckFunction] = []
    if case.path == "/v1/nodes/register":
        # `GET /v1/nodes/register` matches `GET /v1/nodes/{node_id}`, which answers 422
        # ("register" is not a UUID) rather than 405. Both routes behave as documented.
        excluded.append(unsupported_method)
        if _declares_a_metric_twice(case):
            # Each metric may be declared once; JSON Schema's `uniqueItems` compares whole
            # objects, not names, so this cannot be written down. The API answers 422.
            excluded.append(positive_data_acceptance)
    if case.path == "/v1/ingest" and _has_an_unreal_utc_offset(case):
        # `date-time` allows any offset, but PostgreSQL refuses those past ±15:59, so the
        # API takes only real ones (within ±14:00) and answers 422 otherwise.
        excluded.append(positive_data_acceptance)
    if _end_not_after_start(case):
        # OpenAPI cannot say `end` must be after `start` (metrics, Attribution, efficiency);
        # the API answers 422, as documented.
        excluded.append(positive_data_acceptance)
    return excluded


def _end_not_after_start(case: Case[Any]) -> bool:
    query = case.query or {}
    try:
        start = datetime.fromisoformat(str(query["start"]))
        end = datetime.fromisoformat(str(query["end"]))
        return end <= start
    except (KeyError, ValueError, TypeError):
        return False


def _declares_a_metric_twice(case: Case[Any]) -> bool:
    body: Any = case.body
    try:
        names = [str(m["name"]) for m in body["capabilities"]["metrics"]]
    except (KeyError, TypeError):
        return False
    return len(names) != len(set(names))


def _has_an_unreal_utc_offset(case: Case[Any]) -> bool:
    body: Any = case.body
    try:
        stamped = [*body["samples"], *body.get("processes", [])]
        times = [datetime.fromisoformat(str(item["time"])) for item in stamped]
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
    return any(abs(t.utcoffset() or timedelta()) > MAX_UTC_OFFSET for t in times)


# Contract bugs Schemathesis found, each pinned by an example of its own.


def test_ingest_body_schema_resolves_in_the_openapi_document(api: TestClient) -> None:
    document = api.get("/openapi.json").json()
    body = document["paths"]["/v1/ingest"]["post"]["requestBody"]["content"]["application/json"]

    assert body["schema"] == {"$ref": "#/components/schemas/SampleBatch"}
    assert {"SampleBatch", "Sample"} <= set(document["components"]["schemas"])


@pytest.mark.parametrize(
    ("time", "value"),
    [
        pytest.param(1_764_583_200, 1.0, id="unix-timestamp-time"),
        pytest.param("2026-12-01T10:00:00+15:00", 1.0, id="utc-offset-out-of-range"),
        pytest.param("2026-12-01T10:00:00Z", True, id="boolean-value"),
        pytest.param("2026-12-01T10:00:00Z", "1.5", id="string-value"),
    ],
)
def test_sample_outside_the_documented_schema_gets_422(
    api: TestClient, node: NodeCredentials, time: object, value: object
) -> None:
    response = api.post(
        "/v1/ingest",
        json={"batch_id": str(uuid4()), "samples": [{"time": time, "metric": "m", "value": value}]},
        headers={"Authorization": f"Bearer {node.token}"},
    )

    assert response.status_code == 422, response.text


def test_unit_with_a_control_character_gets_422(api: TestClient) -> None:
    response = api.post(
        "/v1/nodes/register",
        json={
            "name": "unit-with-nul",
            "kind": "real",
            "capabilities": {"metrics": [{"name": "m", "unit": "W\u0000", "source": "s"}]},
        },
    )

    assert response.status_code == 422, response.text


def test_reading_an_empty_metric_name_gets_422(api: TestClient, node: NodeCredentials) -> None:
    response = api.get(
        f"/v1/nodes/{node.node_id}/metrics",
        params={"metric": "", "start": "2026-12-01T00:00:00Z", "end": "2026-12-02T00:00:00Z"},
    )

    assert response.status_code == 422, response.text


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"gpu_pct": False}, id="boolean-gpu-pct"),
        pytest.param({"rank": "1"}, id="string-rank"),
        pytest.param({"pid": 2**31}, id="pid-past-the-column"),
        pytest.param({"name": "py\u0000"}, id="nul-in-name"),
        pytest.param({"time": "2026-12-01T10:00:00-16:00"}, id="utc-offset-out-of-range"),
    ],
)
def test_process_snapshot_outside_the_documented_schema_gets_422(
    api: TestClient, node: NodeCredentials, change: dict[str, object]
) -> None:
    snapshot = {"time": "2026-12-01T10:00:00Z", "rank": 1, "pid": 42, "name": "py", "cpu_pct": 5.0}
    response = api.post(
        "/v1/ingest",
        json={
            "batch_id": str(uuid4()),
            "samples": [{"time": "2026-12-01T10:00:00Z", "metric": "m", "value": 1.0}],
            "processes": [{**snapshot, **change}],
        },
        headers={"Authorization": f"Bearer {node.token}"},
    )

    assert response.status_code == 422, response.text


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/v1/efficiency", {"start": "1970-01-01T00:00:00Z", "end": "1"}),
        ("/v1/compare", {"metric": "cpu.util_pct", "start": "0", "end": "2026-12-02T00:00:00Z"}),
        ("/v1/anomalies", {"start": "1970-01-01T00:00:00Z", "end": "1.5"}),
    ],
    ids=["efficiency", "compare", "anomalies"],
)
def test_a_number_where_a_date_time_belongs_gets_422(
    api: TestClient, path: str, params: dict[str, str]
) -> None:
    # The document says `date-time`; Unix seconds are not one, so they are refused.
    response = api.get(path, params=params)

    assert response.status_code == 422, response.text
