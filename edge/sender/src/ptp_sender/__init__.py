"""Edge sender shared by the Collector and Simulated nodes.

`register` registers the Node (keeping its credentials in a file); `BatchingSender` groups
Samples into batches; `IngestClient` posts a batch to `POST /v1/ingest`.
Retries and the disk spool come with reliable delivery (ticket 05): for now a batch that
fails to send is logged and dropped.
"""

from ptp_sender.batching import BatchingSender
from ptp_sender.client import IngestClient
from ptp_sender.registration import register

__all__ = ["BatchingSender", "IngestClient", "register"]
