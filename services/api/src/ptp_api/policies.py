"""Retention policies and jobs, set at API startup from Settings so they follow the config."""

from datetime import timedelta

import psycopg

from ptp_api.settings import Settings

# Shared with migrations: one process at a time changes the schema or its policies.
_LOCK_ID = 0x5054_5001

# Procedure from migration 0016: forgets batch IDs once raw retention has dropped their data.
_BATCH_CLEANUP = "ptp_drop_expired_ingest_batches"
_BATCH_CLEANUP_EVERY = timedelta(hours=1)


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
        _schedule_batch_cleanup(conn, settings.retention_raw)


def _schedule_batch_cleanup(conn: psycopg.Connection, drop_after: timedelta) -> None:
    """One cleanup job for batch IDs, driven by the raw retention; left alone if it matches."""
    jobs = conn.execute(
        "SELECT job_id, (config->>'drop_after')::interval FROM timescaledb_information.jobs"
        " WHERE proc_name = %s",
        (_BATCH_CLEANUP,),
    ).fetchall()
    if [keep for _, keep in jobs] == [drop_after]:
        return
    for job_id, _ in jobs:
        conn.execute("SELECT delete_job(%s)", (job_id,))
    conn.execute(
        "SELECT add_job(%s, %s, config => jsonb_build_object('drop_after', %s::interval))",
        (_BATCH_CLEANUP, _BATCH_CLEANUP_EVERY, drop_after),
    )
