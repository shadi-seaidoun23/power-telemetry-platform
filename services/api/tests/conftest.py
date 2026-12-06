from collections.abc import Iterator

import pytest
from testcontainers.community.postgres import PostgresContainer

# Same image as deploy/docker-compose.yml. Keep the two in step.
TIMESCALE_IMAGE = "timescale/timescaledb:2.32.2-pg18"


@pytest.fixture(scope="session")
def timescale_url() -> Iterator[str]:
    """Connection URL (no driver suffix) of a throwaway TimescaleDB, one per test session."""
    with PostgresContainer(TIMESCALE_IMAGE, driver=None) as container:
        yield container.get_connection_url()
