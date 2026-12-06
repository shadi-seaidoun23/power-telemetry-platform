"""Edge sender shared by the Collector and Simulated nodes.

`BatchingSender` groups Samples into batches and hands each to `ReliableSender`, which writes it
to the disk `Spool` and sends waiting batches oldest first through `IngestClient`
(`POST /v1/ingest`), retrying with jittered exponential backoff while the API is unavailable.
`SenderMetrics` exposes the `ReliableSender`'s counters (batches sent, send failures, drops,
spool depth) in Prometheus format for the edge program to serve.

`register` registers the Node with its Capabilities, keeping its ID and token in a file.
"""

from ptp_sender.batching import BatchingSender
from ptp_sender.client import IngestClient, IngestRejected, IngestUnavailable
from ptp_sender.config import SenderConfig, build_sender
from ptp_sender.metrics import SenderMetrics
from ptp_sender.registration import register
from ptp_sender.reliable import ReliableSender, RetryPolicy
from ptp_sender.spool import Spool

__all__ = [
    "BatchingSender",
    "IngestClient",
    "IngestRejected",
    "IngestUnavailable",
    "ReliableSender",
    "RetryPolicy",
    "SenderConfig",
    "SenderMetrics",
    "Spool",
    "build_sender",
    "register",
]
