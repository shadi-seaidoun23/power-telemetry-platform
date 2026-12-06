"""Register this Node with `POST /v1/nodes/register`, keeping its credentials in a file.

The first start registers a new Node and saves its ID and token. Later starts re-register
with the saved token, which updates the Node's Capabilities and keeps its ID. If the platform
no longer knows the token (its database was reset), the Node registers anew.
"""

import logging
import os
from pathlib import Path

import httpx2

from ptp_contracts import NodeCredentials, NodeRegistration

log = logging.getLogger(__name__)


def register(
    http: httpx2.Client, registration: NodeRegistration, credentials_file: Path
) -> NodeCredentials:
    """Register (or re-register) the Node; raise `httpx2.HTTPStatusError` if refused."""
    saved = _load(credentials_file)
    if saved is not None:
        response = _post(http, registration, saved.token)
        if response.status_code != httpx2.codes.UNAUTHORIZED:
            response.raise_for_status()
            log.info("re-registered Node %s as %r", saved.node_id, registration.name)
            return saved
        log.warning("the platform does not know the saved token; registering a new Node")
    response = _post(http, registration, None)
    response.raise_for_status()
    creds = NodeCredentials.model_validate_json(response.content)
    _save(credentials_file, creds)
    log.info("registered new Node %s as %r", creds.node_id, registration.name)
    return creds


def _post(
    http: httpx2.Client, registration: NodeRegistration, token: str | None
) -> httpx2.Response:
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return http.post("/v1/nodes/register", content=registration.model_dump_json(), headers=headers)


def _load(path: Path) -> NodeCredentials | None:
    try:
        return NodeCredentials.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return None


def _save(path: Path, creds: NodeCredentials) -> None:
    """Write the credentials readable by this user only, replacing any old file atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(creds.model_dump_json())
    tmp.replace(path)
