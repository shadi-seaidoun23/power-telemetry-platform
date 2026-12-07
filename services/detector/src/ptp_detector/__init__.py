"""Anomaly detector: rolling z-scores over the 1-minute rollups, stored as Anomalies.

`run_once` examines every (Node, metric) series once; `python -m ptp_detector` runs it every
minute. `ptp_detector.scoring` scores stored Anomalies against Injected faults.
"""

from ptp_detector.detector import ALGORITHM, DetectorConfig, RunSummary, run_once

__all__ = ["ALGORITHM", "DetectorConfig", "RunSummary", "run_once"]
