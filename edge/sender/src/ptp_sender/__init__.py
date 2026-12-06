"""Edge sender shared by the Collector and Simulated nodes.

`BatchingSender` groups Samples into batches; `IngestClient` posts a batch to `POST /v1/ingest`.
Retries and the disk spool come with reliable delivery (ticket 05): for now a batch that
fails to send is logged and dropped. `SenderMetrics` and `metered` count what the sender did
(batches sent, send failures, drops, spool depth) for the edge program to expose.
"""

from ptp_sender.batching import BatchingSender
from ptp_sender.client import IngestClient
from ptp_sender.metrics import SenderMetrics, metered

__all__ = ["BatchingSender", "IngestClient", "SenderMetrics", "metered"]
