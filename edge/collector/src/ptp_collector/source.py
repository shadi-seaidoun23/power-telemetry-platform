"""The one interface every Source shares: `probe` once at startup, then `read` each interval.

A Source is one place the Collector can read hardware data from. `probe` says whether this
machine has it, and if not, why (so the operator can fix it); `read` returns its Samples at
one instant, plus process snapshots for a Source that has them. Sources that read files do so
under a root folder (default `/sys`), so tests and containers can point them elsewhere.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from ptp_contracts import MetricCapability, ProcessSnapshot, Sample


@dataclass(frozen=True)
class Probe:
    """What `Source.probe` found: the metrics it can report, or why it can report none."""

    source: str
    metrics: tuple[MetricCapability, ...] = ()
    reason: str | None = None
    """Why the Source is unavailable; None when it is available."""

    @property
    def available(self) -> bool:
        return self.reason is None

    @classmethod
    def found(cls, source: str, metrics: list[MetricCapability]) -> "Probe":
        if not metrics:
            raise ValueError("an available Source reports at least one metric")
        return cls(source, tuple(metrics))

    @classmethod
    def missing(cls, source: str, reason: str) -> "Probe":
        return cls(source, reason=reason)


@dataclass(frozen=True)
class SourceRead:
    """A Source's Samples at one instant, and the top processes for a Source that has them."""

    samples: list[Sample] = field(default_factory=list)
    processes: list[ProcessSnapshot] = field(default_factory=list)


class Source(Protocol):
    name: str
    """The Source's name in Capabilities, e.g. `powercap`."""

    def probe(self) -> Probe:
        """Look for the Source on this machine; called once, before any `read`."""
        ...

    def read(self, time: datetime) -> SourceRead:
        """The metrics found by `probe`, stamped `time`. A metric that cannot be read this
        time is left out (never sent as a made-up value)."""
        ...
