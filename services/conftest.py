"""Fixtures shared by the API and MCP server tests: one TimescaleDB and API per session."""

from collections.abc import Callable, Iterator
from datetime import timedelta
from itertools import count

import psycopg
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


@pytest.fixture
def own_timescale() -> Iterator[PostgresContainer]:
    """A TimescaleDB container for one test alone, which that test may stop."""
    with PostgresContainer(TIMESCALE_IMAGE, driver=None) as container:
        yield container


@pytest.fixture(scope="session")
def api_settings(timescale_url: str) -> Settings:
    return Settings(
        database_url=timescale_url,
        ingest_max_samples=100,
        # Lower than the Sample limit, so tests show each limit stands alone.
        ingest_max_processes=40,
        ingest_max_bytes=64_000,
        read_max_points=100,
        # Not the defaults, so tests show retention follows the config.
        retention_raw=timedelta(days=5),
        retention_1m=timedelta(days=30),
        retention_1h=timedelta(days=60),
    )


@pytest.fixture(scope="session")
def api(api_settings: Settings) -> Iterator[TestClient]:
    """The API against the throwaway TimescaleDB; startup runs the migrations."""
    with TestClient(create_app(api_settings)) as client:
        _pause_policies(api_settings)
        yield client


@pytest.fixture
def pause_policies(api_settings: Settings) -> Callable[[], None]:
    """Unschedules policy jobs again, after a test starts the API with other retention."""
    return lambda: _pause_policies(api_settings)


def _pause_policies(settings: Settings) -> None:
    """Policies then run only when a test runs them, so results don't depend on timing."""
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute(
            "SELECT alter_job(job_id, scheduled => false)"
            " FROM timescaledb_information.jobs WHERE job_id >= 1000"
        )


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
