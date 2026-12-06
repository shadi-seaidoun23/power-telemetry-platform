# Follow-ups found during the MVP build

Items raised by implementers that belong to no ticket yet. Triage before the code review.

- `ingest_batches` (idempotency table) has no retention; it grows forever. Likely fix: drop rows older than the raw-Sample retention. (Raised by ticket 06.)
- Flaky test: `test_rollups.py::test_each_resolution_keeps_samples_for_its_configured_retention` failed once after the 05 merge (1h resolution returned ['4d','6d'], expected ['4d','6d','40d']), then passed 3/3. Being diagnosed. (Raised by the 05 merger.)
- 401 from ingest (revoked token): currently drops each batch. Owner decision pending; lead recommends stop sending, log loudly, keep batches spooled. (Raised by ticket 05.)
- Sender drop counters reset on restart. Lead recommends keeping it that way (monotonic counters). Owner decision pending. (Raised by ticket 05.)
- Clock-skew threshold (60 s) and latency histogram buckets are guesses; revisit with real numbers in ticket 14. (Raised by ticket 11.)
- Compose healthcheck could use `/readyz` instead of `/healthz`. (Raised by ticket 11.)
