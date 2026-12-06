"""Disk spool: batches waiting to be sent, oldest first, capped by total size.

One file per batch, `<sequence>.json` (zero-padded, so names sort in arrival order) holding the
`SampleBatch` JSON, batch ID included, so a resend after a restart is still idempotent. Files are
written to a temporary name and renamed into place, so a crash never leaves half a batch. When a
new batch would take the spool over `max_bytes`, the oldest batches are deleted and counted.
"""

import logging
import os
from pathlib import Path

from pydantic import ValidationError

from ptp_contracts import SampleBatch

log = logging.getLogger(__name__)

_SUFFIX = ".json"


class Spool:
    def __init__(self, directory: Path | str, *, max_bytes: int) -> None:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        self._dir = Path(directory)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._max_bytes = max_bytes
        for leftover in self._dir.glob("*.tmp"):
            leftover.unlink()
        self._files = sorted(self._dir.glob(f"*{_SUFFIX}"))
        self._sizes = {p: p.stat().st_size for p in self._files}
        self._total = sum(self._sizes.values())
        self._next_seq = int(self._files[-1].stem) + 1 if self._files else 0
        self.dropped_batches = 0
        self.dropped_samples = 0

    @property
    def depth(self) -> int:
        """Batches waiting."""
        return len(self._files)

    @property
    def size_bytes(self) -> int:
        """Bytes on disk taken by waiting batches."""
        return self._total

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    def push(self, batch: SampleBatch) -> None:
        """Add a batch at the tail, dropping the oldest batches if it would not fit."""
        data = batch.model_dump_json().encode()
        if len(data) > self._max_bytes:
            self._count_dropped(len(batch.samples))
            log.warning("batch %s is larger than the whole spool; dropped", batch.batch_id)
            return
        while self.size_bytes + len(data) > self._max_bytes:
            self._drop_oldest()
        path = self._dir / f"{self._next_seq:020d}{_SUFFIX}"
        self._next_seq += 1
        tmp = path.with_suffix(".tmp")
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
        self._files.append(path)
        self._sizes[path] = len(data)
        self._total += len(data)

    def peek(self) -> SampleBatch | None:
        """The oldest batch, left in place until `pop`; None when empty."""
        while self._files:
            head = self._files[0]
            try:
                return SampleBatch.model_validate_json(head.read_bytes())
            except (OSError, ValidationError) as exc:
                log.error("spool file %s unreadable (%s); dropped", head.name, exc)
                self._remove_head()
                self.dropped_batches += 1
        return None

    def pop(self) -> None:
        """Remove the oldest batch (after it was delivered or rejected)."""
        if self._files:
            self._remove_head()

    def _drop_oldest(self) -> None:
        head = self.peek()
        if head is None:
            return
        self._remove_head()
        self._count_dropped(len(head.samples))
        log.warning("spool full: oldest batch %s dropped", head.batch_id)

    def _count_dropped(self, samples: int) -> None:
        self.dropped_batches += 1
        self.dropped_samples += samples

    def _remove_head(self) -> None:
        head = self._files.pop(0)
        self._total -= self._sizes.pop(head)
        head.unlink(missing_ok=True)
