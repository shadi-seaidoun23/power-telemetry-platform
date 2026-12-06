# 05: Reliable delivery

**What to build:** The shared edge sender survives the API going away. Batches that fail are retried with exponential backoff and jitter and held in a capped on-disk spool; when the API returns, the spool drains in order. When the spool is full, the oldest data is dropped and counted. Both the Collector and Simulated nodes use this sender.

**Blocked by:** 02

**Status:** done

- [x] Batch thresholds (interval and size) are configurable
- [x] Retries use exponential backoff with jitter and a maximum delay; 4xx errors other than 429 are not retried
- [x] Failed batches are written to a disk spool that survives an edge-program restart
- [x] Spool is capped by size; overflow drops the oldest batches and increments a dropped counter
- [x] Drained batches arrive in order and, thanks to idempotent ingest, retried batches are not stored twice
- [x] Test: stop the API mid-run, restart it, and confirm no data within the cap was lost
- [x] Property-based tests (Hypothesis) for spool ordering and capping

## Comments

**2026-12-06, implementer (agent):** All boxes done and verified on `ticket/05-reliable-delivery`.

What exists (all in `edge/sender`, `ptp_sender`):
- `Spool(dir, max_bytes)`: one file per batch, `<20-digit sequence>.json` holding the `SampleBatch` JSON (batch ID included), written to `.tmp`, fsynced and renamed into place; names sort in arrival order, so a restarted program picks up where it left off. Pushing a batch that would exceed `max_bytes` deletes the oldest files first; `dropped_batches` / `dropped_samples` count them (a single batch larger than the whole cap is dropped on its own). An unreadable file is dropped and counted.
- `ReliableSender(client, spool, retry=RetryPolicy(), clock, rng)`: every batch goes to the spool first, then waiting batches are sent oldest first and removed once the API answered. Network errors, timeouts, 429 and 5xx (`IngestUnavailable`) keep the batch at the head and wait `min(max, base * 2^(n-1)) * uniform(0.5, 1.0)` before the next attempt (defaults base 1 s, max 60 s). Other 4xx (`IngestRejected`) drop that batch, count it in `rejected_batches` and move on. Retries happen when the next batch arrives (`send`) or on `pump()`; no threads.
- Read-only counters for ticket 11: `spool_depth`, `spool_bytes`, `dropped_batches`, `dropped_samples`, `send_failures`, `rejected_batches`, `delivered_batches` (process lifetime; the spool contents persist, the counters do not).
- `SenderConfig.from_env(os.environ)` (`PTP_BATCH_MAX_SAMPLES`, `PTP_BATCH_INTERVAL_S`, `PTP_SPOOL_DIR`, `PTP_SPOOL_MAX_BYTES` (default 64 MiB), `PTP_RETRY_BASE_DELAY_S`, `PTP_RETRY_MAX_DELAY_S`; documented in `.env.example`) and `build_sender(config, http, token, clock=...) -> (BatchingSender, ReliableSender)`. The spool defaults to `~/.local/state/ptp/spool/<sha256(token)[:16]>`, one per Node, token never on disk. `python -m ptp_simulator` uses it and adds `--batch-max-samples`, `--batch-interval`, `--spool-dir`, `--spool-max-bytes`; it logs the counters on exit. The Collector does not exist yet: it should call `build_sender` the same way.
- `IngestClient.send` now raises `IngestUnavailable` / `IngestRejected` instead of logging and dropping.

Verification:
- `make test` (ruff check + format, `mypy --strict` on 34 files, pytest): **58 passed**. New: `edge/sender/tests/test_spool.py` (5), `test_spool_properties.py` (2 Hypothesis properties: any mix of pushes, sends and restarts keeps the newest batches that fit, oldest first, never over the cap, drops only what could not fit, and every batch is sent, held or counted), `test_reliable_sender.py` (15, fake API via `httpx2.MockTransport`: drain in order, 429/5xx retried, 400/401/403/413/422 not, backoff gaps within [d/2, d] for d = 1, 2, 4, 8, 16, 30 cap, restart resend, overflow), `test_config.py` (6), and `services/api/tests/test_api_outage.py` (2, Seam 1: the real API under uvicorn on a free port against Testcontainers TimescaleDB is stopped at 12 s and restarted at 47 s of a 75 s idle run; all 75 points of all 4 metrics read back exactly once, spool empty, 0 dropped. Second test: the first two responses are lost after the API stored the batch; the resends are stored once).
- Mutation checks: making the spool drop one batch too many fails the property test; making the sender drop a batch on a failed send (ticket 02 behaviour) fails the outage test.
- Manual: `python -m ptp_simulator --api-url http://127.0.0.1:9 --token x --duration 4 --batch-interval 1 --spool-dir <scratch>` logged connection refused with growing retry delays and left 4 batch files in the spool.
- No `make up`; Testcontainers cleaned up after itself; no containers left.

Notes for later tickets:
- Ticket 11: read the counters above from the `ReliableSender` that `build_sender` returns.
- Ticket 03: `__main__` of the simulator now builds the sender via `build_sender(config, http, token)`; registration only has to supply the token.
- Open: should a 401 (revoked token) stop the program instead of dropping each batch? Should dropped counts survive a restart (they are per process now)?
