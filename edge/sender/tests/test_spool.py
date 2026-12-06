"""The disk spool: waiting batches, oldest first, capped by size, kept across restarts."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from ptp_contracts import Sample, SampleBatch
from ptp_sender import Spool

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)


def batch(n: int = 3) -> SampleBatch:
    return SampleBatch(
        batch_id=uuid4(),
        samples=[
            Sample(time=T0 + timedelta(seconds=i), metric="cpu.util_pct", value=float(i))
            for i in range(n)
        ],
    )


def drain(spool: Spool) -> list[SampleBatch]:
    out = []
    while (head := spool.peek()) is not None:
        out.append(head)
        spool.pop()
    return out


def test_batches_come_out_oldest_first(tmp_path: Path) -> None:
    spool = Spool(tmp_path, max_bytes=1_000_000)
    batches = [batch() for _ in range(5)]

    for b in batches:
        spool.push(b)

    assert spool.depth == 5
    assert drain(spool) == batches
    assert spool.depth == 0
    assert spool.peek() is None


def test_spooled_batches_survive_a_restart_and_new_ones_queue_behind_them(
    tmp_path: Path,
) -> None:
    before = [batch() for _ in range(3)]
    first = Spool(tmp_path / "spool", max_bytes=1_000_000)
    for b in before:
        first.push(b)
    first.pop()
    del first

    reopened = Spool(tmp_path / "spool", max_bytes=1_000_000)
    after = batch()
    reopened.push(after)

    assert reopened.depth == 3
    assert drain(reopened) == [*before[1:], after]


def test_when_full_the_oldest_batches_are_dropped_and_counted(tmp_path: Path) -> None:
    one = len(batch(10).model_dump_json().encode())
    spool = Spool(tmp_path, max_bytes=3 * one)
    batches = [batch(10) for _ in range(5)]

    for b in batches:
        spool.push(b)

    assert drain(spool) == batches[2:]
    assert spool.dropped_batches == 2
    assert spool.dropped_samples == 20
    assert spool.size_bytes == 0


def test_a_batch_bigger_than_the_whole_spool_is_dropped_on_its_own(tmp_path: Path) -> None:
    spool = Spool(tmp_path, max_bytes=len(batch(10).model_dump_json().encode()))
    small = batch(10)
    spool.push(small)

    spool.push(batch(100))

    assert drain(spool) == [small]
    assert spool.dropped_batches == 1
    assert spool.dropped_samples == 100


def test_size_on_disk_is_reported_and_stays_within_the_cap(tmp_path: Path) -> None:
    spool = Spool(tmp_path, max_bytes=5_000)
    for _ in range(50):
        spool.push(batch(5))

    on_disk = sum(p.stat().st_size for p in tmp_path.iterdir())
    assert spool.size_bytes == on_disk
    assert 0 < on_disk <= 5_000
