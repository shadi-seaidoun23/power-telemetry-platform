# 02: First Sample end to end

**What to build:** A Simulated node in the `idle` scenario sends batched Samples with its token to `POST /v1/ingest`; they land in the `samples` hypertable (narrow schema, ADR-0002) and come back from `GET /v1/nodes/{id}/metrics` at raw resolution. This is the first vertical path through contracts, API, storage and an edge program.

**Blocked by:** 01

**Status:** done

- [x] Migrations create `nodes`, `metrics` (catalog) and `samples` (hypertable on time) with an index on (node, metric, time desc)
- [x] A seeded Node with a hashed token can ingest; a wrong or missing token gets 401
- [x] Ingest is idempotent per batch ID: sending the same batch twice stores it once
- [x] Oversized batches get 413 and malformed ones 422, each with a clear error body
- [x] `GET /v1/nodes/{id}/metrics?metric&start&end` returns the stored series
- [x] The Simulated node program (`idle` only) sends a batch every 5 s or 500 Samples, whichever first
- [x] Integration test via Testcontainers: ingest a batch, read it back through the API
- [x] Each stored Sample keeps the Collector-side time; the API records the batch commit time

## Comments

**2026-12-06, implementer (agent):** All boxes done and verified on `ticket/02-first-sample`.

What exists:
- Migration `services/api/src/ptp_api/migrations/0001_samples.sql`, applied at API startup by a small runner (`schema_migrations` table, advisory lock). Tables: `nodes` (uuid ID, unique name, kind, SHA-256 `token_hash`, Capabilities jsonb, registered/last-seen), `metrics` (catalog; unit and source stay NULL until Capabilities arrive in 03), `samples` (hypertable on `time`, default index off, `samples_node_metric_time_idx` on `(node_id, metric_id, time DESC)`), `ingest_batches` (PK `(node_id, batch_id)`, `sample_count`, `committed_at`).
- `POST /v1/ingest`, `Authorization: Bearer <token>`. Body `SampleBatch {batch_id, samples: [{time (tz required), metric, value}]}`; the Node comes from the token. Returns 200 `IngestResult {batch_id, accepted, duplicate, committed_at}`; a repeat batch ID returns `duplicate: true` and the first commit time, stores nothing. 401 (with `WWW-Authenticate: Bearer`), 413 over `PTP_INGEST_MAX_SAMPLES` (5000) or `PTP_INGEST_MAX_BYTES` (1 MiB), 422 in FastAPI's `detail: [{loc, msg, type}]` shape.
- `GET /v1/nodes/{id}/metrics?metric&start&end[&resolution=raw]` returns `MetricSeries {node_id, metric, unit, resolution, start, end, points: [{time, value}]}` over [start, end), oldest first; 404 for an unknown Node, 422 if `end <= start`.
- `edge/sender` (`ptp_sender`): `BatchingSender` (500 Samples or 5 s, whichever first; the interval is checked as Samples arrive, so each batch covers one interval) and `IngestClient` (logs and drops a failed batch; retries and spool are ticket 05). `edge/simulator` (`ptp_simulator`): `IdleScenario` (4 metrics at 1 Hz) and `python -m ptp_simulator`.
- Seeding stopgap until 03: `python -m ptp_api.seed_node --name X` / `make seed-node NAME=X` prints `{node_id, token}`. `make simulate TOKEN=... [DURATION=15]`.

Verification:
- `make test`: ruff and format clean, `mypy --strict` clean (26 files), **28 passed** (19 API tests against Testcontainers TimescaleDB incl. a simulator-to-API end-to-end test, 8 edge unit tests, healthz/settings).
- Manual: `make up` (db and api healthy) → `make seed-node NAME=sim-1` → `make simulate TOKEN=<token> DURATION=15` logged 3 batches of 20 Samples at 5 s intervals, all 200 → `curl ".../v1/nodes/<id>/metrics?metric=cpu.package.power_w&start=<before>&end=<after>"` returned 15 raw points with the simulator's own timestamps (e.g. `2026-12-06T22:35:20.038776Z`, 8.81 W). `POST /v1/ingest` with no token → 401. In psql: the four tables, `samples` a hypertable on `time`, the `(node_id, metric_id, time DESC)` index, token stored as a hash only, and 3 `ingest_batches` rows with commit times. Then `make down V=1`; the built `ptp-api` image and build cache were removed.

Notes for later tickets:
- The API image's Dockerfile copies every workspace member's `pyproject.toml` (a frozen `uv sync` needs them all). Add new members there too.
- New edge packages need `uv sync` once after their `src/` first has code, or the editable install misses them.
- Open: units for catalog metrics (from Capabilities in 03, or a naming convention?); a row cap or paging on raw reads over long windows (06 may cover it with `resolution`).
