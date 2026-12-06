"""Schema migrations: numbered SQL files in this package, applied in order, each once."""

from importlib.resources import files

import psycopg

# Any constant shared by every migrating process; serialises concurrent startups.
_LOCK_ID = 0x5054_5001


def migrate(database_url: str) -> list[str]:
    """Apply every migration not yet recorded in `schema_migrations`; return those applied."""
    scripts = sorted(
        (f for f in files(__package__).iterdir() if f.name.endswith(".sql")),
        key=lambda f: f.name,
    )
    applied: list[str] = []
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (_LOCK_ID,))
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                " version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            done = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
            for script in scripts:
                version = script.name.removesuffix(".sql")
                if version in done:
                    continue
                with conn.transaction():
                    conn.execute(script.read_text())
                    conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
                applied.append(version)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (_LOCK_ID,))
    return applied
