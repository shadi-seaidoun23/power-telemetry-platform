"""Sender settings shared by every edge program, read from `PTP_*` environment variables."""

import hashlib
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import httpx2

from ptp_sender.batching import DEFAULT_MAX_INTERVAL_S, DEFAULT_MAX_SAMPLES, BatchingSender
from ptp_sender.client import IngestClient
from ptp_sender.reliable import ReliableSender, RetryPolicy
from ptp_sender.spool import Spool

DEFAULT_SPOOL_MAX_BYTES = 64 * 1024 * 1024


def _default_spool_root() -> Path:
    return Path.home() / ".local" / "state" / "ptp" / "spool"


@dataclass(frozen=True)
class SenderConfig:
    batch_max_samples: int = DEFAULT_MAX_SAMPLES
    batch_interval_s: float = DEFAULT_MAX_INTERVAL_S
    spool_dir: Path | None = None
    """Where this Node's spool lives; when None, a folder per token under `spool_root`."""
    spool_root: Path = field(default_factory=_default_spool_root)
    spool_max_bytes: int = DEFAULT_SPOOL_MAX_BYTES
    retry_base_delay_s: float = 1.0
    retry_max_delay_s: float = 60.0

    def __post_init__(self) -> None:
        for name in ("batch_max_samples", "batch_interval_s", "spool_max_bytes"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if not 0 < self.retry_base_delay_s <= self.retry_max_delay_s:
            raise ValueError("need 0 < retry_base_delay_s <= retry_max_delay_s")

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> "SenderConfig":
        def get(name: str) -> str | None:
            return environ.get(f"PTP_{name}") or None

        values: dict[str, object] = {}
        for key, var, kind in (
            ("batch_max_samples", "BATCH_MAX_SAMPLES", int),
            ("batch_interval_s", "BATCH_INTERVAL_S", float),
            ("spool_dir", "SPOOL_DIR", Path),
            ("spool_max_bytes", "SPOOL_MAX_BYTES", int),
            ("retry_base_delay_s", "RETRY_BASE_DELAY_S", float),
            ("retry_max_delay_s", "RETRY_MAX_DELAY_S", float),
        ):
            raw = get(var)
            if raw is not None:
                values[key] = kind(raw)
        return cls(**values)  # type: ignore[arg-type]

    def spool_dir_for(self, token: str) -> Path:
        """This Node's spool folder; named by a hash, so the token is never written to disk."""
        if self.spool_dir is not None:
            return self.spool_dir
        return self.spool_root / hashlib.sha256(token.encode()).hexdigest()[:16]


def build_sender(
    config: SenderConfig,
    http: httpx2.Client,
    token: str,
    *,
    clock: Callable[[], float] = time.monotonic,
    client: IngestClient | None = None,
) -> tuple[BatchingSender, ReliableSender]:
    """The sender an edge program uses: add Samples to the first; read counters from the second.

    `clock` (seconds from any fixed origin) times both the batch interval and retry delays.
    `client` replaces the default `IngestClient(http, token)` (Simulated nodes use it to play
    a network outage).
    """
    reliable = ReliableSender(
        client or IngestClient(http, token),
        Spool(config.spool_dir_for(token), max_bytes=config.spool_max_bytes),
        retry=RetryPolicy(config.retry_base_delay_s, config.retry_max_delay_s),
        clock=clock,
    )
    batching = BatchingSender(
        reliable.send,
        max_samples=config.batch_max_samples,
        max_interval_s=config.batch_interval_s,
        clock=clock,
    )
    return batching, reliable
