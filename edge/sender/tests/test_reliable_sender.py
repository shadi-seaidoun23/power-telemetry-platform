"""The reliable sender against a fake `POST /v1/ingest`: retries, backoff, spooling, draining."""

import json
import logging
import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx2
import pytest

from ptp_contracts import Sample, SampleBatch
from ptp_sender import IngestClient, ReliableSender, RetryPolicy, Spool

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)


def batch(n: int = 4) -> SampleBatch:
    return SampleBatch(
        batch_id=uuid4(),
        samples=[
            Sample(time=T0 + timedelta(seconds=i), metric="cpu.util_pct", value=float(i))
            for i in range(n)
        ],
    )


class FakeApi:
    """Answers like `/v1/ingest` while `status` is 200; otherwise fails as told."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self.status: int | None = 200  # None means the API is unreachable
        self.clock = clock
        self.attempts: list[float] = []
        self.stored: list[UUID] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.attempts.append(self.clock())
        if self.status is None:
            raise httpx2.ConnectError("connection refused", request=request)
        if self.status != 200:
            return httpx2.Response(self.status, json={"detail": "nope"})
        body = json.loads(request.content)
        batch_id = UUID(body["batch_id"])
        duplicate = batch_id in self.stored
        if not duplicate:
            self.stored.append(batch_id)
        return httpx2.Response(
            200,
            json={
                "batch_id": str(batch_id),
                "accepted": 0 if duplicate else len(body["samples"]),
                "duplicate": duplicate,
                "committed_at": T0.isoformat(),
            },
        )


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def api(clock: FakeClock) -> FakeApi:
    return FakeApi(clock)


def make_sender(
    api: FakeApi,
    clock: FakeClock,
    folder: Path,
    *,
    max_bytes: int = 1_000_000,
    retry: RetryPolicy | None = None,
) -> ReliableSender:
    http = httpx2.Client(base_url="http://api", transport=httpx2.MockTransport(api.handle))
    return ReliableSender(
        IngestClient(http, "token"),
        Spool(folder, max_bytes=max_bytes),
        retry=retry or RetryPolicy(base_delay_s=1.0, max_delay_s=60.0),
        clock=clock,
        rng=random.Random(5),
    )


def test_with_the_api_up_each_batch_is_delivered_at_once(
    api: FakeApi, clock: FakeClock, tmp_path: Path
) -> None:
    sender = make_sender(api, clock, tmp_path)
    batches = [batch() for _ in range(3)]

    for b in batches:
        sender.send(b)

    assert api.stored == [b.batch_id for b in batches]
    assert sender.spool_depth == 0
    assert sender.send_failures == 0


def test_while_the_api_is_down_batches_wait_and_then_drain_in_order(
    api: FakeApi, clock: FakeClock, tmp_path: Path
) -> None:
    sender = make_sender(api, clock, tmp_path)
    batches = [batch() for _ in range(6)]
    api.status = None

    for b in batches[:5]:
        sender.send(b)
        clock.now += 5
    assert api.stored == []
    assert sender.spool_depth == 5
    assert sender.send_failures >= 1

    api.status = 200
    clock.now += 60
    sender.send(batches[5])

    assert api.stored == [b.batch_id for b in batches]
    assert sender.spool_depth == 0
    assert sender.spool_bytes == 0


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_429_and_server_errors_are_retried(
    status: int, api: FakeApi, clock: FakeClock, tmp_path: Path
) -> None:
    sender = make_sender(api, clock, tmp_path)
    b = batch()
    api.status = status

    sender.send(b)
    api.status = 200
    clock.now += 2
    sender.pump()

    assert api.stored == [b.batch_id]
    assert sender.rejected_batches == 0


@pytest.mark.parametrize("status", [400, 403, 413, 422])
def test_other_4xx_errors_are_not_retried_and_do_not_block_later_batches(
    status: int, api: FakeApi, clock: FakeClock, tmp_path: Path
) -> None:
    sender = make_sender(api, clock, tmp_path)
    bad, good = batch(), batch()
    api.status = status

    sender.send(bad)
    api.status = 200
    sender.send(good)
    clock.now += 600
    sender.pump()

    assert len(api.attempts) == 2
    assert api.stored == [good.batch_id]
    assert sender.rejected_batches == 1
    assert sender.spool_depth == 0


def test_retries_back_off_exponentially_with_jitter_up_to_a_maximum_delay(
    api: FakeApi, clock: FakeClock, tmp_path: Path
) -> None:
    sender = make_sender(
        api, clock, tmp_path, retry=RetryPolicy(base_delay_s=1.0, max_delay_s=30.0)
    )
    api.status = None
    sender.send(batch())

    step = 0.05
    for _ in range(int(400 / step)):
        clock.now += step
        sender.pump()

    gaps = [b - a for a, b in zip(api.attempts, api.attempts[1:], strict=False)]
    # Nominal delays 1, 2, 4, 8, 16, then 30 s for good; jitter takes each into [half, full].
    nominal = [1.0, 2.0, 4.0, 8.0, 16.0] + [30.0] * (len(gaps) - 5)
    for gap, delay in zip(gaps, nominal, strict=True):
        assert delay / 2 <= gap <= delay + step, (gap, delay)
    assert len({round(g / d, 2) for g, d in zip(gaps, nominal, strict=True)}) > 3  # jittered
    assert sender.send_failures == len(api.attempts)


def test_a_restarted_sender_resends_what_its_predecessor_spooled(
    api: FakeApi, clock: FakeClock, tmp_path: Path
) -> None:
    api.status = None
    first = make_sender(api, clock, tmp_path / "spool")
    batches = [batch() for _ in range(3)]
    for b in batches:
        first.send(b)
    del first

    api.status = 200
    second = make_sender(api, clock, tmp_path / "spool")
    assert second.spool_depth == 3
    second.pump()

    assert api.stored == [b.batch_id for b in batches]


def test_a_long_outage_keeps_the_newest_data_and_counts_what_was_dropped(
    api: FakeApi, clock: FakeClock, tmp_path: Path
) -> None:
    one = len(batch(4).model_dump_json().encode())
    sender = make_sender(api, clock, tmp_path, max_bytes=3 * one)
    batches = [batch(4) for _ in range(8)]
    api.status = None

    for b in batches:
        sender.send(b)
        clock.now += 5
    api.status = 200
    clock.now += 60
    sender.pump()

    assert api.stored == [b.batch_id for b in batches[5:]]
    assert sender.dropped_batches == 5
    assert sender.dropped_samples == 20


def test_a_rejected_token_mid_run_stops_sending_and_keeps_every_batch_spooled(
    api: FakeApi, clock: FakeClock, tmp_path: Path
) -> None:
    sender = make_sender(api, clock, tmp_path)
    delivered, refused, later = batch(), batch(), [batch() for _ in range(3)]
    sender.send(delivered)

    api.status = 401
    sender.send(refused)
    api.status = 200  # even if the API would take them now, a stopped sender does not try
    for b in later:
        clock.now += 600
        sender.send(b)
        sender.pump()

    assert api.stored == [delivered.batch_id]
    assert len(api.attempts) == 2
    assert sender.stopped_on_rejected_token
    assert sender.rejected_batches == 0
    assert sender.spool_depth == 4


def test_a_rejected_token_is_logged_once_not_once_per_batch(
    api: FakeApi, clock: FakeClock, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    sender = make_sender(api, clock, tmp_path)
    api.status = 401

    for _ in range(5):
        sender.send(batch())
        clock.now += 600

    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert "token" in errors[0].getMessage()


def test_a_restart_with_a_valid_token_delivers_every_spooled_batch_once(
    api: FakeApi, clock: FakeClock, tmp_path: Path
) -> None:
    first = make_sender(api, clock, tmp_path / "spool")
    batches = [batch() for _ in range(5)]
    first.send(batches[0])
    api.status = 401
    for b in batches[1:]:
        first.send(b)
        clock.now += 600
    del first

    api.status = 200  # the token was fixed
    second = make_sender(api, clock, tmp_path / "spool")
    second.pump()

    assert api.stored == [b.batch_id for b in batches]
    assert second.spool_depth == 0
    assert not second.stopped_on_rejected_token


def test_while_stopped_new_batches_are_spooled_up_to_the_cap(
    api: FakeApi, clock: FakeClock, tmp_path: Path
) -> None:
    one = len(batch(4).model_dump_json().encode())
    sender = make_sender(api, clock, tmp_path, max_bytes=3 * one)
    batches = [batch(4) for _ in range(5)]
    api.status = 401

    for b in batches:
        sender.send(b)

    assert sender.stopped_on_rejected_token
    assert sender.spool_depth == 3
    assert sender.dropped_batches == 2
    assert len(api.attempts) == 1
