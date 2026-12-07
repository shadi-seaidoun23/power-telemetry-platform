"""Seam 1: Nodes register with their Capabilities and are listed through `/v1/nodes`."""

import hashlib
import time
from datetime import UTC, datetime, timedelta
from itertools import count
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from ptp_api.main import create_app
from ptp_api.settings import Settings

pytestmark = pytest.mark.integration

_names = count(1)

POWER = {"name": "cpu.package.power_w", "unit": "W", "source": "powercap"}
UTIL = {"name": "cpu.util_pct", "unit": "%", "source": "psutil"}


def registration(name: str | None = None, *metrics: dict[str, str]) -> dict[str, Any]:
    return {
        "name": name or f"reg-node-{next(_names)}",
        "kind": "real",
        "capabilities": {"metrics": list(metrics or (POWER,))},
    }


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def one_sample(metric: str = "cpu.package.power_w") -> dict[str, Any]:
    return {
        "batch_id": str(uuid4()),
        "samples": [{"time": "2026-12-01T10:00:00Z", "metric": metric, "value": 1.0}],
    }


def test_registering_returns_a_node_id_and_a_token_that_can_ingest(api: TestClient) -> None:
    response = api.post("/v1/nodes/register", json=registration())

    assert response.status_code == 201, response.text
    body = response.json()
    UUID(body["node_id"])
    assert len(body["token"]) >= 32
    ingest = api.post("/v1/ingest", json=one_sample(), headers=bearer(body["token"]))
    assert ingest.status_code == 200, ingest.text


def register(api: TestClient, body: dict[str, Any], token: str | None = None) -> dict[str, Any]:
    response = api.post("/v1/nodes/register", json=body, headers=bearer(token) if token else {})
    assert response.status_code in (200, 201), response.text
    result: dict[str, Any] = response.json()
    return result


def test_a_registered_node_shows_its_kind_and_capabilities_and_has_not_been_seen(
    api: TestClient,
) -> None:
    body = registration(None, POWER, UTIL)
    node_id = register(api, body)["node_id"]

    response = api.get(f"/v1/nodes/{node_id}")

    assert response.status_code == 200, response.text
    node = response.json()
    assert node["node_id"] == node_id
    assert node["name"] == body["name"]
    assert node["kind"] == "real"
    assert node["capabilities"] == {"metrics": [POWER, UTIL], "unavailable_sources": []}
    assert node["last_seen_at"] is None
    assert node["stale"] is False


def test_a_node_shows_the_sources_its_collector_could_not_use_and_why(api: TestClient) -> None:
    body = registration(None, UTIL)
    body["capabilities"]["unavailable_sources"] = [
        {"source": "powercap", "reason": "permission denied reading /sys/.../energy_uj"},
        {"source": "nvml", "reason": "NVML found no NVIDIA GPU"},
    ]
    node_id = register(api, body)["node_id"]

    node = api.get(f"/v1/nodes/{node_id}").json()

    assert node["capabilities"]["unavailable_sources"] == [
        {"source": "powercap", "reason": "permission denied reading /sys/.../energy_uj"},
        {"source": "nvml", "reason": "NVML found no NVIDIA GPU"},
    ]


def test_a_node_registered_without_unavailable_sources_lists_none(api: TestClient) -> None:
    node_id = register(api, registration())["node_id"]

    node = api.get(f"/v1/nodes/{node_id}").json()

    assert node["capabilities"]["unavailable_sources"] == []


def test_an_unknown_node_gets_404(api: TestClient) -> None:
    response = api.get("/v1/nodes/00000000-0000-4000-8000-000000000000")

    assert response.status_code == 404


def test_re_registering_with_the_token_updates_capabilities_and_keeps_the_node(
    api: TestClient,
) -> None:
    first = registration(None, POWER)
    creds = register(api, first)
    temp = {"name": "cpu.temp_c", "unit": "°C", "source": "hwmon"}

    response = api.post(
        "/v1/nodes/register",
        json={**first, "capabilities": {"metrics": [UTIL, temp]}},
        headers=bearer(creds["token"]),
    )

    assert response.status_code == 200, response.text
    assert response.json() == creds
    node = api.get(f"/v1/nodes/{creds['node_id']}").json()
    assert node["capabilities"] == {"metrics": [UTIL, temp], "unavailable_sources": []}
    same_name = [n for n in api.get("/v1/nodes").json() if n["name"] == first["name"]]
    assert [n["node_id"] for n in same_name] == [creds["node_id"]]


def test_the_node_list_shows_every_registered_node_with_its_kind(api: TestClient) -> None:
    real = register(api, registration())
    simulated = register(api, {**registration(), "kind": "simulated"})

    listed = {n["node_id"]: n["kind"] for n in api.get("/v1/nodes").json()}

    assert listed[real["node_id"]] == "real"
    assert listed[simulated["node_id"]] == "simulated"


def test_registering_a_taken_name_without_its_token_gets_409_and_issues_nothing(
    api: TestClient,
) -> None:
    body = registration()
    creds = register(api, body)

    response = api.post("/v1/nodes/register", json=body)

    assert response.status_code == 409
    assert body["name"] in response.json()["detail"]
    same_name = [n for n in api.get("/v1/nodes").json() if n["name"] == body["name"]]
    assert [n["node_id"] for n in same_name] == [creds["node_id"]]


def test_re_registering_with_an_unknown_token_gets_401(api: TestClient) -> None:
    response = api.post(
        "/v1/nodes/register", json=registration(), headers=bearer("not-a-real-token")
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_capabilities_listing_a_metric_twice_get_422(api: TestClient) -> None:
    response = api.post("/v1/nodes/register", json=registration(None, POWER, POWER))

    assert response.status_code == 422


def test_the_token_is_stored_only_as_a_hash(api: TestClient, timescale_url: str) -> None:
    # A storage property the API cannot show, so this one test looks in the database.
    creds = register(api, registration())

    with psycopg.connect(timescale_url) as conn:
        stored = conn.execute("SELECT * FROM nodes WHERE id = %s", (creds["node_id"],)).fetchone()

    assert stored is not None
    token = creds["token"]
    assert token not in str(stored)
    assert hashlib.sha256(token.encode()).digest() in stored


def read_unit(api: TestClient, node_id: str, metric: str) -> str | None:
    response = api.get(
        f"/v1/nodes/{node_id}/metrics",
        params={"metric": metric, "start": "2026-12-01T10:00:00Z", "end": "2026-12-01T11:00:00Z"},
    )
    assert response.status_code == 200, response.text
    unit: str | None = response.json()["unit"]
    return unit


def test_the_metric_catalog_takes_units_from_registered_capabilities(api: TestClient) -> None:
    clock = {"name": "gpu.0.clock_mhz", "unit": "MHz", "source": "amdgpu"}
    creds = register(api, registration(None, clock))

    assert read_unit(api, creds["node_id"], "gpu.0.clock_mhz") == "MHz"


def test_a_unit_that_contradicts_the_catalog_gets_409_and_registers_nothing(
    api: TestClient,
) -> None:
    register(api, registration(None, {"name": "fan.0.speed", "unit": "rpm", "source": "hwmon"}))
    body = registration(None, {"name": "fan.0.speed", "unit": "%", "source": "hwmon"})

    response = api.post("/v1/nodes/register", json=body)

    assert response.status_code == 409
    assert "fan.0.speed" in response.json()["detail"]
    assert body["name"] not in {n["name"] for n in api.get("/v1/nodes").json()}


def test_ingest_updates_the_last_seen_time(api: TestClient) -> None:
    creds = register(api, registration())
    before = datetime.now(UTC)

    api.post("/v1/ingest", json=one_sample(), headers=bearer(creds["token"]))

    node = api.get(f"/v1/nodes/{creds['node_id']}").json()
    last_seen = datetime.fromisoformat(node["last_seen_at"])
    assert before - timedelta(seconds=5) <= last_seen <= datetime.now(UTC) + timedelta(seconds=5)
    assert node["stale"] is False


@pytest.mark.usefixtures("api")  # migrated, policy jobs paused; same retention, so they stay so
def test_a_node_silent_longer_than_the_threshold_is_reported_stale_until_it_sends_again(
    api_settings: Settings,
) -> None:
    quick = api_settings.model_copy(update={"node_stale_after_s": 1.0})
    with TestClient(create_app(quick)) as api:
        creds = register(api, registration())
        api.post("/v1/ingest", json=one_sample(), headers=bearer(creds["token"]))
        assert api.get(f"/v1/nodes/{creds['node_id']}").json()["stale"] is False

        time.sleep(1.5)

        assert api.get(f"/v1/nodes/{creds['node_id']}").json()["stale"] is True
        listed = {n["node_id"]: n["stale"] for n in api.get("/v1/nodes").json()}
        assert listed[creds["node_id"]] is True

        api.post("/v1/ingest", json=one_sample(), headers=bearer(creds["token"]))

        assert api.get(f"/v1/nodes/{creds['node_id']}").json()["stale"] is False
