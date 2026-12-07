"""Rolling z-score detection over the 1-minute rollups.

For each (Node, metric) series of 1-minute averages, a point's z-score is its distance from
the mean of the series' recent normal points (the baseline), in standard deviations:

- The baseline is the last `window` points that were *not* flagged. Flagged points stay out
  of it, so a long or repeated fault does not raise the baseline and hide itself.
- A point is scored once the baseline holds `min_points`; it is flagged when |z| is at least
  `threshold`. The standard deviation is floored at `min_std_ratio` x |mean|, so a near
  constant metric does not flag changes too small to matter.
- Consecutive flagged buckets merge into one Anomaly over [first bucket, end of last bucket).
  A missing bucket ends it. An Anomaly whose last bucket is the latest one examined is still
  going on (`end` is None).
- A departure that lasts `window` points is the new normal: that Anomaly ends there and the
  baseline restarts from the new level, so a lasting change is not one endless Anomaly.
"""

from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import groupby
from statistics import fmean, pstdev
from uuid import UUID

from psycopg import Connection

ALGORITHM = "zscore-1"
"""Bump when the algorithm changes in a way that changes its results."""

BUCKET = timedelta(minutes=1)
"""Width of one point the detector examines: a bucket of the 1-minute rollup."""


@dataclass(frozen=True)
class DetectorConfig:
    window: int = 30
    """Baseline length, in 1-minute points."""
    threshold: float = 4.0
    """A point is flagged when |z| is at least this."""
    min_points: int = 15
    """Baseline points needed before a point is scored."""
    min_std_ratio: float = 0.01
    """Floor of the standard deviation, as a fraction of |baseline mean|."""
    lookback: timedelta = timedelta(hours=3)
    """How far back each run reads the rollup. Anomalies starting in its first `window`
    minutes (where the baseline is still forming) are left as earlier runs stored them."""
    settle: timedelta = timedelta(minutes=1)
    """A bucket is examined once it ended at least this long ago, so late batches are in."""

    def __post_init__(self) -> None:
        if not 2 <= self.min_points <= self.window:
            raise ValueError("need 2 <= min_points <= window")
        if self.threshold <= 0 or self.min_std_ratio < 0:
            raise ValueError("threshold must be positive and min_std_ratio not negative")
        if self.lookback <= self.window * BUCKET:
            raise ValueError("lookback must be longer than the window")
        if self.settle < timedelta(0):
            raise ValueError("settle must not be negative")

    @property
    def version(self) -> str:
        """Recorded on each Anomaly: the algorithm and every setting that changes its result."""
        return (
            f"{ALGORITHM}(window={self.window},threshold={self.threshold:g},"
            f"min_points={self.min_points},min_std_ratio={self.min_std_ratio:g})"
        )


@dataclass(frozen=True)
class Point:
    bucket: datetime
    value: float


@dataclass
class Found:
    """An Anomaly in one series, before it is stored."""

    start: datetime
    last: datetime
    peak_z: float
    peak_value: float
    baseline_mean: float
    baseline_std: float
    values: list[float] = field(default_factory=list)
    end: datetime | None = None


def find(points: Sequence[Point], config: DetectorConfig, until: datetime) -> list[Found]:
    """The Anomalies in one series of 1-minute points (oldest first, buckets before `until`)."""
    baseline: deque[float] = deque(maxlen=config.window)
    found: list[Found] = []
    current: Found | None = None
    previous: datetime | None = None

    def close() -> None:
        nonlocal current
        if current is not None:
            current.end = current.last + BUCKET
            found.append(current)
            current = None

    for p in points:
        if previous is not None and p.bucket - previous > BUCKET:
            close()
        previous = p.bucket
        if len(baseline) < config.min_points:
            baseline.append(p.value)
            continue
        mean = fmean(baseline)
        std = max(pstdev(baseline, mean), config.min_std_ratio * abs(mean))
        z = 0.0 if std == 0 else (p.value - mean) / std
        if abs(z) < config.threshold:
            close()
            baseline.append(p.value)
            continue
        if current is None:
            current = Found(p.bucket, p.bucket, z, p.value, mean, std)
        else:
            current.last = p.bucket
            if abs(z) > abs(current.peak_z):
                current.peak_z, current.peak_value = z, p.value
        current.values.append(p.value)
        if len(current.values) >= config.window:
            # Lasted a whole window: this level is now the Node's recent behaviour.
            baseline.clear()
            baseline.extend(current.values)
            close()
    if current is not None:
        if current.last + BUCKET < until:
            close()
        else:
            found.append(current)  # still going on: no end yet
    return found


@dataclass(frozen=True)
class RunSummary:
    examined_until: datetime
    """Buckets before this were examined."""
    series: int
    anomalies: int
    """Anomalies found and stored (new or updated) by this run."""
    inserted: int


def run_once(conn: Connection, config: DetectorConfig, now: datetime) -> RunSummary:
    """Examine every (Node, metric) series over the lookback and store what is found.

    Storing is idempotent: an Anomaly is keyed by Node, metric, detector version and start,
    so a run over the same data updates the rows an earlier run stored (an ongoing Anomaly
    gets its end, a later peak) instead of adding new ones.
    """
    until = _floor_minute(now - config.settle)
    since = until - config.lookback
    rows = conn.execute(
        "SELECT node_id, metric_id, bucket, value_avg FROM samples_1m"
        " WHERE bucket >= %s AND bucket < %s ORDER BY node_id, metric_id, bucket",
        (since, until),
    ).fetchall()
    # Where the baseline is still forming, what is found may differ from what earlier runs,
    # which saw more history, stored; leave those to them.
    trusted_from = since + config.window * BUCKET
    found: list[tuple[UUID, int, Found]] = []
    series = 0
    for (node_id, metric_id), group in groupby(rows, key=lambda r: (r[0], r[1])):
        series += 1
        points = [Point(bucket, value) for _, _, bucket, value in group]
        found += [
            (node_id, metric_id, f) for f in find(points, config, until) if f.start >= trusted_from
        ]
    inserted = _store(conn, config.version, found)
    return RunSummary(until, series, len(found), inserted)


def _store(conn: Connection, version: str, found: Iterable[tuple[UUID, int, Found]]) -> int:
    inserted = 0
    with conn.transaction():
        for node_id, metric_id, f in found:
            row = conn.execute(
                "INSERT INTO anomalies (node_id, metric_id, starts_at, ends_at, peak_z,"
                " peak_value, baseline_mean, baseline_std, detector_version)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (node_id, metric_id, detector_version, starts_at) DO UPDATE SET"
                " ends_at = EXCLUDED.ends_at, peak_z = EXCLUDED.peak_z,"
                " peak_value = EXCLUDED.peak_value, baseline_mean = EXCLUDED.baseline_mean,"
                " baseline_std = EXCLUDED.baseline_std, updated_at = now()"
                " RETURNING xmax = 0",
                (
                    node_id,
                    metric_id,
                    f.start,
                    f.end,
                    f.peak_z,
                    f.peak_value,
                    f.baseline_mean,
                    f.baseline_std,
                    version,
                ),
            ).fetchone()
            inserted += bool(row and row[0])
    return inserted


def _floor_minute(t: datetime) -> datetime:
    return t.replace(second=0, microsecond=0)
