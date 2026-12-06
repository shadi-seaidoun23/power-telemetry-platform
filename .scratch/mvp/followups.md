# Follow-ups found during the MVP build

Items raised by implementers that belong to no ticket yet. Triage before the code review.

- `ingest_batches` (idempotency table) has no retention; it grows forever. Likely fix: drop rows older than the raw-Sample retention. (Raised by ticket 06.)
