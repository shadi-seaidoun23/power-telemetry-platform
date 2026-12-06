# TimescaleDB for Sample storage

Samples go in TimescaleDB (pinned `timescale/timescaledb:2.32.2-pg18`), not plain Postgres with hand-managed partitions, InfluxDB, VictoriaMetrics or ClickHouse. It keeps full SQL (joins against Nodes, processes and anomalies) while giving us hypertables, continuous aggregates for downsampling, compression and retention policies, which is where the schema-design work in this project lives.

## Considered Options

- **Plain Postgres + pg_partman**: most hand-built, but we would rebuild downsampling and retention ourselves for little extra learning.
- **InfluxDB 3 Core / VictoriaMetrics**: easiest, but they hide the schema design this project exists to show.
- **Prometheus**: pull-based, which does not fit Collectors that push batches.
- **ClickHouse**: overkill at this scale.

## Consequences

Continuous aggregates, compression and retention need the Timescale License (Community Edition). It is free to self-host and only forbids offering TimescaleDB as a hosted database service, which this project never does.

## Addendum: rollups, compression and retention (ticket 06)

- **Rollups.** `samples_1m` (from `samples`) and `samples_1h` (from `samples_1m`, a hierarchical continuous aggregate) hold avg, min, max and count per (Node, metric, bucket), plus the sum so the hourly average is exact. Both answer in real time: buckets newer than the last refresh are computed from the source at query time.
- **Compression.** Raw chunks (6 hours each, so policies act close to the stated ages) go to the columnstore after 1 day, segmented by `node_id, metric_id` and ordered by `time DESC`, which matches the one read pattern: one metric of one Node over a time range.
- **Retention: raw 7 days, 1-minute 90 days, 1-hour 1 year.** At 1 Hz, raw data answers "what happened just now" and the last week of incidents; at 7 days and ~20 metrics that is about 12 million rows per Node, all but the last day compressed. One-minute points cover a quarter of trend views (up to ~130k points per metric per Node). One-hour points keep a year of seasonal and long-term power trends for under 9k points per metric per Node. Each tier outlives the one below it, so a zoomed-out view never has gaps where the finer tier has data.
- **Constraint.** A rollup's refresh window must end before its source's retention, or a refresh recomputes buckets whose source is gone and empties them. The 1-minute refresh looks back 3 days (raw is kept > 3 days) and the 1-hour refresh 7 days (1-minute is kept > 7 days); the API refuses to start with retention that breaks this.
- **Config.** Retention is set at API startup from `PTP_RETENTION_RAW`, `PTP_RETENTION_1M` and `PTP_RETENTION_1H` (ISO 8601 durations); compression and refresh policies are fixed in migration `0006_downsampling_and_retention`.
- **Read cap.** One read returns at most `PTP_READ_MAX_POINTS` points (default 10 000); more gets 422 with a hint to use a coarser `resolution`.
