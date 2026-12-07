"""Seam 4: Anomalies scored against the Injected faults of a ground-truth file."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from ptp_contracts import Anomaly
from ptp_detector.scoring import ScenarioScore, report, score
from ptp_simulator import GroundTruth, GroundTruthNode, InjectedFault

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)
M = timedelta(minutes=1)
S = timedelta(seconds=1)


def node(name: str, scenario: str) -> GroundTruthNode:
    return GroundTruthNode(node_id=uuid4(), name=name, scenario=scenario, seed=1)


def fault(on: GroundTruthNode, kind: str, start: datetime, minutes: int = 3) -> InjectedFault:
    return InjectedFault.model_validate(
        {
            "node_id": on.node_id,
            "node_name": on.name,
            "scenario": on.scenario,
            "kind": kind,
            "start": start,
            "end": start + minutes * M,
            "metrics": [] if kind == "offline" else ["cpu.package.power_w"],
            "workload": None,
        }
    )


def truth(nodes: list[GroundTruthNode], faults: list[InjectedFault]) -> GroundTruth:
    return GroundTruth(seed=1, run_start=T0, run_end=T0 + 120 * M, nodes=nodes, faults=faults)


def anomaly(
    on: GroundTruthNode, start: datetime, end: datetime | None, metric: str = "cpu.package.power_w"
) -> Anomaly:
    return Anomaly(
        id=uuid4(),
        node_id=on.node_id,
        metric=metric,
        start=start,
        end=end,
        peak_z=9.0,
        peak_value=100.0,
        baseline_mean=8.0,
        baseline_std=1.0,
        detector_version="test",
    )


def by_scenario(scores: list[ScenarioScore]) -> dict[str, ScenarioScore]:
    return {s.scenario: s for s in scores}


def test_an_anomaly_overlapping_a_fault_detects_it_and_any_other_is_a_false_positive() -> None:
    spiky = node("sim-1", "power-spike")
    first = fault(spiky, "power-spike", T0 + 40 * M + 20 * S)
    second = fault(spiky, "power-spike", T0 + 60 * M + 20 * S)
    found = [
        anomaly(spiky, T0 + 40 * M, T0 + 44 * M),
        anomaly(spiky, T0 + 41 * M, T0 + 43 * M, metric="cpu.util_pct"),
        anomaly(spiky, T0 + 90 * M, T0 + 91 * M),
    ]

    row, _ = score(truth([spiky], [first, second]), found)

    assert (row.faults, row.detected, row.anomalies, row.false_positives) == (2, 1, 3, 1)
    assert row.recall == pytest.approx(0.5)
    assert row.precision == pytest.approx(2 / 3)


def test_detection_delay_runs_from_the_fault_start_to_the_end_of_the_first_flagged_minute() -> None:
    # The first flagged minute is complete, and the detector can see it, only when it ends.
    spiky = node("sim-1", "power-spike")
    faults = [
        fault(spiky, "power-spike", T0 + 20 * M + 20 * S),  # flagged from 20 min: 40 s
        fault(spiky, "power-spike", T0 + 40 * M + 50 * S),  # flagged from 41 min: 70 s
        fault(spiky, "power-spike", T0 + 60 * M + 30 * S),  # flagged from 60 min: 30 s
    ]
    found = [
        anomaly(spiky, T0 + 20 * M, T0 + 24 * M),
        anomaly(spiky, T0 + 41 * M, T0 + 44 * M),
        anomaly(spiky, T0 + 62 * M, T0 + 63 * M, metric="cpu.temp_c"),
        anomaly(spiky, T0 + 60 * M, T0 + 64 * M),
    ]

    row, _ = score(truth([spiky], faults), found)

    assert row.median_delay == timedelta(seconds=40)


def test_an_ongoing_anomaly_overlaps_a_fault_after_its_start() -> None:
    spiky = node("sim-1", "power-spike")

    row, _ = score(
        truth([spiky], [fault(spiky, "power-spike", T0 + 50 * M)]),
        [anomaly(spiky, T0 + 47 * M, None)],
    )

    assert (row.detected, row.false_positives) == (1, 0)


def test_any_anomaly_on_a_fault_free_node_is_a_false_positive() -> None:
    idle, steady = node("sim-1", "idle"), node("sim-2", "steady-load")

    scores = by_scenario(score(truth([idle, steady], []), [anomaly(idle, T0, T0 + M)]))

    assert (scores["idle"].anomalies, scores["idle"].false_positives) == (1, 1)
    assert scores["idle"].precision == 0.0
    assert scores["idle"].recall is None
    assert (scores["steady-load"].anomalies, scores["steady-load"].precision) == (0, None)


def test_offline_faults_and_the_anomalies_during_them_are_not_scored() -> None:
    offline = node("sim-1", "goes-offline")
    outage = fault(offline, "offline", T0 + 30 * M)
    found = [anomaly(offline, T0 + 31 * M, T0 + 32 * M), anomaly(offline, T0 + 80 * M, None)]

    row, _ = score(truth([offline], [outage]), found)

    assert (row.faults, row.unscored_faults, row.recall) == (0, 1, None)
    assert (row.anomalies, row.false_positives) == (1, 1)


def test_the_report_has_a_row_per_scenario_and_says_why_offline_faults_are_not_scored() -> None:
    spiky, offline = node("sim-1", "power-spike"), node("sim-2", "goes-offline")
    faults = [
        fault(spiky, "power-spike", T0 + 40 * M + 20 * S),
        fault(offline, "offline", T0 + 40 * M),
    ]

    text = report(score(truth([spiky, offline], faults), [anomaly(spiky, T0 + 40 * M, None)]))

    lines = text.splitlines()
    [spike_row] = [line for line in lines if line.startswith("power-spike")]
    assert spike_row.split() == ["power-spike", "1", "1", "1", "1", "0", "1.00", "1.00", "40s"]
    assert any("offline" in line and "stale Node" in line for line in lines)


def test_a_last_row_scores_the_whole_fleet() -> None:
    idle, spiky = node("sim-1", "idle"), node("sim-2", "power-spike")
    faults = [
        fault(spiky, "power-spike", T0 + 20 * M + 30 * S),
        fault(spiky, "power-spike", T0 + 40 * M + 30 * S),
    ]
    found = [anomaly(idle, T0, T0 + M), anomaly(spiky, T0 + 20 * M, T0 + 23 * M)]

    *_, fleet = score(truth([idle, spiky], faults), found)

    assert (fleet.scenario, fleet.nodes, fleet.faults, fleet.detected) == ("all", 2, 2, 1)
    assert (fleet.anomalies, fleet.false_positives, fleet.median_delay) == (2, 1, 30 * S)
