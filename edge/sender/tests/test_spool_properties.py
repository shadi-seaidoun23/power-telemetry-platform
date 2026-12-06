"""Hypothesis: for any mix of pushes, sends and restarts, the spool keeps order and its cap.

The expectation is stated from the outside: of the batches still owed (pushed, not yet taken
out), the spool holds the newest ones that fit in the cap, oldest first, and drops only older ones.
"""

import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from hypothesis import given, settings
from hypothesis import strategies as st

from ptp_contracts import Sample, SampleBatch
from ptp_sender import Spool

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)
CAP = 4_000


def make_batch(n: int) -> SampleBatch:
    return SampleBatch(
        batch_id=uuid4(),
        samples=[
            Sample(time=T0 + timedelta(seconds=i), metric="mem.used_pct", value=i / 3)
            for i in range(n)
        ],
    )


def size(batch: SampleBatch) -> int:
    return len(batch.model_dump_json().encode())


def contents(spool: Spool) -> list[SampleBatch]:
    """What the spool holds, read through a fresh Spool on the same folder (a restart)."""
    reopened = Spool(spool_dir(spool), max_bytes=CAP)
    out = []
    while (head := reopened.peek()) is not None:
        out.append(head)
        reopened.pop()
    return out


_dirs: dict[int, Path] = {}


def spool_dir(spool: Spool) -> Path:
    return _dirs[id(spool)]


# A batch of 1-40 Samples is ~80-3000 bytes, so several fit under CAP but not all.
ops = st.lists(
    st.one_of(
        st.tuples(st.just("push"), st.integers(min_value=1, max_value=40)),
        st.tuples(st.just("send"), st.just(0)),
        st.tuples(st.just("restart"), st.just(0)),
    ),
    max_size=40,
)


@settings(max_examples=150, deadline=None)
@given(ops)
def test_spool_keeps_the_newest_batches_that_fit_in_order(steps: list[tuple[str, int]]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        spool = Spool(folder, max_bytes=CAP)
        owed: list[SampleBatch] = []  # pushed and not yet sent, oldest first
        sent: list[SampleBatch] = []
        pushed: list[SampleBatch] = []
        dropped_before_restarts = 0

        for op, n in steps:
            if op == "push":
                b = make_batch(n)
                pushed.append(b)
                owed.append(b)
                spool.push(b)
            elif op == "send":
                head = spool.peek()
                if head is not None:
                    sent.append(head)
                    spool.pop()
            else:
                dropped_before_restarts += spool.dropped_batches
                spool = Spool(folder, max_bytes=CAP)

            held = _read_all(folder)
            # Never over the cap, on disk or as reported.
            assert spool.size_bytes == sum(size(b) for b in held) <= CAP
            assert spool.depth == len(held)
            # Sent batches come out in push order.
            assert sent == [b for b in pushed if b in sent]
            # What is held is a suffix of what is owed: only the oldest are ever dropped.
            owed = [b for b in owed if b not in sent]
            assert held == owed[len(owed) - len(held) :]
            # ...and nothing was dropped that would have fitted.
            if len(held) < len(owed):
                older = owed[len(owed) - len(held) - 1]
                assert sum(size(b) for b in held) + size(older) > CAP
            owed = held  # dropped batches are no longer owed
            # Every pushed batch is sent, held or counted as dropped.
            dropped = dropped_before_restarts + spool.dropped_batches
            assert len(pushed) == len(sent) + len(held) + dropped


def _read_all(folder: Path) -> list[SampleBatch]:
    return [SampleBatch.model_validate_json(p.read_bytes()) for p in sorted(folder.glob("*.json"))]


@settings(max_examples=50, deadline=None)
@given(st.lists(st.integers(min_value=1, max_value=200), min_size=1, max_size=20))
def test_the_dropped_counters_add_up_to_what_did_not_survive(sizes: list[int]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        spool = Spool(Path(tmp), max_bytes=CAP)
        batches = [make_batch(n) for n in sizes]
        for b in batches:
            spool.push(b)

        held = _read_all(Path(tmp))
        lost = [b for b in batches if b not in held]
        assert spool.dropped_batches == len(lost)
        assert spool.dropped_samples == sum(len(b.samples) for b in lost)
