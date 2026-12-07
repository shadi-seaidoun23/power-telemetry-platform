"""Collector: probes this machine's Sources and sends real Samples to the platform.

Each Source (`source.Source`) is probed once (`probe`: found, or skipped with a reason) and
then read once a second (`read`: Samples, plus process snapshots from psutil). File-based
Sources read under a root folder (default `/sys`). `detect` turns the probes into
Capabilities, `collect` runs the read loop, and `start` does both after registering the Node.
"""

from ptp_collector.collector import Detection, collect, detect
from ptp_collector.runner import DEFAULT_SYS_ROOT, known_sources, start
from ptp_collector.source import Probe, Source, SourceRead

__all__ = [
    "DEFAULT_SYS_ROOT",
    "Detection",
    "Probe",
    "Source",
    "SourceRead",
    "collect",
    "detect",
    "known_sources",
    "start",
]
