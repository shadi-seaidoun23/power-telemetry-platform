# 16: Housekeeping: idempotency retention and readiness healthcheck

**What to build:** Two follow-ups from `.scratch/mvp/followups.md`. The idempotency records of ingested batches no longer grow forever: they are deleted once older than the raw-Sample retention, so a batch can still be de-duplicated for as long as its Samples exist. Docker Compose marks the API healthy only when it is ready (database reachable), not merely alive.

**Blocked by:** 02, 06, 11 (done)

**Status:** ready-for-agent

- [ ] Batch idempotency records older than the raw-Sample retention are removed automatically, driven by the same retention config
- [ ] Removing them never lets a still-retained batch be stored twice (test through the ingest API)
- [ ] Restarting the API with unchanged config does not re-schedule or re-run this cleanup (same rule as the retention-policy fix in 7a67090)
- [ ] Compose's API healthcheck uses `/readyz`; services depending on the API wait for it
- [ ] Both items marked done in `.scratch/mvp/followups.md`
