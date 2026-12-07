"""Storing and reading Samples (narrow schema, ADR-0002)."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from psycopg import Connection, sql

from ptp_api.nodes import hash_token
from ptp_contracts import (
    IngestResult,
    NodeMetricStats,
    Resolution,
    RollupPoint,
    SampleBatch,
    SeriesPoint,
)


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
            "INSERT INTO ingest_batches"
            " (node_id, batch_id, sample_count, process_count, committed_at, newest_time)"
            " VALUES (%s, %s, %s, %s, clock_timestamp(), coalesce(%s, clock_timestamp()))"
            " ON CONFLICT DO NOTHING RETURNING sample_count, process_count, committed_at",
            (
                node_id,
                batch.batch_id,
                len(batch.samples),
                len(batch.processes),
                _newest_time(batch),
            ),
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT sample_count, process_count, committed_at FROM ingest_batches"
                " WHERE node_id = %s AND batch_id = %s",
                (node_id, batch.batch_id),
            ).fetchone()
            assert row is not None
            return IngestResult(
                batch_id=batch.batch_id,
                accepted=row[0],
                processes_accepted=row[1],
                duplicate=True,
                committed_at=row[2],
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
        if batch.processes:
            with conn.cursor().copy(
                "COPY process_snapshots (time, node_id, rank, pid, name, cpu_pct, gpu_pct)"
                " FROM STDIN"
            ) as copy:
                for p in batch.processes:
                    copy.write_row((p.time, node_id, p.rank, p.pid, p.name, p.cpu_pct, p.gpu_pct))
        return IngestResult(
            batch_id=batch.batch_id,
            accepted=row[0],
            processes_accepted=row[1],
            duplicate=False,
            committed_at=row[2],
        )


def _newest_time(batch: SampleBatch) -> datetime | None:
    """Collector time of the batch's newest Sample or process snapshot (None if it has none)."""
    times = [s.time for s in batch.samples] + [p.time for p in batch.processes]
    return max(times, default=None)


def node_exists(conn: Connection, node_id: UUID) -> bool:
    return conn.execute("SELECT 1 FROM nodes WHERE id = %s", (node_id,)).fetchone() is not None


class TooManyPoints(Exception):
    """The series has more points than one response may carry."""


_ROLLUP_VIEWS = {"1m": "samples_1m", "1h": "samples_1h"}


def read_series(
    conn: Connection,
    node_id: UUID,
    metric: str,
    start: datetime,
    end: datetime,
    resolution: Resolution,
    max_points: int,
) -> tuple[str | None, list[SeriesPoint] | list[RollupPoint]]:
    """The metric's unit and its points in [start, end), oldest first.

    Raw points are Samples; rollup points are the buckets that start in [start, end).
    Raises TooManyPoints when there are more than `max_points`.
    """
    unit_row = conn.execute("SELECT unit FROM metrics WHERE name = %s", (metric,)).fetchone()
    unit = None if unit_row is None else unit_row[0]
    params = (node_id, metric, start, end, max_points + 1)
    if resolution == "raw":
        rows = conn.execute(
            "SELECT s.time, s.value FROM samples s JOIN metrics m ON m.id = s.metric_id"
            " WHERE s.node_id = %s AND m.name = %s AND s.time >= %s AND s.time < %s"
            " ORDER BY s.time LIMIT %s",
            params,
        ).fetchall()
        _check_count(rows, max_points)
        return unit, [SeriesPoint(time=t, value=v) for t, v in rows]
    query = sql.SQL(
        "SELECT r.bucket, r.value_avg, r.value_min, r.value_max, r.sample_count"
        " FROM {} r JOIN metrics m ON m.id = r.metric_id"
        " WHERE r.node_id = %s AND m.name = %s AND r.bucket >= %s AND r.bucket < %s"
        " ORDER BY r.bucket LIMIT %s"
    ).format(sql.Identifier(_ROLLUP_VIEWS[resolution]))
    rows = conn.execute(query, params).fetchall()
    _check_count(rows, max_points)
    return unit, [
        RollupPoint(time=t, value=avg, min=lo, max=hi, count=n) for t, avg, lo, hi, n in rows
    ]


def _check_count(rows: Sequence[object], max_points: int) -> None:
    if len(rows) > max_points:
        raise TooManyPoints


def compare(
    conn: Connection, metric: str, start: datetime, end: datetime
) -> tuple[str | None, list[NodeMetricStats]]:
    """The metric's unit and per-Node stats of its raw Samples in [start, end), highest avg
    first. Nodes without Samples of the metric in the window are left out."""
    unit_row = conn.execute("SELECT unit FROM metrics WHERE name = %s", (metric,)).fetchone()
    if unit_row is None:
        return None, []
    rows = conn.execute(
        "SELECT n.id, n.name, avg(s.value),"
        " percentile_cont(0.95) WITHIN GROUP (ORDER BY s.value),"
        " min(s.value), max(s.value), count(*)"
        " FROM samples s JOIN metrics m ON m.id = s.metric_id JOIN nodes n ON n.id = s.node_id"
        " WHERE m.name = %s AND s.time >= %s AND s.time < %s"
        " GROUP BY n.id, n.name ORDER BY avg(s.value) DESC, n.name",
        (metric, start, end),
    ).fetchall()
    return unit_row[0], [
        NodeMetricStats(node_id=i, name=name, avg=avg, p95=p95, min=lo, max=hi, sample_count=count)
        for i, name, avg, p95, lo, hi, count in rows
    ]
