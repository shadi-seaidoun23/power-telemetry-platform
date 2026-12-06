"""Storing and reading Samples (narrow schema, ADR-0002)."""

from datetime import datetime
from uuid import UUID

from psycopg import Connection

from ptp_api.nodes import hash_token
from ptp_contracts import IngestResult, SampleBatch, SeriesPoint


def authenticate(conn: Connection, token: str) -> UUID | None:
    """The ID of the Node this token belongs to, or None."""
    row = conn.execute(
        "SELECT id FROM nodes WHERE token_hash = %s", (hash_token(token),)
    ).fetchone()
    return None if row is None else UUID(str(row[0]))


def store_batch(conn: Connection, node_id: UUID, batch: SampleBatch) -> IngestResult:
    """Store a batch once: a batch ID this Node already sent is reported, not stored again.

    Either way the Node has been heard from, so its last-seen time moves to now.
    """
    result = _store_once(conn, node_id, batch)
    # Its own short statement, so concurrent batches of one Node don't queue on the Node's row.
    conn.execute(
        "UPDATE nodes SET last_seen_at = greatest(last_seen_at, clock_timestamp()) WHERE id = %s",
        (node_id,),
    )
    return result


def _store_once(conn: Connection, node_id: UUID, batch: SampleBatch) -> IngestResult:
    with conn.transaction():
        # Concurrent copies of one batch wait on this row's key; only the first stores Samples.
        row = conn.execute(
            "INSERT INTO ingest_batches (node_id, batch_id, sample_count, committed_at)"
            " VALUES (%s, %s, %s, clock_timestamp())"
            " ON CONFLICT DO NOTHING RETURNING sample_count, committed_at",
            (node_id, batch.batch_id, len(batch.samples)),
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT sample_count, committed_at FROM ingest_batches"
                " WHERE node_id = %s AND batch_id = %s",
                (node_id, batch.batch_id),
            ).fetchone()
            assert row is not None
            return IngestResult(
                batch_id=batch.batch_id, accepted=row[0], duplicate=True, committed_at=row[1]
            )

        names = sorted({s.metric for s in batch.samples})
        conn.execute(
            "INSERT INTO metrics (name) SELECT unnest(%s::text[]) ON CONFLICT (name) DO NOTHING",
            (names,),
        )
        metric_ids: dict[str, int] = dict(
            conn.execute("SELECT name, id FROM metrics WHERE name = ANY(%s)", (names,)).fetchall()
        )
        with conn.cursor().copy(
            "COPY samples (time, node_id, metric_id, value) FROM STDIN"
        ) as copy:
            for s in batch.samples:
                copy.write_row((s.time, node_id, metric_ids[s.metric], s.value))
        return IngestResult(
            batch_id=batch.batch_id, accepted=row[0], duplicate=False, committed_at=row[1]
        )


def node_exists(conn: Connection, node_id: UUID) -> bool:
    return conn.execute("SELECT 1 FROM nodes WHERE id = %s", (node_id,)).fetchone() is not None


def read_raw(
    conn: Connection, node_id: UUID, metric: str, start: datetime, end: datetime
) -> tuple[str | None, list[SeriesPoint]]:
    """The metric's unit and its Samples in [start, end), oldest first."""
    unit_row = conn.execute("SELECT unit FROM metrics WHERE name = %s", (metric,)).fetchone()
    rows = conn.execute(
        "SELECT s.time, s.value FROM samples s JOIN metrics m ON m.id = s.metric_id"
        " WHERE s.node_id = %s AND m.name = %s AND s.time >= %s AND s.time < %s"
        " ORDER BY s.time",
        (node_id, metric, start, end),
    ).fetchall()
    unit = None if unit_row is None else unit_row[0]
    return unit, [SeriesPoint(time=t, value=v) for t, v in rows]
