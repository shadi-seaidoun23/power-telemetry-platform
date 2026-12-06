"""The latency report reads p50/p99 end-to-end latency and Samples per minute off `/metrics`."""

import pytest

from ptp_api.latency_report import report, summarize

# 100 Samples: 10 within 1 s, 50 more within 5 s, the last 40 within 10 s.
SCRAPE = """\
# HELP ptp_ingest_end_to_end_latency_seconds Sample taken to batch committed.
# TYPE ptp_ingest_end_to_end_latency_seconds histogram
ptp_ingest_end_to_end_latency_seconds_bucket{le="1.0"} 10.0
ptp_ingest_end_to_end_latency_seconds_bucket{le="5.0"} 60.0
ptp_ingest_end_to_end_latency_seconds_bucket{le="10.0"} 100.0
ptp_ingest_end_to_end_latency_seconds_bucket{le="+Inf"} 100.0
ptp_ingest_end_to_end_latency_seconds_count 100.0
ptp_ingest_end_to_end_latency_seconds_sum 480.0
# HELP ptp_ingest_samples_per_minute Samples stored over the last 60 s.
# TYPE ptp_ingest_samples_per_minute gauge
ptp_ingest_samples_per_minute 240.0
"""


def test_quantiles_interpolate_within_the_bucket_like_prometheus() -> None:
    summary = summarize(SCRAPE)

    # p50: the 50th of 100 lies 40/50 of the way through (1, 5] → 1 + 0.8 * 4.
    assert summary.p50_s == pytest.approx(4.2)
    # p99: the 99th lies 39/40 of the way through (5, 10] → 5 + 0.975 * 5.
    assert summary.p99_s == pytest.approx(9.875)
    assert summary.samples == 100
    assert summary.samples_per_minute == 240


def test_report_prints_p50_p99_and_samples_per_minute() -> None:
    text = report(SCRAPE)

    assert "p50 end-to-end latency: 4.200 s" in text
    assert "p99 end-to-end latency: 9.875 s" in text
    assert "Samples per minute: 240" in text


def test_no_samples_yet_is_reported_not_crashed_on() -> None:
    empty = (
        "# TYPE ptp_ingest_end_to_end_latency_seconds histogram\n"
        'ptp_ingest_end_to_end_latency_seconds_bucket{le="1.0"} 0.0\n'
        'ptp_ingest_end_to_end_latency_seconds_bucket{le="+Inf"} 0.0\n'
        "ptp_ingest_end_to_end_latency_seconds_count 0.0\n"
        "ptp_ingest_end_to_end_latency_seconds_sum 0.0\n"
    )

    assert summarize(empty).p50_s is None
    assert report(empty) == "End-to-end latency: no Samples yet\nSamples per minute: 0"
