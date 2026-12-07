"""Anomalies the detector stored, read back for `GET /v1/anomalies`."""

from datetime import datetime
from uuid import UUID

from psycopg import Connection

from ptp_contracts import Anomaly


def overlapping(
    conn: Connection,
    start: datetime,
    end: datetime,
    node_id: UUID | None,
    detector_version: str | None = None,
) -> list[Anomaly]:
    """Anomalies that overlap [start, end), ongoing ones included; oldest start first. Every
    detector version's unless `detector_version` names one."""
    rows = conn.execute(
        "SELECT a.id, a.node_id, m.name, a.starts_at, a.ends_at, a.peak_z, a.peak_value,"
        " a.baseline_mean, a.baseline_std, a.detector_version"
        " FROM anomalies a JOIN metrics m ON m.id = a.metric_id"
        " WHERE a.starts_at < %(end)s AND (a.ends_at IS NULL OR a.ends_at > %(start)s)"
        " AND (%(node)s::uuid IS NULL OR a.node_id = %(node)s::uuid)"
        " AND (%(version)s::text IS NULL OR a.detector_version = %(version)s::text)"
        " ORDER BY a.starts_at, a.node_id, m.name, a.detector_version",
        {"start": start, "end": end, "node": node_id, "version": detector_version},
    ).fetchall()
    return [
        Anomaly(
            id=id_,
            node_id=node,
            metric=metric,
            start=starts_at,
            end=ends_at,
            peak_z=peak_z,
            peak_value=peak_value,
            baseline_mean=mean,
            baseline_std=std,
            detector_version=version,
        )
        for id_, node, metric, starts_at, ends_at, peak_z, peak_value, mean, std, version in rows
    ]
