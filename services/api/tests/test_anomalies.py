"""Seam 1: the detector runs over the 1-minute rollups; its Anomalies are read back through
`GET /v1/anomalies`."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from ptp_api.settings import Settings
from ptp_contracts import NodeCredentials
from ptp_detector import DetectorConfig, run_once

pytestmark = pytest.mark.integration

POWER = "cpu.package.power_w"
M = timedelta(minutes=1)
# A minute boundary a few hours back: inside every retention period, and older than the
# refresh watermark other tests may have moved, so each test refreshes its own window.
T0 = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(hours=6)

# Small enough that a test needs only a few dozen minutes of data.
CONFIG = DetectorConfig(window=20, threshold=4.0, min_points=10)

# 9 and 11 in turn: a baseline with mean 10 and standard deviation 1.
BASELINE = [9.0, 11.0]


def ingest(
    api: TestClient, node: NodeCredentials, values: Sequence[float], metric: str, first: int = 0
) -> None:
    """One Sample per minute from minute `first`, so each 1-minute bucket holds that value."""
    samples = [
        {"time": (T0 + i * M).isoformat(), "metric": metric, "value": v}
        for i, v in enumerate(values, start=first)
    ]
    for at in range(0, len(samples), 100):
        response = api.post(
            "/v1/ingest",
            json={"batch_id": str(uuid4()), "samples": samples[at : at + 100]},
            headers={"Authorization": f"Bearer {node.token}"},
        )
        assert response.status_code == 200, response.text


def refresh_rollup(settings: Settings, minutes: int) -> None:
    """What the 1-minute refresh policy does on its schedule, done now for the test window."""
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute(
            "CALL refresh_continuous_aggregate('samples_1m', %s, %s)",
            (T0, T0 + (minutes + 1) * M),
        )


def detect(
    api: TestClient,
    node: NodeCredentials,
    settings: Settings,
    values: Sequence[float],
    *,
    metric: str = POWER,
    config: DetectorConfig = CONFIG,
    first: int = 0,
) -> None:
    """Store one value per minute from minute `first`, then run the detector as it would
    run just after the last of them."""
    ingest(api, node, values, metric, first)
    minutes = first + len(values)
    refresh_rollup(settings, minutes)
    run_detector(settings, minutes, config)


def run_detector(settings: Settings, minutes: int, config: DetectorConfig = CONFIG) -> None:
    """Run the detector as it would run once minute `minutes` from T0 has settled."""
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        run_once(conn, config, now=T0 + minutes * M + config.settle)


def anomalies(api: TestClient, node: NodeCredentials | None, minutes: int = 120) -> Any:
    params = {"start": T0.isoformat(), "end": (T0 + minutes * M).isoformat()}
    if node is not None:
        params["node"] = str(node.node_id)
    response = api.get("/v1/anomalies", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def baseline(minutes: int) -> list[float]:
    return [BASELINE[i % 2] for i in range(minutes)]


def test_a_power_spike_is_one_anomaly_with_its_peak_and_baseline(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    detect(api, node, api_settings, [*baseline(30), 100.0, 120.0, 100.0, *baseline(10)])

    [found] = anomalies(api, node)

    assert found["node_id"] == str(node.node_id)
    assert found["metric"] == POWER
    assert found["start"] == iso(T0 + 30 * M)
    assert found["end"] == iso(T0 + 33 * M)
    assert found["peak_value"] == 120.0
    assert found["peak_z"] == pytest.approx(110.0)
    assert found["baseline_mean"] == pytest.approx(10.0)
    assert found["baseline_std"] == pytest.approx(1.0)


def test_each_anomaly_records_the_detector_version_with_its_window_and_threshold(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    detect(api, node, api_settings, [*baseline(30), 100.0, *baseline(5)])

    [found] = anomalies(api, node)

    assert found["detector_version"] == (
        "zscore-1(window=20,threshold=4,min_points=10,min_std_ratio=0.01)"
    )


def test_a_higher_threshold_lets_a_smaller_departure_pass(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    # z = 15 against the 9/11 baseline: flagged at threshold 4, not at threshold 20.
    config = DetectorConfig(window=20, threshold=20.0, min_points=10)
    detect(api, node, api_settings, [*baseline(30), 25.0, *baseline(5)], config=config)

    assert anomalies(api, node) == []


def test_a_departure_lasting_a_whole_window_becomes_the_new_baseline(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    values = [*baseline(12), *([50.0] * 12), *baseline(12)]
    config = DetectorConfig(window=10, threshold=4.0, min_points=10)
    detect(api, node, api_settings, values, config=config)

    found = anomalies(api, node)

    # 50 is flagged for 10 minutes (one window), then is the norm; so the return to 9/11
    # departs from it, again for one window.
    assert [(a["start"], a["end"]) for a in found] == [
        (iso(T0 + 12 * M), iso(T0 + 22 * M)),
        (iso(T0 + 24 * M), iso(T0 + 34 * M)),
    ]


def test_a_drop_is_an_anomaly_too_with_a_negative_peak(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    detect(api, node, api_settings, [*baseline(30), 2.0, 0.0, 4.0, *baseline(5)])

    [found] = anomalies(api, node)

    assert (found["peak_z"], found["peak_value"]) == (pytest.approx(-10.0), 0.0)


def test_a_constant_metric_flags_a_change_of_a_few_percent_but_not_a_tiny_one(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    # The standard deviation of a constant series is floored at 1 % of its mean (0.1 here).
    detect(api, node, api_settings, [*([10.0] * 30), 10.5, 10.0])
    detect(api, node, api_settings, [*([10.0] * 30), 10.3, 10.0], metric="cpu.util_pct")

    [found] = anomalies(api, node)

    assert (found["metric"], found["peak_z"]) == (POWER, pytest.approx(5.0))


def test_running_the_detector_again_over_the_same_data_adds_no_anomalies(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    detect(api, node, api_settings, [*baseline(30), 100.0, 120.0, *baseline(10)])
    [first] = anomalies(api, node)

    run_detector(api_settings, 40)
    run_detector(api_settings, 55)

    assert anomalies(api, node) == [first]


def test_an_anomaly_still_going_on_has_no_end_until_a_later_run_sees_it_end(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    detect(api, node, api_settings, [*baseline(30), 100.0, 120.0])
    [ongoing] = anomalies(api, node)

    detect(api, node, api_settings, [130.0, *baseline(4)], first=32)
    [ended] = anomalies(api, node)

    assert ongoing["end"] is None
    assert ended["id"] == ongoing["id"]
    assert (ended["start"], ended["end"]) == (iso(T0 + 30 * M), iso(T0 + 33 * M))
    assert ended["peak_value"] == 130.0


def test_a_missing_minute_ends_an_anomaly(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    detect(api, node, api_settings, [*baseline(30), 100.0])
    detect(api, node, api_settings, [100.0, *baseline(4)], first=32)

    found = anomalies(api, node)

    assert [(a["start"], a["end"]) for a in found] == [
        (iso(T0 + 30 * M), iso(T0 + 31 * M)),
        (iso(T0 + 32 * M), iso(T0 + 33 * M)),
    ]


def test_anomalies_are_found_per_metric(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    detect(api, node, api_settings, [*baseline(30), 100.0, *baseline(5)])
    detect(api, node, api_settings, [*baseline(33), 0.0, *baseline(2)], metric="cpu.util_pct")

    found = anomalies(api, node)

    assert [(a["metric"], a["start"]) for a in found] == [
        (POWER, iso(T0 + 30 * M)),
        ("cpu.util_pct", iso(T0 + 33 * M)),
    ]


def register(api: TestClient) -> NodeCredentials:
    response = api.post(
        "/v1/nodes/register",
        json={
            "name": f"anomalies-{uuid4().hex[:8]}",
            "kind": "simulated",
            "capabilities": {
                "metrics": [{"name": POWER, "unit": "W", "source": "powercap"}],
            },
        },
    )
    assert response.status_code == 201, response.text
    return NodeCredentials.model_validate(response.json())


def ids(api: TestClient, start: int, end: int, node: NodeCredentials | None = None) -> set[str]:
    """IDs of the Anomalies `GET /v1/anomalies` serves for minutes [start, end) from T0."""
    params = {"start": (T0 + start * M).isoformat(), "end": (T0 + end * M).isoformat()}
    if node is not None:
        params["node"] = str(node.node_id)
    response = api.get("/v1/anomalies", params=params)
    assert response.status_code == 200, response.text
    return {a["id"] for a in response.json()}


def test_anomalies_overlapping_the_window_are_served_not_only_those_starting_in_it(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    detect(api, node, api_settings, [*baseline(30), 100.0, 100.0, 100.0, *baseline(5)])
    [spike] = anomalies(api, node)  # minutes [30, 33)

    assert ids(api, 0, 31, node) == {spike["id"]}
    assert ids(api, 32, 40, node) == {spike["id"]}
    assert ids(api, 0, 30, node) == set()
    assert ids(api, 33, 40, node) == set()


def test_an_ongoing_anomaly_overlaps_every_window_after_its_start(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    detect(api, node, api_settings, [*baseline(30), 100.0])
    [ongoing] = anomalies(api, node)

    assert ids(api, 500, 600, node) == {ongoing["id"]}


def test_without_a_node_the_whole_fleets_anomalies_are_served(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    other = register(api)
    detect(api, node, api_settings, [*baseline(30), 100.0, *baseline(5)])
    detect(api, other, api_settings, [*baseline(31), 100.0, *baseline(4)])
    [mine], [theirs] = anomalies(api, node), anomalies(api, other)

    assert {mine["id"], theirs["id"]} <= ids(api, 0, 60)


V4 = "zscore-1(window=20,threshold=4,min_points=10,min_std_ratio=0.01)"
V5 = "zscore-1(window=20,threshold=5,min_points=10,min_std_ratio=0.01)"


def test_every_detector_version_is_served_unless_one_is_asked_for(
    api: TestClient, node: NodeCredentials, api_settings: Settings
) -> None:
    # The same spike, found once by a detector at threshold 4 and once (after a settings
    # change) at threshold 5.
    detect(api, node, api_settings, [*baseline(30), 100.0, *baseline(5)])
    run_detector(api_settings, 36, DetectorConfig(window=20, threshold=5.0, min_points=10))
    window = {"start": T0.isoformat(), "end": (T0 + 120 * M).isoformat(), "node": str(node.node_id)}

    def versions(**extra: str) -> list[str]:
        response = api.get("/v1/anomalies", params={**window, **extra})
        assert response.status_code == 200, response.text
        return sorted(a["detector_version"] for a in response.json())

    assert versions() == [V4, V5]
    assert versions(detector_version=V5) == [V5]
    assert versions(detector_version="zscore-0(unknown)") == []


def test_a_node_the_platform_does_not_know_has_no_anomalies(api: TestClient) -> None:
    response = api.get(
        "/v1/anomalies",
        params={"start": T0.isoformat(), "end": (T0 + M).isoformat(), "node": str(uuid4())},
    )

    assert (response.status_code, response.json()) == (200, [])


@pytest.mark.parametrize(
    "params",
    [
        {"start": (T0 + M).isoformat(), "end": T0.isoformat()},
        {"end": T0.isoformat()},
        {"start": T0.isoformat(), "end": (T0 + M).isoformat(), "node": "sim-1"},
        {"start": T0.isoformat(), "end": (T0 + M).isoformat(), "detector_version": "a\x00b"},
        {"start": T0.isoformat(), "end": (T0 + M).isoformat(), "detector_version": ""},
    ],
    ids=["end before start", "no start", "node not an ID", "NUL in version", "empty version"],
)
def test_a_bad_window_node_or_version_is_rejected(api: TestClient, params: dict[str, str]) -> None:
    assert api.get("/v1/anomalies", params=params).status_code == 422
