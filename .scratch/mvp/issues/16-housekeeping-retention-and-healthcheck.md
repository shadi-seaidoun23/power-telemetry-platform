# 16: Housekeeping: idempotency retention and readiness healthcheck

**What to build:** Two follow-ups from `.scratch/mvp/followups.md`. The idempotency records of ingested batches no longer grow forever: they are deleted once older than the raw-Sample retention, so a batch can still be de-duplicated for as long as its Samples exist. Docker Compose marks the API healthy only when it is ready (database reachable), not merely alive.

**Blocked by:** 02, 06, 11 (done)

**Status:** done

- [x] Batch idempotency records older than the raw-Sample retention are removed automatically, driven by the same retention config
- [x] Removing them never lets a still-retained batch be stored twice (test through the ingest API)
- [x] Restarting the API with unchanged config does not re-schedule or re-run this cleanup (same rule as the retention-policy fix in 7a67090)
- [x] Compose's API healthcheck uses `/readyz`; services depending on the API wait for it
- [x] Both items marked done in `.scratch/mvp/followups.md`

## Comments

**2026-12-07, implementer (agent):** All boxes done on `ticket/16-housekeeping`, test-first at Seam 1 (the API via Testcontainers).

Approach: a scheduled TimescaleDB job, not a hypertable. Making `ingest_batches` a hypertable would need the time column in its primary key, which breaks the `(node_id, batch_id)` uniqueness that de-duplication relies on, and its retention would follow commit time, not the time of the batch's data. Raw retention drops whole 6-hour chunks by *Sample* time, so a plain "older than `PTP_RETENTION_RAW`" rule (by commit or Sample time) could forget a batch whose Samples are still stored and let a resend store them twice (the second test failed with exactly that before the fix).

What exists:
- Migration `0016_ingest_batches_retention.sql` (depends on 0007): `ingest_batches.newest_time`, the Collector time of the batch's newest Sample or process snapshot (commit time if it has none; existing rows get their commit time). Procedure `ptp_drop_expired_ingest_batches(job_id, config)` deletes a batch only when `newest_time` is past `config.drop_after` **and** older than every chunk still kept in `samples` and `process_snapshots`, i.e. once all its data is gone.
- `apply_retention` schedules it hourly with `drop_after = PTP_RETENTION_RAW`, and leaves the job alone when one already matches (same rule as 7a67090); a changed retention replaces it.
- Compose: the API healthcheck calls `/readyz` (503 while the DB is unreachable, so `urlopen` fails); `web` already waits on `api: service_healthy`.

Verification:
- New `services/api/tests/test_ingest_batch_retention.py` (5 tests): after raw retention and the cleanup run, a batch whose Samples were dropped is accepted again while a 1-day-old one stays `duplicate` and is stored once; a batch just past 5 days whose chunk is still kept stays `duplicate` (skips itself only within 2 min of a chunk boundary); job scheduled hourly with the raw retention; restart with the same config leaves the job (ID, schedule, next start) unchanged; a new raw retention replaces it. The restart test was checked to fail with the "leave alone" check removed.
- `make test` (ruff, format, `mypy --strict`, pytest): 135 passed; after merging `integration/mvp` at 2d241d0: **177 passed**, coverage 95.84%.
- `docker compose --env-file .env.example -f deploy/docker-compose.yml config -q`: valid. `make up` not run (shared Docker); no containers left behind.

Note: a batch's de-duplication now lasts as long as its data, so a batch resent after all its Samples expired is stored again (it is dropped at the next retention run anyway).
