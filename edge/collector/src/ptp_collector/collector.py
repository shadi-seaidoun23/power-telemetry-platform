"""The Collector: probe every known Source, register what was found, then read once a second.

`detect` turns probes into Capabilities: the metrics of the Sources found, plus the Sources
skipped with their reasons, each also logged so the operator can fix them (e.g. a counter
that needs a udev rule). `collect` reads the found Sources each interval and hands their
Samples and process snapshots to the edge sender. One Source failing never stops the others.
"""

import logging
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from ptp_collector.source import Probe, Source
from ptp_contracts import (
    Capabilities,
    MetricCapability,
    ProcessSnapshot,
    Sample,
    UnavailableSource,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Detection:
    capabilities: Capabilities
    sources: list[Source]
    """The Sources found, in probe order: the ones to read."""


def detect(sources: Sequence[Source]) -> Detection:
    found: list[Source] = []
    metrics: list[MetricCapability] = []
    unavailable: list[UnavailableSource] = []
    owner: dict[str, str] = {}
    for source in sources:
        probe = _probe(source)
        taken = next((m.name for m in probe.metrics if m.name in owner), None)
        if taken is not None:
            probe = Probe.missing(
                source.name, f"its metric {taken} is already reported by {owner[taken]}"
            )
        if probe.reason is not None:
            log.warning("Source %s skipped: %s", source.name, probe.reason)
            unavailable.append(UnavailableSource(source=source.name, reason=probe.reason))
            continue
        log.info("Source %s found: %s", source.name, ", ".join(m.name for m in probe.metrics))
        found.append(source)
        metrics.extend(probe.metrics)
        owner.update((m.name, source.name) for m in probe.metrics)
    return Detection(Capabilities(metrics=metrics, unavailable_sources=unavailable), found)


def _probe(source: Source) -> Probe:
    try:
        return source.probe()
    except Exception as exc:
        return Probe.missing(source.name, f"probe failed: {type(exc).__name__}: {exc}")


class Sender(Protocol):
    """Where Samples go: `ptp_sender.BatchingSender`."""

    def add(self, samples: Iterable[Sample], processes: Iterable[ProcessSnapshot] = ()) -> None: ...

    def flush(self) -> None: ...


def utc_now() -> datetime:
    return datetime.now(UTC)


def collect(
    sources: Sequence[Source],
    sender: Sender,
    *,
    duration_s: float | None = None,
    interval_s: float = 1.0,
    wall: Callable[[], datetime] = utc_now,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Every `interval_s`, read each Source at one instant and add the results to `sender`,
    until `duration_s` has passed (forever when None); what is buffered is sent at the end.

    A Source whose read raises is left out of that tick: logged once when it starts failing
    and once when it recovers, so a broken Source cannot flood the log.
    """
    ticks = None if duration_s is None else round(duration_s / interval_s)
    failing: set[str] = set()
    taken = 0
    next_tick = clock()
    try:
        while ticks is None or taken < ticks:
            now = wall()
            for source in sources:
                try:
                    reading = source.read(now)
                except Exception as exc:
                    if source.name not in failing:
                        failing.add(source.name)
                        log.warning(
                            "Source %s read failed: %s: %s", source.name, type(exc).__name__, exc
                        )
                    continue
                if source.name in failing:
                    failing.discard(source.name)
                    log.info("Source %s reads again", source.name)
                sender.add(reading.samples, reading.processes)
            taken += 1
            next_tick += interval_s
            sleep(max(0.0, next_tick - clock()))
    finally:
        sender.flush()
