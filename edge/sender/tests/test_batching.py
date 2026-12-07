"""The sender sends a batch every 5 s or every 500 Samples, whichever comes first."""

from datetime import UTC, datetime, timedelta

from ptp_contracts import ProcessSnapshot, Sample, SampleBatch
from ptp_sender import BatchingSender

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def samples(n: int, metric: str = "cpu.util_pct") -> list[Sample]:
    return [Sample(time=T0 + timedelta(seconds=i), metric=metric, value=float(i)) for i in range(n)]


def make_sender() -> tuple[BatchingSender, list[SampleBatch], FakeClock]:
    sent: list[SampleBatch] = []
    clock = FakeClock()
    return BatchingSender(sent.append, clock=clock), sent, clock


def test_500_samples_are_sent_at_once_without_waiting_for_the_interval() -> None:
    sender, sent, _ = make_sender()

    sender.add(samples(499))
    assert sent == []
    sender.add(samples(1, metric="cpu.package.power_w"))

    assert [len(b.samples) for b in sent] == [500]


def test_more_than_500_samples_at_once_are_split_into_batches_of_at_most_500() -> None:
    sender, sent, _ = make_sender()

    sender.add(samples(1200))

    assert [len(b.samples) for b in sent] == [500, 500]
    sender.flush()
    assert [len(b.samples) for b in sent] == [500, 500, 200]


def test_fewer_samples_are_sent_once_5_seconds_have_passed() -> None:
    sender, sent, clock = make_sender()

    sender.add(samples(4))
    clock.now += 4.9
    sender.add(samples(4))
    assert sent == []
    clock.now += 0.1
    sender.add(samples(4))

    # The batch holds what was buffered during the 5 s; the newest Samples start the next one.
    assert [len(b.samples) for b in sent] == [8]


def test_each_batch_has_its_own_id_and_keeps_sample_order() -> None:
    sender, sent, clock = make_sender()
    first, second = samples(3), samples(2, metric="cpu.temp_c")

    sender.add(first)
    clock.now += 5
    sender.add([])
    sender.add(second)
    sender.flush()

    assert [b.samples for b in sent] == [first, second]
    assert sent[0].batch_id != sent[1].batch_id


def test_flush_with_nothing_buffered_sends_nothing() -> None:
    sender, sent, _ = make_sender()

    sender.flush()

    assert sent == []


def process(second: int, rank: int = 1) -> ProcessSnapshot:
    return ProcessSnapshot(
        time=T0 + timedelta(seconds=second), rank=rank, pid=100, name="make", cpu_pct=50.0
    )


def test_process_snapshots_travel_in_the_same_batch_as_the_samples_of_their_interval() -> None:
    sender, sent, clock = make_sender()

    sender.add(samples(1), processes=[process(0, 1), process(0, 2)])
    clock.now += 5
    sender.add(samples(1), processes=[process(5)])
    sender.flush()

    assert [len(b.processes) for b in sent] == [2, 1]
    assert sent[1].processes == [process(5)]


def test_process_snapshots_without_samples_wait_for_the_next_batch_with_samples() -> None:
    sender, sent, clock = make_sender()

    sender.add([], processes=[process(0)])
    clock.now += 5
    sender.add([])
    assert sent == []
    sender.add(samples(1))
    sender.flush()

    assert [b.processes for b in sent] == [[process(0)]]
