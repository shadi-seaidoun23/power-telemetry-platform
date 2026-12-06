import psycopg
import pytest

pytestmark = pytest.mark.integration


def test_pinned_timescale_image_loads_the_timescaledb_extension(timescale_url: str) -> None:
    with psycopg.connect(timescale_url, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
        row = conn.execute(
            "SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'"
        ).fetchone()
        server_version = conn.info.server_version

    assert row == ("2.32.2",)
    assert server_version // 10000 == 18
