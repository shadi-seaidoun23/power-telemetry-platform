"""Start the Collector: probe the known Sources, register this Node, then collect."""

import contextlib
import logging
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx2

from ptp_collector.collector import collect, detect, utc_now
from ptp_collector.hwmon import AmdGpuSource, CpuTempSource
from ptp_collector.nvml import NvmlSource, _import_pynvml
from ptp_collector.powercap import PowercapSource
from ptp_collector.psutil_source import PsutilSource
from ptp_collector.source import Source
from ptp_contracts import NodeCredentials, NodeRegistration
from ptp_sender import ReliableSender, SenderConfig, SenderMetrics, build_sender, register

log = logging.getLogger(__name__)

DEFAULT_SYS_ROOT = Path("/sys")


def known_sources(
    sys_root: Path = DEFAULT_SYS_ROOT,
    *,
    clock: Callable[[], float] = time.monotonic,
    nvml_load: Callable[[], Any] = _import_pynvml,
) -> list[Source]:
    """Every Source the Collector knows, the file-based ones reading under `sys_root`."""
    return [
        PsutilSource(),
        PowercapSource(sys_root, clock=clock),
        CpuTempSource(sys_root),
        AmdGpuSource(sys_root),
        NvmlSource(load=nvml_load),
    ]


def start(
    http: httpx2.Client,
    sources: Sequence[Source],
    *,
    name: str,
    credentials_file: Path,
    config: SenderConfig,
    duration_s: float | None = None,
    interval_s: float = 1.0,
    metrics_port: int | None = None,
    wall: Callable[[], datetime] = utc_now,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[NodeCredentials, ReliableSender]:
    """Probe `sources`, register (or re-register) this real Node with what was found, and
    send Samples every `interval_s` until `duration_s` has passed or Ctrl-C.

    With `metrics_port`, the sender's Prometheus metrics are served on 127.0.0.1:PORT.
    Returns the Node's credentials and its sender, whose counters say how delivery went.
    """
    detection = detect(sources)
    if not detection.sources:
        raise RuntimeError("no Source found on this machine; nothing to collect")
    registration = NodeRegistration(name=name, kind="real", capabilities=detection.capabilities)
    creds = register(http, registration, credentials_file)
    sender, delivery = build_sender(config, http, creds.token, clock=clock)
    if metrics_port:
        SenderMetrics(delivery).serve(metrics_port)
    with contextlib.suppress(KeyboardInterrupt):
        collect(
            detection.sources,
            sender,
            duration_s=duration_s,
            interval_s=interval_s,
            wall=wall,
            sleep=sleep,
            clock=clock,
        )
    return creds, delivery
