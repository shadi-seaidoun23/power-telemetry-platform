"""Seam 4: Simulated nodes' Injected faults as ground truth for the detector, run against the
real API. Only the `power-spike` recall is asserted; the rest is reported (`make score`)."""

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ptp_api.settings import Settings
from ptp_detector import DetectorConfig
from ptp_detector.score_run import score_fleet
from ptp_detector.scoring import report
from ptp_simulator import FaultSchedule

pytestmark = pytest.mark.integration

MIN_POWER_SPIKE_RECALL = 0.9


def test_the_detector_finds_most_power_spikes(
    api: TestClient, api_settings: Settings, tmp_path: Path
) -> None:
    _, scores = score_fleet(
        api,
        api_settings.database_url,
        workdir=tmp_path,
        nodes=3,
        scenarios=["power-spike", "idle"],
        seed=11,
        run=timedelta(minutes=70),
        schedule=FaultSchedule(first_at_s=35 * 60, duration_s=180, every_s=15 * 60, jitter_s=60),
        config=DetectorConfig(),
    )
    print(report(scores))  # shown with `pytest -s`, and on failure

    [spikes] = [s for s in scores if s.scenario == "power-spike"]
    assert spikes.faults == 6  # 2 Nodes, at 35, 50 and 65 minutes
    assert spikes.recall is not None and spikes.recall >= MIN_POWER_SPIKE_RECALL
