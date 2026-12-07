"""Seam 1: Samples rolled up to 1-minute and 1-hour resolution, read back through `/v1`."""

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
# An hour boundary two days back: recent enough for every retention period.
H = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(days=2)


def ingest(api: TestClient, node: NodeCredentials, *samples: tuple[datetime, float]) -> None:
    body = {
        "batch_id": str(uuid4()),
        "samples": [{"time": t.isoformat(), "metric": METRIC, "value": v} for t, v in samples],
    }
    response = api.post("/v1/ingest", json=body, headers={"Authorization": f"Bearer {node.token}"})
    assert response.status_code == 200, response.text


def refresh_rollups(settings: Settings, start: datetime, end: datetime) -> None:
    """What the refresh policies do on their schedule, done now for [start, end)."""
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        for view in ("samples_1m", "samples_1h"):
            conn.execute("CALL refresh_continuous_aggregate(%s, %s, %s)", (view, start, end))


def read(
    api: TestClient, node: NodeCredentials, start: datetime, end: datetime, resolution: str
) -> Any:
    return api.get(
        f"/v1/nodes/{node.node_id}/metrics",
        params={
            "metric": METRIC,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "resolution": resolution,
        },
    )


def iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def test_rollups_hold_avg_min_max_and_count_per_minute_and_hour(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    m, s = timedelta(minutes=1), timedelta(seconds=1)
    ingest(
        api,
        node,
        (H - 30 * s, 100.0),  # the minute and hour before the window
        (H, 1.0),
        (H + 20 * s, 2.0),
        (H + 40 * s, 3.0),
        (H + m, 10.0),
        (H + m + 30 * s, 20.0),
        (H + 60 * m + 5 * s, 5.0),
    )
    refresh_rollups(api_settings, H - timedelta(hours=1), H + timedelta(hours=2))

    per_minute = read(api, node, H, H + timedelta(hours=2), "1m")
    per_hour = read(api, node, H, H + timedelta(hours=2), "1h")

    assert per_minute.status_code == 200, per_minute.text
    assert per_minute.json()["resolution"] == "1m"
    assert per_minute.json()["points"] == [
        {"time": iso(H), "value": 2.0, "min": 1.0, "max": 3.0, "count": 3},
        {"time": iso(H + m), "value": 15.0, "min": 10.0, "max": 20.0, "count": 2},
        {"time": iso(H + 60 * m), "value": 5.0, "min": 5.0, "max": 5.0, "count": 1},
    ]
    assert per_hour.status_code == 200, per_hour.text
    assert per_hour.json()["resolution"] == "1h"
    assert per_hour.json()["points"] == [
        {"time": iso(H), "value": 7.2, "min": 1.0, "max": 20.0, "count": 5},
        {"time": iso(H + 60 * m), "value": 5.0, "min": 5.0, "max": 5.0, "count": 1},
    ]


def test_an_unknown_resolution_gets_422(api: TestClient, node: NodeCredentials) -> None:
    response = read(api, node, H, H + timedelta(hours=1), "5m")

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "resolution"]


def test_a_read_over_the_point_limit_gets_422_pointing_to_a_coarser_resolution(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    limit = api_settings.read_max_points
    times = [H + timedelta(seconds=i) for i in range(limit + 1)]
    ingest(api, node, *((t, 1.0) for t in times[:limit]))
    ingest(api, node, (times[limit], 1.0))
    window = (H, H + timedelta(hours=1))
    refresh_rollups(api_settings, *window)

    too_many = read(api, node, *window, "raw")
    at_the_limit = read(api, node, H, times[limit], "raw")
    rolled_up = read(api, node, *window, "1m")

    assert too_many.status_code == 422
    assert f"More than {limit} points" in too_many.json()["detail"]
    assert "`resolution`" in too_many.json()["detail"]
    assert at_the_limit.status_code == 200
    assert len(at_the_limit.json()["points"]) == limit
    assert rolled_up.status_code == 200, rolled_up.text
    assert sum(p["count"] for p in rolled_up.json()["points"]) == limit + 1


def run_policies(settings: Settings, kind: str) -> None:
    """Run now, in place of the scheduler, every policy job of one kind."""
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        jobs = conn.execute(
            "SELECT job_id FROM timescaledb_information.jobs WHERE proc_name = %s", (kind,)
        ).fetchall()
        assert jobs, f"no {kind} jobs"
        for (job_id,) in jobs:
            conn.execute("CALL run_job(%s)", (job_id,))


def test_each_resolution_keeps_samples_for_its_configured_retention(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    # Ages against the test config: raw 5 days, 1-minute 30 days, 1-hour 60 days.
    ages = {"4d": 4, "6d": 6, "40d": 40, "150d": 150}
    times = {name: now - timedelta(days=days) for name, days in ages.items()}
    ingest(api, node, *((t, 1.0) for t in times.values()))
    refresh_rollups(api_settings, now - timedelta(days=151), now)

    run_policies(api_settings, "policy_retention")

    def kept(resolution: str) -> list[str]:
        response = read(api, node, now - timedelta(days=151), now, resolution)
        assert response.status_code == 200, response.text
        found = {datetime.fromisoformat(p["time"]) for p in response.json()["points"]}
        bucket = {"raw": timedelta(0), "1m": timedelta(minutes=1), "1h": timedelta(hours=1)}
        return [
            name
            for name, t in times.items()
            if any(b <= t <= b + bucket[resolution] for b in found)
        ]

    assert kept("raw") == ["4d"]
    assert kept("1m") == ["4d", "6d"]
    assert kept("1h") == ["4d", "6d", "40d"]


def test_old_raw_samples_are_compressed_per_node_and_metric_and_still_read_back(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    t = datetime.now(UTC).replace(microsecond=0) - timedelta(days=2)
    ingest(api, node, (t, 4.5), (t + timedelta(seconds=1), 5.5))

    run_policies(api_settings, "policy_compression")

    with psycopg.connect(api_settings.database_url) as conn:
        compressed = conn.execute(
            "SELECT is_compressed FROM timescaledb_information.chunks"
            " WHERE hypertable_name = 'samples' AND range_start <= %s AND range_end > %s",
            (t, t),
        ).fetchone()
        segment_by = conn.execute(
            "SELECT attname FROM timescaledb_information.compression_settings"
            " WHERE hypertable_name = 'samples' AND segmentby_column_index IS NOT NULL"
            " ORDER BY segmentby_column_index"
        ).fetchall()
    assert compressed == (True,)
    assert segment_by == [("node_id",), ("metric_id",)]
    response = read(api, node, t, t + timedelta(minutes=1), "raw")
    assert response.json()["points"] == [
        {"time": iso(t), "value": 4.5},
        {"time": iso(t + timedelta(seconds=1)), "value": 5.5},
    ]


def test_restarting_the_api_keeps_one_retention_policy_per_table_from_config(
    api: TestClient, api_settings: Settings
) -> None:
    with TestClient(create_app(api_settings)):
        pass

    with psycopg.connect(api_settings.database_url) as conn:
        policies = conn.execute(
            "SELECT coalesce(c.view_name, j.hypertable_name), (j.config->>'drop_after')::interval"
            " FROM timescaledb_information.jobs j"
            " LEFT JOIN timescaledb_information.continuous_aggregates c"
            "   ON c.materialization_hypertable_name = j.hypertable_name"
            " WHERE j.proc_name = 'policy_retention' ORDER BY 1"
        ).fetchall()
    assert policies == [
        ("process_snapshots", timedelta(days=5)),  # raw data, kept as long as raw Samples
        ("samples", timedelta(days=5)),
        ("samples_1h", timedelta(days=60)),
        ("samples_1m", timedelta(days=30)),
    ]


def retention_jobs(settings: Settings) -> list[tuple[int, str, timedelta, bool]]:
    with psycopg.connect(settings.database_url) as conn:
        return conn.execute(
            "SELECT j.job_id, coalesce(c.view_name, j.hypertable_name),"
            " (j.config->>'drop_after')::interval, j.scheduled"
            " FROM timescaledb_information.jobs j"
            " LEFT JOIN timescaledb_information.continuous_aggregates c"
            "   ON c.materialization_hypertable_name = j.hypertable_name"
            " WHERE j.proc_name = 'policy_retention' ORDER BY 2"
        ).fetchall()


def test_restarting_the_api_with_the_same_config_leaves_its_retention_jobs_alone(
    api: TestClient, api_settings: Settings
) -> None:
    # Recreating them would schedule them again (here: run them in the middle of other tests).
    before = retention_jobs(api_settings)

    with TestClient(create_app(api_settings)):
        after = retention_jobs(api_settings)

    assert after == before


def test_restarting_the_api_with_a_new_retention_replaces_that_tables_policy(
    api: TestClient, api_settings: Settings, pause_policies: Callable[[], None]
) -> None:
    longer = api_settings.model_copy(update={"retention_1h": timedelta(days=61)})
    try:
        with TestClient(create_app(longer)):
            pause_policies()
            changed = {name: keep for _, name, keep, _ in retention_jobs(api_settings)}
    finally:
        with TestClient(create_app(api_settings)):
            pause_policies()

    assert changed == {
        "process_snapshots": timedelta(days=5),
        "samples": timedelta(days=5),
        "samples_1m": timedelta(days=30),
        "samples_1h": timedelta(days=61),
    }
