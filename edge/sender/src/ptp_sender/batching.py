"""Group Samples into batches: send every `max_interval_s` or `max_samples`, whichever first.

Process snapshots ride along in the next batch sent; they never start one on their own.
"""

import time
from collections.abc import Callable, Iterable
from uuid import uuid4

from ptp_contracts import ProcessSnapshot, Sample, SampleBatch

DEFAULT_MAX_SAMPLES = 500
DEFAULT_MAX_INTERVAL_S = 5.0


class BatchingSender:
    def __init__(
        self,
        send: Callable[[SampleBatch], object],
        *,
        max_samples: int = DEFAULT_MAX_SAMPLES,
        max_interval_s: float = DEFAULT_MAX_INTERVAL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """`send` delivers one batch; `clock` gives seconds from any fixed origin."""
        self._send = send
        self._max_samples = max_samples
        self._max_interval_s = max_interval_s
        self._clock = clock
        self._buffer: list[Sample] = []
        self._processes: list[ProcessSnapshot] = []
        self._last_sent = clock()

    def add(self, samples: Iterable[Sample], processes: Iterable[ProcessSnapshot] = ()) -> None:
        """Buffer Samples (and process snapshots), sending a batch whenever either threshold
        is reached.

        The interval is checked when Samples arrive, before they are buffered, so each
        batch covers one interval. Callers add at least once a second (empty is fine).
        """
        if self._clock() - self._last_sent >= self._max_interval_s:
            self.flush()
        self._processes.extend(processes)
        for sample in samples:
            self._buffer.append(sample)
            if len(self._buffer) >= self._max_samples:
                self.flush()

    def flush(self) -> None:
        """Send whatever is buffered now (call it on shutdown)."""
        self._last_sent = self._clock()
        if not self._buffer:
            return
        batch = SampleBatch(batch_id=uuid4(), samples=self._buffer, processes=self._processes)
        self._buffer = []
        self._processes = []
        self._send(batch)
