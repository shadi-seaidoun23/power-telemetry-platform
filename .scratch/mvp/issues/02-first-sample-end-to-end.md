# 02: First Sample end to end

**What to build:** A Simulated node in the `idle` scenario sends batched Samples with its token to `POST /v1/ingest`; they land in the `samples` hypertable (narrow schema, ADR-0002) and come back from `GET /v1/nodes/{id}/metrics` at raw resolution. This is the first vertical path through contracts, API, storage and an edge program.

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] Migrations create `nodes`, `metrics` (catalog) and `samples` (hypertable on time) with an index on (node, metric, time desc)
- [ ] A seeded Node with a hashed token can ingest; a wrong or missing token gets 401
- [ ] Ingest is idempotent per batch ID: sending the same batch twice stores it once
- [ ] Oversized batches get 413 and malformed ones 422, each with a clear error body
- [ ] `GET /v1/nodes/{id}/metrics?metric&start&end` returns the stored series
- [ ] The Simulated node program (`idle` only) sends a batch every 5 s or 500 Samples, whichever first
- [ ] Integration test via Testcontainers: ingest a batch, read it back through the API
- [ ] Each stored Sample keeps the Collector-side time; the API records the batch commit time
