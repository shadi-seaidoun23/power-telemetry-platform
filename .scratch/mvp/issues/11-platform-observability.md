# 11: Platform observability

**What to build:** The platform reports on itself. Services write structured JSON logs carrying request and Node IDs; `/readyz` fails when the database is unreachable; `/metrics` exposes ingest counts, Samples per minute, request latency and the end-to-end latency histogram (Sample taken → batch committed). Edge programs report their own spool depth and dropped count.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] JSON logs with request ID and Node ID on every ingest log line
- [ ] `/readyz` returns 503 when the database is down; ingest returns 503 at the same time
- [ ] `/metrics` in Prometheus text format with an end-to-end latency histogram from which p50/p99 can be read
- [ ] Batches whose Sample time is far ahead of server time are logged and counted (clock skew)
- [ ] Edge programs expose spool depth, dropped count and send failures
- [ ] A small script prints p50/p99 end-to-end latency and Samples per minute from `/metrics`
