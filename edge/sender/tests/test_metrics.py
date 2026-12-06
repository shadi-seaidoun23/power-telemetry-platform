"""Edge programs export what their sender counted: sent, send failures, drops, spool depth.

Through `build_sender` (the seam an edge program uses) against a fake `POST /v1/ingest`.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx2
from prometheus_client.parser import text_string_to_metric_families

from ptp_contracts import Sample
from ptp_sender import BatchingSender, ReliableSender, SenderConfig, SenderMetrics, build_sender

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)


class FakeApi:
    def __init__(self) -> None:
        self.status: int | None = 200  # None: unreachable

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if self.status is None:
            raise httpx2.ConnectError("connection refused", request=request)
        if self.status != 200:
            return httpx2.Response(self.status, json={"detail": "nope"})
        body = json.loads(request.content)
        return httpx2.Response(
            200,
            json={
                "batch_id": body["batch_id"],
                "accepted": len(body["samples"]),
                "duplicate": False,
                "committed_at": T0.isoformat(),
            },
        )


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


def edge_sender(
    api: FakeApi, clock: Clock, spool: Path, *, spool_max_bytes: int = 1_000_000
) -> tuple[BatchingSender, ReliableSender, SenderMetrics]:
    http = httpx2.Client(base_url="http://api", transport=httpx2.MockTransport(api.handle))
    config = SenderConfig(batch_max_samples=3, spool_dir=spool, spool_max_bytes=spool_max_bytes)
    sender, delivery = build_sender(config, http, "t", clock=clock)
    return sender, delivery, SenderMetrics(delivery)


def send_batch(sender: BatchingSender, clock: Clock) -> None:
    """Three Samples: one full batch, handed to the reliable sender."""
    sender.add(Sample(time=T0, metric=f"m{i}", value=1.0) for i in range(3))
    clock.now += 5


def values(metrics: SenderMetrics) -> dict[str, float]:
    return {
        s.name: s.value
        for family in text_string_to_metric_families(metrics.render().decode())
        for s in family.samples
    }


def test_api_down_raises_failures_and_spool_depth_but_drops_nothing_under_the_cap(
    tmp_path: Path,
) -> None:
    api, clock = FakeApi(), Clock()
    sender, delivery, metrics = edge_sender(api, clock, tmp_path)
    send_batch(sender, clock)

    api.status = None
    for _ in range(4):
        send_batch(sender, clock)
        clock.now += 120  # past any retry delay, so every batch causes an attempt

    down = values(metrics)
    assert down["ptp_sender_batches_sent_total"] == 1
    assert down["ptp_sender_samples_sent_total"] == 3
    assert down["ptp_sender_send_failures_total"] == 4
    assert down["ptp_sender_spool_depth_batches"] == 4
    assert down["ptp_sender_spool_bytes"] == delivery.spool_bytes > 0
    assert down["ptp_sender_dropped_batches_total"] == 0
    assert down["ptp_sender_dropped_samples_total"] == 0
    assert down["ptp_sender_rejected_batches_total"] == 0

    api.status = 200
    delivery.pump()

    up = values(metrics)
    assert up["ptp_sender_batches_sent_total"] == 5
    assert up["ptp_sender_samples_sent_total"] == 15
    assert up["ptp_sender_send_failures_total"] == 4
    assert up["ptp_sender_spool_depth_batches"] == 0
    assert up["ptp_sender_dropped_batches_total"] == 0


def test_drops_are_counted_only_when_the_full_spool_discards_a_batch(tmp_path: Path) -> None:
    api, clock = FakeApi(), Clock()
    api.status = None
    probe, probe_delivery, _ = edge_sender(api, clock, tmp_path / "probe")
    send_batch(probe, clock)
    one_batch = probe_delivery.spool_bytes

    sender, delivery, metrics = edge_sender(
        api, clock, tmp_path / "spool", spool_max_bytes=2 * one_batch + one_batch // 2
    )
    for _ in range(3):
        send_batch(sender, clock)

    v = values(metrics)
    assert v["ptp_sender_spool_depth_batches"] == 2
    assert v["ptp_sender_dropped_batches_total"] == 1
    assert v["ptp_sender_dropped_samples_total"] == 3
    assert v["ptp_sender_send_failures_total"] == delivery.send_failures >= 1


def test_a_refused_batch_is_counted_as_rejected_not_as_a_send_failure(tmp_path: Path) -> None:
    api, clock = FakeApi(), Clock()
    api.status = 422
    sender, _, metrics = edge_sender(api, clock, tmp_path)

    send_batch(sender, clock)

    v = values(metrics)
    assert v["ptp_sender_rejected_batches_total"] == 1
    assert v["ptp_sender_send_failures_total"] == 0
    assert v["ptp_sender_dropped_batches_total"] == 0
    assert v["ptp_sender_spool_depth_batches"] == 0


def test_a_rejected_token_shows_as_stopped_and_is_not_counted_as_rejected(
    tmp_path: Path,
) -> None:
    api, clock = FakeApi(), Clock()
    sender, _, metrics = edge_sender(api, clock, tmp_path)
    send_batch(sender, clock)
    assert values(metrics)["ptp_sender_stopped_token_rejected"] == 0

    api.status = 401
    send_batch(sender, clock)
    send_batch(sender, clock)

    v = values(metrics)
    assert v["ptp_sender_stopped_token_rejected"] == 1
    assert v["ptp_sender_rejected_batches_total"] == 0
    assert v["ptp_sender_send_failures_total"] == 0
    assert v["ptp_sender_spool_depth_batches"] == 2
