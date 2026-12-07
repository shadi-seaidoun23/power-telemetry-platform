"""Retention policies, set at API startup from Settings so they follow the config."""

from datetime import timedelta

import psycopg

from ptp_api.settings import Settings

# Shared with migrations: one process at a time changes the schema or its policies.
_LOCK_ID = 0x5054_5001


def apply_retention(settings: Settings) -> None:
    """Make each table's retention policy match `settings`, replacing any that differs.

    A policy that already matches is left alone: recreating it would make a new job,
    scheduled to run at once, so every API start would run retention again and undo
    any pause or schedule change made to the job.
    """
    drop_after: dict[str, timedelta] = {
        "samples": settings.retention_raw,
        # Process snapshots are raw data too, and Attribution needs the Samples beside them.
        "process_snapshots": settings.retention_raw,
        "samples_1m": settings.retention_1m,
        "samples_1h": settings.retention_1h,
    }
    with psycopg.connect(settings.database_url, autocommit=True) as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_ID,))
        current: dict[str, timedelta] = dict(
            conn.execute(
                "SELECT coalesce(c.view_name, j.hypertable_name),"
                " (j.config->>'drop_after')::interval"
                " FROM timescaledb_information.jobs j"
                " LEFT JOIN timescaledb_information.continuous_aggregates c"
                "   ON c.materialization_hypertable_name = j.hypertable_name"
                " WHERE j.proc_name = 'policy_retention'"
            ).fetchall()
        )
        for relation, keep in drop_after.items():
            if current.get(relation) == keep:
                continue
            conn.execute("SELECT remove_retention_policy(%s, if_exists => true)", (relation,))
            conn.execute("SELECT add_retention_policy(%s, drop_after => %s)", (relation, keep))
