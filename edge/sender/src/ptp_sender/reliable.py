"""Deliver batches through API outages: spool first, send oldest first, back off on failure.

Every batch is written to the disk spool before it is sent and removed once the API has
answered for it, so batches are delivered in order and a crash or restart loses nothing that
fitted in the spool. A batch that may succeed later (network error, timeout, 429, 5xx) stays at
the head of the spool and the next attempt waits an exponentially growing, jittered delay. A
4xx other than 429 means the API will never take that batch: it is dropped and counted. A batch
resent after its response was lost keeps its ID, so idempotent ingest stores it once.

A 401 means the Node's token was rejected, not the batch: the sender logs it once and stops
sending until the program restarts, keeping that batch and every later one in the spool (up to
its cap), so a restart with a valid token delivers them all.
"""

import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass

from ptp_contracts import SampleBatch
from ptp_sender.client import IngestClient, IngestRejected, IngestUnavailable
from ptp_sender.spool import Spool

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetryPolicy:
    """Delay before retry n (1, 2, ...) is min(max, base * 2**(n-1)), times a random 0.5-1.0."""

    base_delay_s: float = 1.0
    max_delay_s: float = 60.0

    def delay(self, attempt: int, rng: random.Random) -> float:
        nominal = min(self.max_delay_s, self.base_delay_s * 2.0 ** min(attempt - 1, 62))
        return nominal * rng.uniform(0.5, 1.0)


class ReliableSender:
    """Pass `send` to `BatchingSender`. The counters are read-only, for logs and metrics."""

    def __init__(
        self,
        client: IngestClient,
        spool: Spool,
        *,
        retry: RetryPolicy | None = None,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ) -> None:
        self._client = client
        self._spool = spool
        self._retry = retry or RetryPolicy()
        self._clock = clock
        self._rng = rng or random.Random()
        self._failures_in_a_row = 0
        self._next_attempt = clock()
        self._send_failures = 0
        self._rejected_batches = 0
        self._delivered_batches = 0
        self._delivered_samples = 0
        self._stopped_on_rejected_token = False

    def send(self, batch: SampleBatch) -> None:
        """Queue a batch behind any waiting ones and send what is due."""
        self._spool.push(batch)
        self.pump()

    def pump(self) -> None:
        """Send waiting batches, oldest first, unless a retry delay is still running.

        Does nothing once the API has rejected the Node's token.
        """
        if self._stopped_on_rejected_token or self._clock() < self._next_attempt:
            return
        while (head := self._spool.peek()) is not None:
            try:
                self._client.send(head)
            except IngestUnavailable as exc:
                self._failures_in_a_row += 1
                self._send_failures += 1
                wait = self._retry.delay(self._failures_in_a_row, self._rng)
                self._next_attempt = self._clock() + wait
                log.warning(
                    "batch %s not sent (%s); %d waiting, retry in %.1f s",
                    head.batch_id,
                    exc,
                    self._spool.depth,
                    wait,
                )
                return
            except IngestRejected as exc:
                if exc.status_code == 401:
                    self._stopped_on_rejected_token = True
                    log.error(
                        "the API rejected this Node's token (%s); sending stopped, %d batches "
                        "kept in the spool. Fix the token and restart to deliver them.",
                        exc,
                        self._spool.depth,
                    )
                    return
                self._rejected_batches += 1
                log.error("batch %s rejected (%s); dropped", head.batch_id, exc)
            else:
                self._delivered_batches += 1
                self._delivered_samples += len(head.samples)
            self._failures_in_a_row = 0
            self._spool.pop()

    @property
    def stopped_on_rejected_token(self) -> bool:
        """True once the API answered 401: nothing more is sent until the program restarts."""
        return self._stopped_on_rejected_token

    @property
    def spool_depth(self) -> int:
        """Batches waiting in the spool."""
        return self._spool.depth

    @property
    def spool_bytes(self) -> int:
        return self._spool.size_bytes

    @property
    def dropped_batches(self) -> int:
        """Batches dropped because the spool was full (since this process started)."""
        return self._spool.dropped_batches

    @property
    def dropped_samples(self) -> int:
        return self._spool.dropped_samples

    @property
    def send_failures(self) -> int:
        """Attempts that failed and will be retried."""
        return self._send_failures

    @property
    def rejected_batches(self) -> int:
        """Batches the API refused with a 4xx other than 401 or 429; dropped, not retried."""
        return self._rejected_batches

    @property
    def delivered_batches(self) -> int:
        return self._delivered_batches

    @property
    def delivered_samples(self) -> int:
        """Samples in delivered batches."""
        return self._delivered_samples
