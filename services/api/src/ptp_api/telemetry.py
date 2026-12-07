"""The API's own Prometheus metrics, served at `GET /metrics`. One registry per app."""

import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

# Seconds. Batches leave the edge every 5 s, so most Samples land 0.5-10 s after being taken:
# that range has a bucket every 0.25 s, so a quantile read off it (interpolated inside one
# bucket) is within 0.25 s. The long tail covers spooled batches drained after an outage.
END_TO_END_FINE_STEP_S = 0.25
END_TO_END_BUCKETS = (
    0.1,
    0.25,
    *(0.5 + END_TO_END_FINE_STEP_S * i for i in range(39)),  # 0.5, 0.75, ... 10.0
    12.5,
    15,
    20,
    30,
    60,
    120,
    300,
    600,
    1800,
    3600,
)
REQUEST_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)

SAMPLES_PER_MINUTE_WINDOW_S = 60.0


class ApiMetrics:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.registry = CollectorRegistry()
        self.ingest_batches = Counter(
            "ptp_ingest_batches",
            "Ingest batches by outcome: stored, duplicate or rejected (4xx/5xx).",
            ["outcome"],
            registry=self.registry,
        )
        self.ingest_samples = Counter(
            "ptp_ingest_samples",
            "Samples stored (duplicates excluded).",
            registry=self.registry,
        )
        self.end_to_end = Histogram(
            "ptp_ingest_end_to_end_latency_seconds",
            "Seconds from when a Sample was taken (Collector time) to when its batch committed.",
            buckets=END_TO_END_BUCKETS,
            registry=self.registry,
        )
        self.clock_skew_batches = Counter(
            "ptp_ingest_clock_skew_batches",
            "Batches with a Sample time far ahead of server time (Collector clock skew).",
            registry=self.registry,
        )
        self.request_latency = Histogram(
            "ptp_http_request_duration_seconds",
            "HTTP request latency by method, route template and status code.",
            ["method", "route", "status"],
            buckets=REQUEST_BUCKETS,
            registry=self.registry,
        )
        self.db_unavailable = Counter(
            "ptp_db_unavailable",
            "Requests answered 503 because the database could not be reached.",
            registry=self.registry,
        )
        samples_per_minute = Gauge(
            "ptp_ingest_samples_per_minute",
            "Samples stored over the last 60 s.",
            registry=self.registry,
        )
        samples_per_minute.set_function(self._samples_last_minute)
        self._clock = clock
        self._recent: deque[tuple[float, int]] = deque()
        self._lock = threading.Lock()

    def stored(self, sample_times: list[datetime], committed_at: datetime) -> None:
        """Record a newly stored batch: its Sample count and each Sample's latency."""
        self.ingest_batches.labels("stored").inc()
        self.ingest_samples.inc(len(sample_times))
        for t in sample_times:
            # A Sample from a clock running ahead would be negative; it counts as instant.
            self.end_to_end.observe(max(0.0, (committed_at - t).total_seconds()))
        with self._lock:
            self._recent.append((self._clock(), len(sample_times)))

    def _samples_last_minute(self) -> float:
        cutoff = self._clock() - SAMPLES_PER_MINUTE_WINDOW_S
        with self._lock:
            while self._recent and self._recent[0][0] < cutoff:
                self._recent.popleft()
            return float(sum(n for _, n in self._recent))
