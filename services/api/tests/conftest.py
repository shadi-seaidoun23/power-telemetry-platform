from collections.abc import Iterator
from itertools import count

import pytest
from fastapi.testclient import TestClient
from testcontainers.community.postgres import PostgresContainer

from ptp_api.main import create_app
from ptp_api.settings import Settings
from ptp_contracts import NodeCredentials

# Same image as deploy/docker-compose.yml. Keep the two in step.
TIMESCALE_IMAGE = "timescale/timescaledb:2.32.2-pg18"


@pytest.fixture(scope="session")
def timescale_url() -> Iterator[str]:
    """Connection URL (no driver suffix) of a throwaway TimescaleDB, one per test session."""
    with PostgresContainer(TIMESCALE_IMAGE, driver=None) as container:
        yield container.get_connection_url()


@pytest.fixture(scope="session")
def api_settings(timescale_url: str) -> Settings:
    return Settings(database_url=timescale_url, ingest_max_samples=100, ingest_max_bytes=64_000)


@pytest.fixture(scope="session")
def api(api_settings: Settings) -> Iterator[TestClient]:
    """The API against the throwaway TimescaleDB; startup runs the migrations."""
    with TestClient(create_app(api_settings)) as client:
        yield client


_node_numbers = count(1)


@pytest.fixture
def node(api: TestClient) -> NodeCredentials:
    """A freshly registered Simulated node, so tests don't see each other's Samples."""
    response = api.post(
        "/v1/nodes/register",
        json={
            "name": f"test-node-{next(_node_numbers)}",
            "kind": "simulated",
            "capabilities": {
                "metrics": [
                    {"name": "cpu.package.power_w", "unit": "W", "source": "powercap"},
                    {"name": "cpu.util_pct", "unit": "%", "source": "psutil"},
                ]
            },
        },
    )
    assert response.status_code == 201, response.text
    return NodeCredentials.model_validate(response.json())
