"""Print p50/p99 end-to-end latency and Samples per minute from the API's `/metrics`.

    python -m ptp_api.latency_report [--url http://127.0.0.1:8000/metrics]

Quantiles are estimated from histogram buckets the way Prometheus' `histogram_quantile`
does: linear interpolation inside the bucket holding the wanted rank. They cover every
Sample since the API started; for a recent window use Prometheus itself.
"""

import argparse
import math
import urllib.request
from dataclasses import dataclass

from prometheus_client.parser import text_string_to_metric_families

END_TO_END = "ptp_ingest_end_to_end_latency_seconds"
SAMPLES_PER_MINUTE = "ptp_ingest_samples_per_minute"


@dataclass(frozen=True)
class LatencySummary:
    samples: int
    p50_s: float | None
    p99_s: float | None
    samples_per_minute: float


def summarize(metrics_text: str) -> LatencySummary:
    buckets: list[tuple[float, float]] = []
    per_minute = 0.0
    for family in text_string_to_metric_families(metrics_text):
        for s in family.samples:
            if s.name == f"{END_TO_END}_bucket":
                buckets.append((float(s.labels["le"]), s.value))
            elif s.name == SAMPLES_PER_MINUTE:
                per_minute = s.value
    buckets.sort()
    total = buckets[-1][1] if buckets else 0.0
    return LatencySummary(
        samples=int(total),
        p50_s=_quantile(0.5, buckets),
        p99_s=_quantile(0.99, buckets),
        samples_per_minute=per_minute,
    )


def _quantile(q: float, buckets: list[tuple[float, float]]) -> float | None:
    """`buckets` are cumulative (upper bound, count) pairs, sorted, ending with +Inf."""
    if not buckets or buckets[-1][1] == 0:
        return None
    rank = q * buckets[-1][1]
    lower, below = 0.0, 0.0
    for upper, count in buckets:
        if count >= rank:
            if math.isinf(upper):
                return lower  # beyond the last finite bucket: its bound is the best estimate
            return lower + (upper - lower) * (rank - below) / (count - below)
        lower, below = upper, count
    return lower


def report(metrics_text: str) -> str:
    s = summarize(metrics_text)
    if s.p50_s is None or s.p99_s is None:
        latency = "End-to-end latency: no Samples yet"
    else:
        latency = (
            f"p50 end-to-end latency: {s.p50_s:.3f} s\n"
            f"p99 end-to-end latency: {s.p99_s:.3f} s\n"
            f"(over {s.samples} Samples since the API started)"
        )
    return f"{latency}\nSamples per minute: {s.samples_per_minute:.0f}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="p50/p99 end-to-end latency from /metrics.")
    parser.add_argument("--url", default="http://127.0.0.1:8000/metrics")
    args = parser.parse_args(argv)
    with urllib.request.urlopen(args.url, timeout=10) as response:
        print(report(response.read().decode()))


if __name__ == "__main__":
    main()
