"""Reading process snapshots: the top processes on a Node around a moment."""

from datetime import datetime, timedelta
from uuid import UUID

from psycopg import Connection

from ptp_contracts import InstantSnapshot, ProcessActivity, ProcessAtInstant, ProcessesAround


def around(conn: Connection, node_id: UUID, at: datetime, window: timedelta) -> ProcessesAround:
    """The snapshots in [at - window, at + window]: the one nearest `at`, and each process's
    activity over all of them, busiest first."""
    start, end = at - window, at + window
    instants = conn.execute(
        "SELECT count(DISTINCT time) FROM process_snapshots"
        " WHERE node_id = %s AND time >= %s AND time <= %s",
        (node_id, start, end),
    ).fetchone()
    snapshot_count = 0 if instants is None else int(instants[0])
    if snapshot_count == 0:
        return ProcessesAround(
            node_id=node_id, at=at, start=start, end=end, snapshot_count=0, nearest=None, top=[]
        )

    nearest_rows = conn.execute(
        "WITH nearest AS ("
        "  SELECT time FROM process_snapshots"
        "  WHERE node_id = %(node)s AND time >= %(start)s AND time <= %(end)s"
        "  ORDER BY abs(extract(epoch FROM time - %(at)s)), time LIMIT 1)"
        " SELECT p.time, p.rank, p.pid, p.name, p.cpu_pct, p.gpu_pct"
        " FROM process_snapshots p JOIN nearest n ON p.time = n.time"
        " WHERE p.node_id = %(node)s ORDER BY p.rank",
        {"node": node_id, "start": start, "end": end, "at": at},
    ).fetchall()
    nearest = InstantSnapshot(
        time=nearest_rows[0][0],
        processes=[
            ProcessAtInstant(rank=r, pid=pid, name=name, cpu_pct=cpu, gpu_pct=gpu)
            for _, r, pid, name, cpu, gpu in nearest_rows
        ],
    )

    top_rows = conn.execute(
        "SELECT pid, name, sum(cpu_pct) / %(n)s, max(cpu_pct),"
        " CASE WHEN count(gpu_pct) > 0 THEN sum(gpu_pct) / %(n)s END, count(*)"
        " FROM process_snapshots"
        " WHERE node_id = %(node)s AND time >= %(start)s AND time <= %(end)s"
        " GROUP BY pid, name ORDER BY 3 DESC, pid",
        {"node": node_id, "start": start, "end": end, "n": snapshot_count},
    ).fetchall()
    top = [
        ProcessActivity(
            pid=pid,
            name=name,
            cpu_pct_avg=round(cpu_avg, 3),
            cpu_pct_max=cpu_max,
            gpu_pct_avg=None if gpu_avg is None else round(gpu_avg, 3),
            seen=seen,
        )
        for pid, name, cpu_avg, cpu_max, gpu_avg, seen in top_rows
    ]
    return ProcessesAround(
        node_id=node_id,
        at=at,
        start=start,
        end=end,
        snapshot_count=snapshot_count,
        nearest=nearest,
        top=top,
    )
