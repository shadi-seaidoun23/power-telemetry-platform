# 11: Platform observability

**What to build:** The platform reports on itself. Services write structured JSON logs carrying request and Node IDs; `/readyz` fails when the database is unreachable; `/metrics` exposes ingest counts, Samples per minute, request latency and the end-to-end latency histogram (Sample taken → batch committed). Edge programs report their own spool depth and dropped count.

**Blocked by:** 02

**Status:** done

- [x] JSON logs with request ID and Node ID on every ingest log line
- [x] `/readyz` returns 503 when the database is down; ingest returns 503 at the same time
- [x] `/metrics` in Prometheus text format with an end-to-end latency histogram from which p50/p99 can be read
- [x] Batches whose Sample time is far ahead of server time are logged and counted (clock skew)
- [x] Edge programs expose spool depth, dropped count and send failures
- [x] A small script prints p50/p99 end-to-end latency and Samples per minute from `/metrics`

## Comments

**2026-12-06, implementer (agent):** All boxes done on `ticket/11-observability`, test-first at Seam 1 (the API via Testcontainers) plus unit tests for the sender's metrics and the report script. The edge box is met for what the sender has today; the spool counters are a marked hook for ticket 05 (see below).

What exists:
- **JSON logs** (`ptp_api/logs.py`): `python -m ptp_api` calls `configure_logging(PTP_LOG_LEVEL)`, so every line (uvicorn's included) is one JSON object: `time, level, logger, message`, any `extra=` fields, plus `request_id` and, once the token is checked, `node_id`. The request ID is the caller's `X-Request-ID` if it looks like an ID (`[A-Za-z0-9._:-]{1,128}`), otherwise a new one; it is echoed in the response's `X-Request-ID`. The API logs each request itself (`method, path, status, duration_ms`); uvicorn's access log is off. Ingest logs `batch <id>: N Samples stored` (or `already stored (duplicate)`).
- **`GET /readyz`**: `{"status":"ready"}` 200, or `{"status":"unavailable","detail":...}` 503 when `SELECT 1` cannot run. Any `psycopg.OperationalError` (including the pool's `PoolTimeout`) in any route answers 503 `{"detail":"The database is unavailable; retry later."}` with `Retry-After: 5`, so ingest fails the same way at the same time. New setting `PTP_DB_TIMEOUT_S` (default 5): how long a request waits for a connection. The pool now checks connections on checkout, so it recovers once the DB is back. `/healthz` stays 200 (liveness only).
- **`GET /metrics`** (Prometheus text, one registry per app):
  - `ptp_ingest_end_to_end_latency_seconds` histogram: per stored Sample, `committed_at - Sample time` (Collector time; negatives count as 0). Buckets 0.1 s to 3600 s.
  - `ptp_ingest_batches_total{outcome="stored|duplicate|rejected"}` (rejected = any 4xx/5xx on `/v1/ingest`), `ptp_ingest_samples_total` (duplicates excluded).
  - `ptp_ingest_samples_per_minute` gauge: Samples stored over the last 60 s.
  - `ptp_http_request_duration_seconds{method,route,status}` histogram (route is the template, e.g. `/v1/nodes/{node_id}/metrics`).
  - `ptp_ingest_clock_skew_batches_total`, `ptp_db_unavailable_total`.
- **Clock skew**: a new batch whose newest Sample is more than `PTP_CLOCK_SKEW_THRESHOLD_S` (default 60) ahead of the commit time is still stored with Collector time, logged at WARNING (`clock skew: batch ... ahead_s`) and counted.
- **Edge** (`ptp_sender/metrics.py`): `SenderMetrics` with `ptp_sender_batches_sent_total`, `ptp_sender_samples_sent_total`, `ptp_sender_send_failures_total`, `ptp_sender_dropped_batches_total`, `ptp_sender_dropped_samples_total`, `ptp_sender_spool_depth_batches`; `metered(send, metrics)` wraps `IngestClient.send` (no change to `client.py`). The Simulated node program serves them with `--metrics-port PORT` / `$PTP_SENDER_METRICS_PORT` on `127.0.0.1:PORT/metrics` (off by default).
- **Report**: `make latency [API_URL=...]` / `python -m ptp_api.latency_report --url .../metrics` prints p50/p99 end-to-end latency (interpolated within buckets like `histogram_quantile`, over all Samples since API start) and Samples per minute.

**Hook for ticket 05:** today a failed send is dropped at once, so `metered` counts each failure as a failure *and* a drop, and spool depth is always 0. When the spool lands: set `metrics.spool_depth` as the spool changes, count a failure on every failed attempt, and count drops only on spool overflow (then `metered` must stop treating a failure as a drop). The docstring at the top of `edge/sender/src/ptp_sender/metrics.py` says the same. The Collector (ticket 04) should take `--metrics-port` the same way.

Verification:
- `make test`: ruff and format clean, `mypy --strict` clean, **42 passed** (14 new: 8 in `test_observability.py`, 1 in `test_db_down.py`, 3 in `test_latency_report.py`, 2 in `edge/sender/tests/test_metrics.py`).
- After merging the tip of `integration/mvp` (225a02f, ticket 06; conflicts in settings, `.env.example`, contracts `__init__` and `main.py` imports, all kept from both sides): `make test` clean again, **51 passed**.
- DB down: `test_db_down.py` starts its own TimescaleDB container (`own_timescale` fixture), ingests (200, `/readyz` 200), stops that container, then sees `/readyz` 503, ingest 503 with `Retry-After`, `/healthz` 200, `ptp_db_unavailable_total 2.0` and one rejected batch. Testcontainers removed it afterwards; no containers left over.
- Manual: `python -m ptp_simulator --api-url http://127.0.0.1:9 --token x --duration 8 --metrics-port <free port>`; `curl` on the port showed `ptp_sender_send_failures_total 1.0`, `ptp_sender_dropped_batches_total 1.0`, `ptp_sender_dropped_samples_total 20.0`, `ptp_sender_spool_depth_batches 0.0`. `make up` was not run (shared Docker), so the JSON log format was checked through the tests, not in the container.

Open questions:
- Compose's API healthcheck could use `/readyz` instead of `/healthz`; left as is.
- The 60 s skew threshold and the histogram buckets are guesses; revisit with real numbers in ticket 14.

**2026-12-06, merger (agent):** Hook for ticket 05 is wired, on `integration/mvp` after merging `ticket/11-observability`. `metered` and the placeholder (every failure counted as a drop, spool depth fixed at 0) are gone. `SenderMetrics(delivery)` now takes the `ReliableSender` that `build_sender` returns and reads its counters when Prometheus scrapes: `ptp_sender_batches_sent_total` / `samples_sent_total` = delivered batches / samples (`ReliableSender.delivered_samples` added), `send_failures_total` = failed attempts that will be retried (batch stays spooled), `dropped_batches_total` / `dropped_samples_total` = spool overflow (or unreadable file) only, new `rejected_batches_total` = 4xx refusals, `spool_depth_batches` and new `spool_bytes` from the spool. The simulator serves them with `--metrics-port` as before. `edge/sender/tests/test_metrics.py` tests this through `build_sender`: API down → failures and spool depth rise, nothing dropped under the cap, all delivered once it is back; overflow → drops; 422 → rejected, not a failure. `make test`: 82 passed.
