-- Nodes, the metric catalog and the narrow samples hypertable (ADR-0001, ADR-0002).
CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE nodes (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name          text NOT NULL UNIQUE,
    kind          text NOT NULL CHECK (kind IN ('real', 'simulated')),
    -- SHA-256 of the Node's bearer token; the token itself is never stored.
    token_hash    bytea NOT NULL UNIQUE,
    capabilities  jsonb NOT NULL DEFAULT '{}'::jsonb,
    registered_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at  timestamptz
);

-- Metric catalog. unit and source stay NULL until a Node reports its Capabilities.
CREATE TABLE metrics (
    id     integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name   text NOT NULL UNIQUE,
    unit   text,
    source text
);

-- One row per Sample; time is when the Collector took it.
CREATE TABLE samples (
    time      timestamptz NOT NULL,
    node_id   uuid NOT NULL REFERENCES nodes (id),
    metric_id integer NOT NULL REFERENCES metrics (id),
    value     double precision NOT NULL
);
SELECT create_hypertable('samples', by_range('time'), create_default_indexes => false);
CREATE INDEX samples_node_metric_time_idx ON samples (node_id, metric_id, time DESC);

-- Idempotent ingest: one row per stored batch, with the server time it committed.
CREATE TABLE ingest_batches (
    node_id      uuid NOT NULL REFERENCES nodes (id),
    batch_id     uuid NOT NULL,
    sample_count integer NOT NULL,
    committed_at timestamptz NOT NULL,
    PRIMARY KEY (node_id, batch_id)
);
