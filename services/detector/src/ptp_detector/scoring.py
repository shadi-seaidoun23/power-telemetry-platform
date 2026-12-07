"""Score Anomalies against the Injected faults Simulated nodes played (their ground truth).

Matching is by Node and time overlap: an Anomaly on a faulty Node that overlaps a fault's
[start, end) detects that fault, on any metric (a fault moves several metrics). Per scenario:

- **recall**: faults detected / faults scored.
- **precision**: Anomalies that overlap a fault / Anomalies scored. Every Anomaly on a
  fault-free Node (`idle`, `steady-load`) is a false positive.
- **median detection delay**: over detected faults, from the fault's start to the end of the
  first flagged 1-minute bucket, the earliest the detector can see it. The running job adds
  up to `settle` plus one run interval to that.

`offline` faults are not scored, nor are Anomalies that overlap them: an offline Node sends
nothing (it shows up as a stale Node, not an Anomaly), and no metric departs from normal.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from statistics import median
from uuid import UUID

from ptp_contracts import Anomaly
from ptp_detector.detector import BUCKET
from ptp_simulator import GroundTruth, InjectedFault

UNSCORED_KINDS = frozenset({"offline"})
"""Fault kinds with no metric to detect."""


@dataclass(frozen=True)
class ScenarioScore:
    scenario: str
    nodes: int
    faults: int
    """Faults scored (offline ones are not)."""
    unscored_faults: int
    detected: int
    anomalies: int
    """Anomalies scored: on this scenario's Nodes, except those overlapping an offline fault."""
    false_positives: int
    median_delay: timedelta | None

    @property
    def recall(self) -> float | None:
        return self.detected / self.faults if self.faults else None

    @property
    def precision(self) -> float | None:
        if not self.anomalies:
            return None
        return (self.anomalies - self.false_positives) / self.anomalies


def score(truth: GroundTruth, anomalies: Sequence[Anomaly]) -> list[ScenarioScore]:
    """One score per scenario played, in the order the ground truth first lists them, then
    one for the whole fleet (scenario `all`)."""
    scenarios = list(dict.fromkeys(n.scenario for n in truth.nodes))
    groups = [(s, {n.node_id for n in truth.nodes if n.scenario == s}) for s in scenarios]
    groups.append(("all", {n.node_id for n in truth.nodes}))
    return [_score(name, node_ids, truth, anomalies) for name, node_ids in groups]


def _score(
    name: str, node_ids: set[UUID], truth: GroundTruth, anomalies: Sequence[Anomaly]
) -> ScenarioScore:
    faults = [f for f in truth.faults if f.node_id in node_ids]
    scored = [f for f in faults if f.kind not in UNSCORED_KINDS]
    unscored = [f for f in faults if f.kind in UNSCORED_KINDS]
    mine = [
        a for a in anomalies if a.node_id in node_ids and not any(_overlaps(a, f) for f in unscored)
    ]
    delays = [d for f in scored if (d := _delay(f, mine)) is not None]
    return ScenarioScore(
        scenario=name,
        nodes=len(node_ids),
        faults=len(scored),
        unscored_faults=len(unscored),
        detected=len(delays),
        anomalies=len(mine),
        false_positives=sum(not any(_overlaps(a, f) for f in scored) for a in mine),
        median_delay=timedelta(seconds=median(d.total_seconds() for d in delays))
        if delays
        else None,
    )


def _overlaps(a: Anomaly, f: InjectedFault) -> bool:
    return a.node_id == f.node_id and a.start < f.end and (a.end is None or a.end > f.start)


def _delay(f: InjectedFault, anomalies: Sequence[Anomaly]) -> timedelta | None:
    """None when no Anomaly overlaps the fault."""
    starts = [a.start for a in anomalies if _overlaps(a, f)]
    return min(starts) + BUCKET - f.start if starts else None


def report(scores: Sequence[ScenarioScore]) -> str:
    """A plain-text table, one row per scenario, with notes on what is not scored."""
    header = (
        "scenario",
        "nodes",
        "faults",
        "detected",
        "anomalies",
        "false+",
        "precision",
        "recall",
        "median_delay",
    )
    rows = [header] + [
        (
            s.scenario,
            str(s.nodes),
            str(s.faults),
            str(s.detected),
            str(s.anomalies),
            str(s.false_positives),
            _ratio(s.precision),
            _ratio(s.recall),
            _duration(s.median_delay),
        )
        for s in scores
    ]
    widths = [max(len(r[i]) for r in rows) for i in range(len(header))]
    lines = ["  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip() for r in rows]
    unscored = scores[-1].unscored_faults if scores else 0  # the `all` row
    if unscored:
        lines.append(
            f"Not scored: {unscored} offline faults (and Anomalies during them). An offline"
            " Node shows up as a stale Node, not an Anomaly; no metric departs from normal."
        )
    lines.append(
        "precision = Anomalies overlapping a fault / Anomalies (on fault-free Nodes, all are"
        " false+); recall = faults detected / faults; delay = fault start to the end of the"
        " first flagged minute."
    )
    return "\n".join(lines)


def _ratio(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def _duration(value: timedelta | None) -> str:
    if value is None:
        return "n/a"
    seconds = round(value.total_seconds())
    return f"{seconds}s" if seconds < 60 else f"{seconds // 60}m{seconds % 60:02d}s"
