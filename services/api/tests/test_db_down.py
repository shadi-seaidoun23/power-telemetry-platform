"""Seam 1: while the database is down, `/readyz` and ingest both answer 503.

Uses a TimescaleDB container of its own, which the test stops part-way.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from testcontainers.community.postgres import PostgresContainer

from ptp_api.main import create_app
from ptp_api.settings import Settings

pytestmark = pytest.mark.integration


def a_batch() -> dict[str, object]:
    sample = {"time": datetime.now(UTC).isoformat(), "metric": "cpu.util_pct", "value": 1.0}
    return {"batch_id": str(uuid4()), "samples": [sample]}


def test_readyz_and_ingest_answer_503_while_the_database_is_down(
    own_timescale: PostgresContainer,
) -> None:
    db = own_timescale
    url = db.get_connection_url()
    with TestClient(create_app(Settings(database_url=url, db_timeout_s=1.0))) as api:
        registered = api.post(
            "/v1/nodes/register",
            json={"name": "db-down-node", "kind": "simulated", "capabilities": {"metrics": []}},
        )
        auth = {"Authorization": f"Bearer {registered.json()['token']}"}
        assert api.get("/readyz").status_code == 200
        assert api.get("/readyz").json() == {"status": "ready"}
        assert api.post("/v1/ingest", json=a_batch(), headers=auth).status_code == 200

        db.get_wrapped_container().stop(timeout=5)

        ready = api.get("/readyz")
        ingest = api.post("/v1/ingest", json=a_batch(), headers=auth)
        healthz = api.get("/healthz")
        metrics = api.get("/metrics").text

    assert ready.status_code == 503
    assert ready.json()["status"] == "unavailable"
    assert ingest.status_code == 503
    assert ingest.headers["retry-after"]
    assert "database" in ingest.json()["detail"].lower()
    assert healthz.status_code == 200  # the process itself is still alive
    assert "ptp_db_unavailable_total 2.0" in metrics
    assert 'ptp_ingest_batches_total{outcome="rejected"} 1.0' in metrics
