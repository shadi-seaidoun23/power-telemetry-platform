-- Process snapshots: each Node's top processes per interval, sent in ingest batches (ticket 07).
-- Named after the ticket so it can't collide with other branches' migrations; depends on 0001.
CREATE TABLE process_snapshots (
    time    timestamptz NOT NULL,
    node_id uuid NOT NULL REFERENCES nodes (id),
    rank    smallint NOT NULL CHECK (rank >= 1),
    pid     integer NOT NULL,
    name    text NOT NULL,
    -- Percent of one core (psutil semantics), so it can exceed 100.
    cpu_pct double precision NOT NULL CHECK (cpu_pct >= 0),
    gpu_pct double precision CHECK (gpu_pct >= 0)
);
-- Same chunk length as raw samples (0006); retention follows PTP_RETENTION_RAW (policies.py).
SELECT create_hypertable(
    'process_snapshots', by_range('time', INTERVAL '6 hours'), create_default_indexes => false
);
CREATE INDEX process_snapshots_node_time_idx ON process_snapshots (node_id, time DESC);

-- How many process snapshots each batch stored, reported again for a duplicate batch.
ALTER TABLE ingest_batches ADD COLUMN process_count integer NOT NULL DEFAULT 0;
