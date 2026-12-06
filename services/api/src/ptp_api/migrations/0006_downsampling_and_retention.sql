-- Rollups and compression for Samples (ticket 06). Retention policies are not here:
-- the API sets them at startup from PTP_RETENTION_* (see ptp_api.policies).
-- Named after its ticket so it cannot collide with migrations added on other branches.

-- Small chunks, so compression and retention act on data close to their age
-- (with the default 7-day chunks, nothing would be compressed before it was dropped).
SELECT set_chunk_time_interval('samples', INTERVAL '6 hours');

-- Compress raw Samples after 1 day, one segment per (Node, metric).
ALTER TABLE samples SET (
    timescaledb.enable_columnstore = true,
    timescaledb.segmentby = 'node_id, metric_id',
    timescaledb.orderby = 'time DESC'
);
CALL add_columnstore_policy('samples', after => INTERVAL '1 day');

-- 1-minute rollup of raw Samples. value_sum is kept so the 1-hour rollup's average is exact.
CREATE MATERIALIZED VIEW samples_1m
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT time_bucket(INTERVAL '1 minute', time) AS bucket,
       node_id,
       metric_id,
       avg(value)   AS value_avg,
       min(value)   AS value_min,
       max(value)   AS value_max,
       sum(value)   AS value_sum,
       count(*)     AS sample_count
FROM samples
GROUP BY bucket, node_id, metric_id
WITH NO DATA;

-- 1-hour rollup, built on the 1-minute one (hierarchical), so it outlives raw Samples.
CREATE MATERIALIZED VIEW samples_1h
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT time_bucket(INTERVAL '1 hour', bucket) AS bucket,
       node_id,
       metric_id,
       sum(value_sum) / sum(sample_count) AS value_avg,
       min(value_min)                     AS value_min,
       max(value_max)                     AS value_max,
       sum(value_sum)                     AS value_sum,
       sum(sample_count)::bigint          AS sample_count
FROM samples_1m
GROUP BY time_bucket(INTERVAL '1 hour', bucket), node_id, metric_id
WITH NO DATA;

-- Refresh windows must end before the source is dropped by retention, or a refresh
-- would empty buckets whose source rows are gone. Settings enforces raw retention
-- > 3 days and 1-minute retention > 7 days.
SELECT add_continuous_aggregate_policy('samples_1m',
    start_offset => INTERVAL '3 days',
    end_offset => INTERVAL '1 minute',
    schedule_interval => INTERVAL '1 minute');
SELECT add_continuous_aggregate_policy('samples_1h',
    start_offset => INTERVAL '7 days',
    end_offset => INTERVAL '1 hour',
    schedule_interval => INTERVAL '30 minutes');
