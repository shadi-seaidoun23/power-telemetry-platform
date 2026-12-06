# 06: Downsampling and retention

**What to build:** Long time ranges stay fast and storage stays bounded. Samples roll up into 1-minute and 1-hour continuous aggregates; raw Samples are compressed after 1 day; retention keeps raw 7 days, 1-minute 90 days and 1-hour 1 year. The read API's `resolution` parameter (`raw|1m|1h`) serves the matching table.

**Blocked by:** 02

**Status:** done

- [x] Continuous aggregates hold avg, min, max and count per (Node, metric, bucket)
- [x] Compression policy on raw Samples after 1 day, segmented by Node and metric
- [x] Retention policies match the spec and are set from config
- [x] `GET /v1/nodes/{id}/metrics` honours `resolution`; an invalid value gets 422
- [x] Integration test: ingest Samples over a span, refresh aggregates, and check the 1-minute and 1-hour values through the API
- [x] A short note (README or ADR addendum) explains the retention numbers
- [x] (Added by the lead) One read returns at most a configurable number of points (`PTP_READ_MAX_POINTS`); more gets 422 with a hint to use a coarser `resolution`

## Comments

**2026-12-06, implementer (agent):** All boxes done and verified on `ticket/06-downsampling-retention` (commit 3791241).

What exists:
- Migration `0006_downsampling_and_retention.sql` (named after the ticket so it can't collide with other branches' new migrations; it depends only on 0001). Raw `samples` chunks are now 6 hours (with 7-day chunks nothing would be compressed before being dropped); columnstore after 1 day, `segmentby node_id, metric_id`, `orderby time DESC`. Continuous aggregates `samples_1m` (from `samples`) and `samples_1h` (hierarchical, from `samples_1m`), columns `bucket, node_id, metric_id, value_avg, value_min, value_max, value_sum, sample_count`; real-time (`materialized_only = false`). Refresh policies: 1m every minute over [now-3d, now-1m), 1h every 30 min over [now-7d, now-1h).
- Retention: `ptp_api.policies.apply_retention` runs at startup after migrations and replaces the policies on `samples`, `samples_1m`, `samples_1h` with `PTP_RETENTION_RAW/1M/1H` (defaults P7D/P90D/P365D). Settings refuses raw ≤ 3 days or 1m ≤ 7 days (the refresh windows; otherwise a refresh would empty buckets whose source is gone).
- Read: `resolution=raw|1m|1h` (contracts `Resolution`); rollup points are `RollupPoint {time (bucket start), value (avg), min, max, count}` for buckets starting in [start, end). Unknown resolution → 422. `PTP_READ_MAX_POINTS` (default 10 000) → 422 "More than N points … Use a coarser `resolution` …".
- Note: ADR 0001 "Addendum" explains the numbers; `.env.example` and Compose carry the new variables.

Verification (`make test`): ruff + format clean, `mypy --strict` clean (28 files), **37 passed**. New `test_rollups.py` (Testcontainers TimescaleDB): exact 1m and 1h avg/min/max/count through the API after a refresh; unknown resolution 422; point cap 422 at limit+1, 200 at the limit, 1m still answers; retention with non-default test config (raw 5d, 1m 30d, 1h 60d) after running the retention jobs: raw keeps the 4-day-old Sample only, 1m also the 6-day one, 1h also the 40-day one; compression job compresses a 2-day-old chunk, segmentby is (node_id, metric_id) and the Samples still read back; restarting the API keeps exactly one retention policy per table with the configured values. Test fixtures unschedule policy jobs so tests run them explicitly. No `make up` (per instructions); no containers left behind.

Notes for later tickets:
- Rollup reads use the `metrics` catalog by name like raw reads; if 03 changes how metrics are keyed, update `samples.read_series`.
- Tests that need rollups call `refresh_continuous_aggregate` first (data below the last refresh is not recomputed in real time).
- Open: `ingest_batches` grows without bound (no retention on it yet); MCP `get_metrics` (10) should pass `resolution` through and handle the 422.

