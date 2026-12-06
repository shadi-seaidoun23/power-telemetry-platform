"""HTTP client for `POST /v1/ingest`, authenticated with the Node's token."""

import logging

import httpx2

from ptp_contracts import IngestResult, SampleBatch

log = logging.getLogger(__name__)


class IngestUnavailable(Exception):
    """The batch may succeed later: network error, timeout, 429 or 5xx. Retry it."""


class IngestRejected(Exception):
    """The API refused the batch with a 4xx other than 429. Retrying would not help."""

    def __init__(self, status_code: int, body: str) -> None:
        super().__init__(f"{status_code}: {body}")
        self.status_code = status_code


class IngestClient:
    def __init__(self, http: httpx2.Client, token: str) -> None:
        """`http` must have the API's base URL set (e.g. `http://127.0.0.1:8000`)."""
        self._http = http
        self._headers = {"Authorization": f"Bearer {token}"}

    def send(self, batch: SampleBatch) -> IngestResult:
        """Post one batch. Raises `IngestUnavailable` or `IngestRejected` when it fails."""
        try:
            response = self._http.post(
                "/v1/ingest",
                content=batch.model_dump_json(),
                headers={**self._headers, "Content-Type": "application/json"},
            )
        except httpx2.HTTPError as exc:
            raise IngestUnavailable(f"{type(exc).__name__}: {exc}") from exc
        status = response.status_code
        if status == 429 or status >= 500:
            raise IngestUnavailable(f"{status}: {response.text}")
        if status >= 400:
            raise IngestRejected(status, response.text)
        result = IngestResult.model_validate_json(response.content)
        log.info(
            "batch %s: %d Samples stored%s",
            batch.batch_id,
            result.accepted,
            " (duplicate)" if result.duplicate else "",
        )
        return result
