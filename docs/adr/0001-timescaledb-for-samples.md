# TimescaleDB for Sample storage

Samples go in TimescaleDB (pinned `timescale/timescaledb:2.32.2-pg18`), not plain Postgres with hand-managed partitions, InfluxDB, VictoriaMetrics or ClickHouse. It keeps full SQL (joins against Nodes, processes and anomalies) while giving us hypertables, continuous aggregates for downsampling, compression and retention policies, which is where the schema-design work in this project lives.

## Considered Options

- **Plain Postgres + pg_partman**: most hand-built, but we would rebuild downsampling and retention ourselves for little extra learning.
- **InfluxDB 3 Core / VictoriaMetrics**: easiest, but they hide the schema design this project exists to show.
- **Prometheus**: pull-based, which does not fit Collectors that push batches.
- **ClickHouse**: overkill at this scale.

## Consequences

Continuous aggregates, compression and retention need the Timescale License (Community Edition). It is free to self-host and only forbids offering TimescaleDB as a hosted database service, which this project never does.
