# Narrow Sample schema

Samples are stored one row per `(time, node_id, metric_id, value)` with a separate metric catalog, not as a wide row with one column per metric. Each Node reports a different set of Capabilities (a laptop with no GPU, a desktop with an AMD GPU, Simulated nodes with anything), so a fixed column set would be mostly NULL and every new metric would need a migration. We accept more rows and rely on TimescaleDB compression (segment by node and metric) to keep storage small.
