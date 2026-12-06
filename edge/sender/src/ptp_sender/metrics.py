"""The sender's own Prometheus metrics, so an edge program can report on its delivery.

`metered(send, metrics)` wraps a send function (such as `IngestClient.send`, which returns
None when a batch was not delivered) and counts what happened. `serve()` exposes the
counters over HTTP for Prometheus to scrape.

HOOK FOR TICKET 05 (reliable delivery): today a failed batch is dropped at once, so each
send failure is also a drop and the spool is always empty. When the spool lands:
- set `metrics.spool_depth` to the number of batches held on disk whenever it changes;
- count a send failure on every failed attempt (retries included), but count a drop
  (`dropped_batches`, `dropped_samples`) only when spool overflow discards a batch;
- `metered` then stops treating a failure as a drop (or the spool calls the counters itself).
"""

from collections.abc import Callable

from prometheus_client import CollectorRegistry, Counter, Gauge, generate_latest, start_http_server

from ptp_contracts import IngestResult, SampleBatch


class SenderMetrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        r = self.registry
        self.batches_sent = Counter(
            "ptp_sender_batches_sent", "Batches the API accepted.", registry=r
        )
        self.samples_sent = Counter(
            "ptp_sender_samples_sent", "Samples in batches the API accepted.", registry=r
        )
        self.send_failures = Counter(
            "ptp_sender_send_failures",
            "Send attempts that failed (API unreachable or an error status).",
            registry=r,
        )
        self.dropped_batches = Counter(
            "ptp_sender_dropped_batches", "Batches given up on and lost.", registry=r
        )
        self.dropped_samples = Counter(
            "ptp_sender_dropped_samples", "Samples in batches given up on and lost.", registry=r
        )
        self.spool_depth = Gauge(
            "ptp_sender_spool_depth_batches",
            "Batches waiting in the disk spool (always 0 until the spool exists, ticket 05).",
            registry=r,
        )

    def render(self) -> bytes:
        """The metrics in Prometheus text format."""
        return generate_latest(self.registry)

    def serve(self, port: int, addr: str = "127.0.0.1") -> None:
        """Serve `GET /metrics` on a background thread."""
        start_http_server(port, addr=addr, registry=self.registry)


def metered(
    send: Callable[[SampleBatch], IngestResult | None], metrics: SenderMetrics
) -> Callable[[SampleBatch], IngestResult | None]:
    def send_and_count(batch: SampleBatch) -> IngestResult | None:
        result = send(batch)
        if result is None:
            metrics.send_failures.inc()
            # No spool yet (ticket 05): a failed batch is lost.
            metrics.dropped_batches.inc()
            metrics.dropped_samples.inc(len(batch.samples))
        else:
            metrics.batches_sent.inc()
            metrics.samples_sent.inc(len(batch.samples))
        return result

    return send_and_count
