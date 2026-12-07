"""The detector's window and threshold come from `PTP_DETECTOR_*` environment variables."""

import pytest
from pydantic import ValidationError

from ptp_detector.settings import DetectorSettings


def test_window_and_threshold_are_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PTP_DETECTOR_WINDOW", "60")
    monkeypatch.setenv("PTP_DETECTOR_THRESHOLD", "3.5")
    monkeypatch.setenv("PTP_DETECTOR_MIN_POINTS", "20")

    config = DetectorSettings().config()

    assert config.version == "zscore-1(window=60,threshold=3.5,min_points=20,min_std_ratio=0.01)"


def test_the_defaults_are_a_30_minute_window_and_a_threshold_of_4() -> None:
    assert DetectorSettings().config().version == (
        "zscore-1(window=30,threshold=4,min_points=15,min_std_ratio=0.01)"
    )


def test_a_baseline_needing_more_points_than_its_window_holds_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PTP_DETECTOR_WINDOW", "10")

    with pytest.raises(ValidationError, match="min_points"):
        DetectorSettings()
