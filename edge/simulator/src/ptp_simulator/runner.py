"""Drive a scenario once a second and hand its Samples to the edge sender."""

import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import httpx2

from ptp_contracts import Capabilities, NodeCredentials, NodeRegistration, Sample
from ptp_sender import BatchingSender, IngestClient, register


class Scenario(Protocol):
    @property
    def capabilities(self) -> Capabilities: ...

    def samples_at(self, time: datetime) -> list[Sample]: ...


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
    """Take Samples every `interval_s` (stamped with this Node's clock) until `duration_s`
    has passed, or forever when it is None; whatever is still buffered is sent at the end."""
    ticks = None if duration_s is None else round(duration_s / interval_s)
    taken = 0
    try:
        while ticks is None or taken < ticks:
            sender.add(scenario.samples_at(wall()))
            taken += 1
            sleep(interval_s)
    finally:
        sender.flush()


def start(
    http: httpx2.Client,
    scenario: Scenario,
    *,
    name: str,
    credentials_file: Path,
    duration_s: float | None = None,
    wall: Callable[[], datetime] = _utc_now,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> NodeCredentials:
    """Start a Simulated node: register it with the scenario's Capabilities, then run."""
    registration = NodeRegistration(name=name, kind="simulated", capabilities=scenario.capabilities)
    creds = register(http, registration, credentials_file)
    sender = BatchingSender(IngestClient(http, creds.token).send, clock=clock)
    run(scenario, sender, duration_s=duration_s, wall=wall, sleep=sleep)
    return creds
