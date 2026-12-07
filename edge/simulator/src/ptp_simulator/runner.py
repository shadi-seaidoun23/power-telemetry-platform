"""Drive a scenario once a second and hand its Samples to the edge sender."""

import contextlib
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

import httpx2

from ptp_contracts import (
    Capabilities,
    NodeCredentials,
    NodeRegistration,
    ProcessSnapshot,
    Sample,
)
from ptp_sender import (
    BatchingSender,
    ReliableSender,
    SenderConfig,
    SenderMetrics,
    build_sender,
    register,
)


class Scenario(Protocol):
    def samples_at(self, time: datetime) -> list[Sample]: ...


@runtime_checkable
class ProcessScenario(Protocol):
    """A scenario that also reports its top processes, called right after `samples_at`."""

    def processes_at(self, time: datetime) -> list[ProcessSnapshot]: ...


class NodeScenario(Scenario, Protocol):
    """A scenario that also says which Capabilities its Simulated node registers."""

    @property
    def capabilities(self) -> Capabilities: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


def run(
    scenario: Scenario,
    sender: BatchingSender,
    *,
    duration_s: float | None = None,
    interval_s: float = 1.0,
    wall: Callable[[], datetime] = _utc_now,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Take Samples (and process snapshots, if the scenario has them) every `interval_s`,
    stamped with this Node's clock, until `duration_s` has passed, or forever when it is None;
    whatever is still buffered is sent at the end."""
    ticks = None if duration_s is None else round(duration_s / interval_s)
    taken = 0
    try:
        while ticks is None or taken < ticks:
            now = wall()
            samples = scenario.samples_at(now)
            processes = scenario.processes_at(now) if isinstance(scenario, ProcessScenario) else []
            sender.add(samples, processes)
            taken += 1
            sleep(interval_s)
    finally:
        sender.flush()


def start(
    http: httpx2.Client,
    scenario: NodeScenario,
    *,
    name: str,
    credentials_file: Path,
    config: SenderConfig,
    duration_s: float | None = None,
    metrics_port: int | None = None,
    wall: Callable[[], datetime] = _utc_now,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[NodeCredentials, ReliableSender]:
    """Start a Simulated node: register it with the scenario's Capabilities, then run it
    until `duration_s` has passed or Ctrl-C.

    With `metrics_port`, the sender's Prometheus metrics are served on 127.0.0.1:PORT.
    Returns the Node's credentials and its sender, whose counters say how delivery went.
    """
    registration = NodeRegistration(name=name, kind="simulated", capabilities=scenario.capabilities)
    creds = register(http, registration, credentials_file)
    sender, delivery = build_sender(config, http, creds.token, clock=clock)
    if metrics_port:
        SenderMetrics(delivery).serve(metrics_port)
    with contextlib.suppress(KeyboardInterrupt):
        run(scenario, sender, duration_s=duration_s, wall=wall, sleep=sleep)
    return creds, delivery
