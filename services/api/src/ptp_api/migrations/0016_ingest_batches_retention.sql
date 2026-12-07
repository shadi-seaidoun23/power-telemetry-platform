-- Batch idempotency records expire with the raw data they de-duplicate (ticket 16).
-- Named after the ticket so it can't collide with other branches' migrations; depends on 0007.

-- Collector time of the newest Sample or process snapshot in the batch: the batch can only be
-- forgotten once retention has dropped that, so a resend can never store it twice. Earlier
-- rows get their commit time (Samples were stamped before their batch committed).
ALTER TABLE ingest_batches ADD COLUMN newest_time timestamptz;
UPDATE ingest_batches SET newest_time = committed_at;
ALTER TABLE ingest_batches ALTER COLUMN newest_time SET NOT NULL;

-- Run as a TimescaleDB job; config {"drop_after": <PTP_RETENTION_RAW>} is set by the API
-- at startup (ptp_api.policies), like the retention policies. A batch is forgotten once its
-- newest data is past that age *and* older than every chunk still kept: retention drops
-- whole 6-hour chunks, so data a little past the age may still be stored.
CREATE PROCEDURE ptp_drop_expired_ingest_batches(job_id integer, config jsonb)
LANGUAGE sql AS $$
    DELETE FROM ingest_batches
    WHERE newest_time < now() - (config->>'drop_after')::interval
      AND newest_time < coalesce(
          (SELECT min(range_start) FROM timescaledb_information.chunks
           WHERE hypertable_schema = 'public'
             AND hypertable_name IN ('samples', 'process_snapshots')),
          'infinity');
$$;
