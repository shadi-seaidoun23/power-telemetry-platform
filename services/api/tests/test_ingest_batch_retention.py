"""Seam 1: batch idempotency records expire with the raw Samples, seen through `/v1/ingest`."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from ptp_api.main import create_app
from ptp_api.settings import Settings
from ptp_contracts import NodeCredentials

pytestmark = pytest.mark.integration

METRIC = "cpu.package.power_w"
CLEANUP_JOB = "ptp_drop_expired_ingest_batches"
CHUNK_S = 6 * 3600  # raw chunk length (migration 0006)


def batch_at(*times: datetime) -> dict[str, Any]:
    return {
        "batch_id": str(uuid4()),
        "samples": [{"time": t.isoformat(), "metric": METRIC, "value": 1.0} for t in times],
    }


def send(api: TestClient, node: NodeCredentials, body: dict[str, Any]) -> dict[str, Any]:
    response = api.post("/v1/ingest", json=body, headers={"Authorization": f"Bearer {node.token}"})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def run_jobs(settings: Settings, proc_name: str) -> None:
    """Run now, in place of the scheduler, every job of one kind."""
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        jobs = conn.execute(
            "SELECT job_id FROM timescaledb_information.jobs WHERE proc_name = %s", (proc_name,)
        ).fetchall()
        assert jobs, f"no {proc_name} jobs"
        for (job_id,) in jobs:
            conn.execute("CALL run_job(%s)", (job_id,))


def expire(settings: Settings) -> None:
    """What the scheduler does over time: raw retention first, then the batch cleanup."""
    run_jobs(settings, "policy_retention")
    run_jobs(settings, CLEANUP_JOB)


def raw_points(api: TestClient, node: NodeCredentials, start: datetime) -> list[Any]:
    response = api.get(
        f"/v1/nodes/{node.node_id}/metrics",
        params={
            "metric": METRIC,
            "start": start.isoformat(),
            "end": (start + timedelta(minutes=1)).isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    points: list[Any] = response.json()["points"]
    return points


def test_a_batch_whose_samples_retention_dropped_is_forgotten_and_a_retained_one_is_not(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    # The test config keeps raw Samples 5 days.
    expired = batch_at(now - timedelta(days=10))
    retained = batch_at(now - timedelta(days=1))
    send(api, node, expired)
    send(api, node, retained)

    expire(api_settings)

    assert send(api, node, expired)["duplicate"] is False
    assert send(api, node, retained)["duplicate"] is True
    assert len(raw_points(api, node, now - timedelta(days=1))) == 1


def test_a_batch_past_the_retention_age_is_still_a_duplicate_while_its_samples_are_kept(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    # Retention drops whole 6-hour chunks, so a Sample just past 5 days old is still kept.
    t = datetime.now(UTC).replace(microsecond=0) - timedelta(days=5, seconds=1)
    chunk_end = datetime.fromtimestamp((t.timestamp() // CHUNK_S + 1) * CHUNK_S, UTC)
    if chunk_end - t < timedelta(minutes=2):
        pytest.skip("too close to a chunk boundary: the chunk could expire during the test")
    old_but_kept = batch_at(t)
    send(api, node, old_but_kept)

    expire(api_settings)

    assert len(raw_points(api, node, t)) == 1
    assert send(api, node, old_but_kept)["duplicate"] is True
    assert len(raw_points(api, node, t)) == 1


def cleanup_jobs(settings: Settings) -> list[tuple[int, timedelta, bool, datetime | None]]:
    with psycopg.connect(settings.database_url) as conn:
        return conn.execute(
            "SELECT job_id, (config->>'drop_after')::interval, scheduled, next_start"
            " FROM timescaledb_information.jobs WHERE proc_name = %s",
            (CLEANUP_JOB,),
        ).fetchall()


def test_the_cleanup_runs_on_a_schedule_with_the_raw_retention(
    api: TestClient, api_settings: Settings
) -> None:
    with psycopg.connect(api_settings.database_url) as conn:
        jobs = conn.execute(
            "SELECT (config->>'drop_after')::interval, schedule_interval"
            " FROM timescaledb_information.jobs WHERE proc_name = %s",
            (CLEANUP_JOB,),
        ).fetchall()

    assert jobs == [(timedelta(days=5), timedelta(hours=1))]


def test_restarting_the_api_with_the_same_config_leaves_the_cleanup_job_alone(
    api: TestClient, api_settings: Settings
) -> None:
    # Recreating it would schedule it again (here: run it in the middle of other tests).
    before = cleanup_jobs(api_settings)

    with TestClient(create_app(api_settings)):
        after = cleanup_jobs(api_settings)

    assert len(before) == 1
    assert after == before


def test_restarting_the_api_with_a_new_raw_retention_replaces_the_cleanup_job(
    api: TestClient, api_settings: Settings, pause_policies: Callable[[], None]
) -> None:
    longer = api_settings.model_copy(update={"retention_raw": timedelta(days=6)})
    try:
        with TestClient(create_app(longer)):
            pause_policies()
            changed = [keep for _, keep, _, _ in cleanup_jobs(api_settings)]
    finally:
        with TestClient(create_app(api_settings)):
            pause_policies()

    assert changed == [timedelta(days=6)]
    assert [keep for _, keep, _, _ in cleanup_jobs(api_settings)] == [timedelta(days=5)]
