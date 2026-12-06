"""Edge programs report what their sender did: batches sent, send failures, drops, spool depth."""

from datetime import UTC, datetime
from uuid import uuid4

import httpx2
from prometheus_client.parser import text_string_to_metric_families

from ptp_contracts import Sample, SampleBatch
from ptp_sender import IngestClient, SenderMetrics, metered


def a_batch(n: int) -> SampleBatch:
    t = datetime(2026, 12, 1, 10, tzinfo=UTC)
    return SampleBatch(
        batch_id=uuid4(), samples=[Sample(time=t, metric="cpu.util_pct", value=1.0)] * n
    )


def api_answering(*statuses: int) -> httpx2.Client:
    answers = iter(statuses)

    def handle(request: httpx2.Request) -> httpx2.Response:
        code = next(answers)
        if code != 200:
            return httpx2.Response(code, json={"detail": "nope"})
        batch = SampleBatch.model_validate_json(request.content)
        return httpx2.Response(
            200,
            json={
                "batch_id": str(batch.batch_id),
                "accepted": len(batch.samples),
                "duplicate": False,
                "committed_at": "2026-12-01T10:00:05Z",
            },
        )

    return httpx2.Client(base_url="http://api", transport=httpx2.MockTransport(handle))


def values(metrics: SenderMetrics) -> dict[str, float]:
    return {
        s.name: s.value
        for family in text_string_to_metric_families(metrics.render().decode())
        for s in family.samples
        if not s.name.endswith("_created")
    }


def test_sent_failed_and_dropped_batches_are_counted() -> None:
    metrics = SenderMetrics()
    send = metered(IngestClient(api_answering(200, 503, 200), "t").send, metrics)

    send(a_batch(3))
    send(a_batch(2))  # fails; with no spool yet (ticket 05) it is dropped
    send(a_batch(4))

    assert values(metrics) == {
        "ptp_sender_batches_sent_total": 2,
        "ptp_sender_samples_sent_total": 7,
        "ptp_sender_send_failures_total": 1,
        "ptp_sender_dropped_batches_total": 1,
        "ptp_sender_dropped_samples_total": 2,
        "ptp_sender_spool_depth_batches": 0,
    }


def test_an_unreachable_api_counts_as_a_send_failure() -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    http = httpx2.Client(base_url="http://api", transport=httpx2.MockTransport(refuse))
    metrics = SenderMetrics()

    metered(IngestClient(http, "t").send, metrics)(a_batch(1))

    assert values(metrics)["ptp_sender_send_failures_total"] == 1
    assert values(metrics)["ptp_sender_dropped_batches_total"] == 1
