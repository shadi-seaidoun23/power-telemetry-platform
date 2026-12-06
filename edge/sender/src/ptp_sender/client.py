"""HTTP client for `POST /v1/ingest`, authenticated with the Node's token."""

import logging

import httpx2

from ptp_contracts import IngestResult, SampleBatch

log = logging.getLogger(__name__)


class IngestClient:
    def __init__(self, http: httpx2.Client, token: str) -> None:
        """`http` must have the API's base URL set (e.g. `http://127.0.0.1:8000`)."""
        self._http = http
        self._headers = {"Authorization": f"Bearer {token}"}

    def send(self, batch: SampleBatch) -> IngestResult | None:
        """Post one batch. A failed batch is logged and dropped (no retries yet: ticket 05)."""
        try:
            response = self._http.post(
                "/v1/ingest",
                content=batch.model_dump_json(),
                headers={**self._headers, "Content-Type": "application/json"},
            )
            response.raise_for_status()
        except httpx2.HTTPStatusError as exc:
            log.error(
                "batch %s rejected with %s: %s; dropped",
                batch.batch_id,
                exc.response.status_code,
                exc.response.text,
            )
            return None
        except httpx2.HTTPError as exc:
            log.error("batch %s not sent (%s); dropped", batch.batch_id, exc)
            return None
        result = IngestResult.model_validate_json(response.content)
        log.info(
            "batch %s: %d Samples stored%s",
            batch.batch_id,
            result.accepted,
            " (duplicate)" if result.duplicate else "",
        )
        return result
