"""Attribution: an estimate of each process's share of a Node's power over a window.

No Source measures per-process power. Each power Sample is matched to the process snapshot
nearest in time and split across that snapshot's processes by their CPU use (GPU power by
GPU use, where the snapshot has it). See `ATTRIBUTION_METHOD_DESCRIPTION`.
"""

from collections import defaultdict
from datetime import datetime, timedelta
from uuid import UUID

from psycopg import Connection

from ptp_contracts import (
    ATTRIBUTION_METHOD,
    ATTRIBUTION_METHOD_DESCRIPTION,
    Attribution,
    EfficiencyRanking,
    ProcessShare,
    WorkloadEfficiency,
)

CPU_POWER_METRIC = "cpu.package.power_w"
GPU_POWER_PATTERN = r"^gpu\.[0-9]+\.power_w$"

# Power Samples of the window, each with the snapshot instant nearest it (or NULL).
_MATCHED = """
WITH power AS (
    SELECT s.time, s.value, m.name AS metric
    FROM samples s JOIN metrics m ON m.id = s.metric_id
    WHERE s.node_id = %(node)s AND s.time >= %(start)s AND s.time < %(end)s
      AND (m.name = %(cpu_metric)s OR m.name ~ %(gpu_pattern)s)
),
matched AS (
    SELECT p.time, p.value, p.metric, (
        SELECT c.t FROM (
            (SELECT time AS t FROM process_snapshots
             WHERE node_id = %(node)s AND time <= p.time AND time >= p.time - %(age)s
             ORDER BY time DESC LIMIT 1)
            UNION ALL
            (SELECT time FROM process_snapshots
             WHERE node_id = %(node)s AND time > p.time AND time <= p.time + %(age)s
             ORDER BY time LIMIT 1)
        ) c ORDER BY abs(extract(epoch FROM c.t - p.time)), c.t LIMIT 1
    ) AS snap_time
    FROM power p
),
counts AS (SELECT metric, count(*) AS n FROM matched GROUP BY metric),
instants AS (
    SELECT time, sum(cpu_pct) AS cpu_sum, sum(gpu_pct) AS gpu_sum
    FROM process_snapshots
    WHERE node_id = %(node)s AND time >= %(start)s - %(age)s AND time <= %(end)s + %(age)s
    GROUP BY time
),
-- Per Sample, the denominator of its split: GPU power by GPU use where there is any.
split AS (
    SELECT m.*, c.n, i.time IS NOT NULL AS has_snapshot,
        CASE WHEN m.metric <> %(cpu_metric)s AND i.gpu_sum > 0 THEN 'gpu' ELSE 'cpu' END AS by,
        CASE WHEN m.metric <> %(cpu_metric)s AND i.gpu_sum > 0 THEN i.gpu_sum
             ELSE i.cpu_sum END AS total_use
    FROM matched m JOIN counts c USING (metric) LEFT JOIN instants i ON i.time = m.snap_time
)
"""

# Per metric: its average power and the part of it with no snapshot to split it by.
_TOTALS = (
    _MATCHED
    + """
SELECT metric, avg(value),
       sum(CASE WHEN has_snapshot AND total_use > 0 THEN 0 ELSE value END) / max(n)
FROM split GROUP BY metric ORDER BY metric
"""
)

# Per process and metric: its average power, and its average CPU use in cores.
_PER_PROCESS = (
    _MATCHED
    + """
SELECT ps.pid, ps.name, s.metric,
       sum(s.value * CASE WHEN s.by = 'gpu' THEN coalesce(ps.gpu_pct, 0) ELSE ps.cpu_pct END
           / s.total_use) / max(s.n),
       sum(ps.cpu_pct) / 100.0 / max(s.n)
FROM split s
JOIN process_snapshots ps ON ps.node_id = %(node)s AND ps.time = s.snap_time
WHERE s.total_use > 0
GROUP BY ps.pid, ps.name, s.metric
"""
)


def method_description(max_age_s: float) -> str:
    return ATTRIBUTION_METHOD_DESCRIPTION.format(max_age_s=max_age_s)


def attribute(
    conn: Connection, node_id: UUID, start: datetime, end: datetime, max_age_s: float
) -> Attribution:
    """Estimate each process's share of the Node's average power over [start, end)."""
    params = {
        "node": node_id,
        "start": start,
        "end": end,
        "age": timedelta(seconds=max_age_s),
        "cpu_metric": CPU_POWER_METRIC,
        "gpu_pattern": GPU_POWER_PATTERN,
    }
    totals = conn.execute(_TOTALS, params).fetchall()
    metrics = [metric for metric, _, _ in totals]
    power_w = sum(avg for _, avg, _ in totals)
    unattributed_w = sum(rest for _, _, rest in totals)
    # CPU time is counted over one metric's Samples, so each instant counts once.
    cpu_time_metric = CPU_POWER_METRIC if CPU_POWER_METRIC in metrics else min(metrics, default="")

    seconds = (end - start).total_seconds()
    per_process: dict[tuple[int, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
    for pid, name, metric, watts, cores in conn.execute(_PER_PROCESS, params).fetchall():
        entry = per_process[(pid, name)]
        entry[0] += watts
        if metric == cpu_time_metric:
            entry[1] = cores
    processes = [
        ProcessShare(
            pid=pid,
            name=name,
            share=round(watts / power_w, 4) if power_w > 0 else 0.0,
            power_w=round(watts, 3),
            energy_j=round(watts * seconds, 3),
            cpu_seconds=round(cores * seconds, 3),
        )
        for (pid, name), (watts, cores) in per_process.items()
    ]
    processes.sort(key=lambda p: (-p.power_w, p.pid, p.name))
    return Attribution(
        node_id=node_id,
        start=start,
        end=end,
        method=ATTRIBUTION_METHOD,
        method_description=method_description(max_age_s),
        power_metrics=metrics,
        power_w=round(power_w, 3),
        energy_j=round(power_w * seconds, 3),
        unattributed_power_w=round(unattributed_w, 3),
        processes=processes,
    )


def efficiency(
    conn: Connection, start: datetime, end: datetime, max_age_s: float
) -> EfficiencyRanking:
    """Rank workloads (processes grouped by name, across Nodes) by estimated energy per
    CPU-second over [start, end), least efficient first."""
    node_ids = [
        UUID(str(row[0]))
        for row in conn.execute(
            "SELECT DISTINCT node_id FROM process_snapshots WHERE time >= %s AND time < %s",
            (start, end),
        ).fetchall()
    ]
    energy: dict[str, float] = defaultdict(float)
    cpu_seconds: dict[str, float] = defaultdict(float)
    seen_on: dict[str, set[UUID]] = defaultdict(set)
    for node_id in node_ids:
        for p in attribute(conn, node_id, start, end, max_age_s).processes:
            energy[p.name] += p.energy_j
            cpu_seconds[p.name] += p.cpu_seconds
            seen_on[p.name].add(node_id)
    workloads = [
        WorkloadEfficiency(
            name=name,
            energy_j=round(energy[name], 3),
            cpu_seconds=round(cpu_seconds[name], 3),
            joules_per_cpu_second=round(energy[name] / cpu_seconds[name], 3),
            node_ids=sorted(seen_on[name], key=str),
        )
        for name in energy
        if cpu_seconds[name] > 0
    ]
    workloads.sort(key=lambda w: (-w.joules_per_cpu_second, w.name))
    return EfficiencyRanking(start=start, end=end, method=ATTRIBUTION_METHOD, workloads=workloads)
