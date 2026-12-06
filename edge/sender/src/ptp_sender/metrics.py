"""The sender's own Prometheus metrics, so an edge program can report on its delivery.

`SenderMetrics(delivery)` exposes the counters of a `ReliableSender` (the second value
`build_sender` returns), read when Prometheus scrapes, so the export is always what the
sender itself counts:
- a send failure is an attempt that failed and will be retried (API unreachable, 429, 5xx);
  the batch stays in the spool, so it is not a drop;
- a dropped batch is one the spool discarded because it was full (or unreadable);
- a rejected batch is one the API refused with another 4xx, counted on its own;
- `ptp_sender_stopped_token_rejected` is 1 once the API answered 401 (the Node's token was
  rejected): the sender has stopped and keeps spooling until the program restarts.
`serve()` exposes them over HTTP.
"""

from collections.abc import Iterable

from prometheus_client import CollectorRegistry, generate_latest, start_http_server
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric
from prometheus_client.registry import Collector

from ptp_sender.reliable import ReliableSender


class _DeliveryCollector(Collector):
    def __init__(self, delivery: ReliableSender) -> None:
        self._delivery = delivery

    def collect(self) -> Iterable[Metric]:
        d = self._delivery
        yield CounterMetricFamily(
            "ptp_sender_batches_sent", "Batches the API accepted.", value=d.delivered_batches
        )
        yield CounterMetricFamily(
            "ptp_sender_samples_sent",
            "Samples in batches the API accepted.",
            value=d.delivered_samples,
        )
        yield CounterMetricFamily(
            "ptp_sender_send_failures",
            "Send attempts that failed and will be retried (API unreachable, 429 or 5xx).",
            value=d.send_failures,
        )
        yield CounterMetricFamily(
            "ptp_sender_rejected_batches",
            "Batches the API refused with a 4xx other than 401 or 429; dropped, not retried.",
            value=d.rejected_batches,
        )
        yield CounterMetricFamily(
            "ptp_sender_dropped_batches",
            "Batches the spool discarded because it was full (or a file was unreadable).",
            value=d.dropped_batches,
        )
        yield CounterMetricFamily(
            "ptp_sender_dropped_samples",
            "Samples in batches the spool discarded because it was full.",
            value=d.dropped_samples,
        )
        yield GaugeMetricFamily(
            "ptp_sender_stopped_token_rejected",
            "1 once the API rejected the Node's token (401): sending stopped until restart.",
            value=int(d.stopped_on_rejected_token),
        )
        yield GaugeMetricFamily(
            "ptp_sender_spool_depth_batches",
            "Batches waiting in the disk spool.",
            value=d.spool_depth,
        )
        yield GaugeMetricFamily(
            "ptp_sender_spool_bytes", "Bytes on disk taken by the spool.", value=d.spool_bytes
        )


class SenderMetrics:
    def __init__(self, delivery: ReliableSender) -> None:
        self.registry = CollectorRegistry()
        self.registry.register(_DeliveryCollector(delivery))

    def render(self) -> bytes:
        """The metrics in Prometheus text format."""
        return generate_latest(self.registry)

    def serve(self, port: int, addr: str = "127.0.0.1") -> None:
        """Serve `GET /metrics` on a background thread."""
        start_http_server(port, addr=addr, registry=self.registry)
