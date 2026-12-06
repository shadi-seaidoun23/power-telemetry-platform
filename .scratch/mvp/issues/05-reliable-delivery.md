# 05: Reliable delivery

**What to build:** The shared edge sender survives the API going away. Batches that fail are retried with exponential backoff and jitter and held in a capped on-disk spool; when the API returns, the spool drains in order. When the spool is full, the oldest data is dropped and counted. Both the Collector and Simulated nodes use this sender.

**Blocked by:** 02

**Status:** ready-for-human

- [ ] Batch thresholds (interval and size) are configurable
- [ ] Retries use exponential backoff with jitter and a maximum delay; 4xx errors other than 429 are not retried
- [ ] Failed batches are written to a disk spool that survives an edge-program restart
- [ ] Spool is capped by size; overflow drops the oldest batches and increments a dropped counter
- [ ] Drained batches arrive in order and, thanks to idempotent ingest, retried batches are not stored twice
- [ ] Test: stop the API mid-run, restart it, and confirm no data within the cap was lost
- [ ] Property-based tests (Hypothesis) for spool ordering and capping
