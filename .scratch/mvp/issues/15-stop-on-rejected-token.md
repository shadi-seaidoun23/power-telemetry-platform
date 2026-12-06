# 15: Stop sending when the Node's token is rejected

**What to build:** When the API answers 401 to an ingest, the edge sender stops trying to deliver, logs one clear error saying the Node's token was rejected, and keeps every batch in the spool (including the one that got 401) instead of dropping it. After the token is fixed and the edge program restarts, the spooled batches are delivered. Owner decision 2026-12-06.

**Blocked by:** 05 (done)

**Status:** done

- [x] A 401 is no longer counted as a rejected batch and never deletes a spooled batch
- [x] The sender enters a stopped state: no further send attempts, one error log line (not one per batch), and a metric/flag showing it is stopped for an auth failure
- [x] New batches keep being spooled (subject to the spool cap) while stopped
- [x] Restarting with a valid token drains the spool; each batch is stored once
- [x] Tests at the existing sender seam (fake API) cover 401 mid-run, spool kept, restart with a good token delivers everything

## Comments

**2026-12-06, implementer:**

What changed (only `edge/sender`):
- `ReliableSender`: an `IngestRejected` with status 401 now sets `stopped_on_rejected_token` (new read-only property), logs one ERROR ("the API rejected this Node's token (...); sending stopped, N batches kept in the spool. Fix the token and restart to deliver them.") and leaves the batch at the head of the spool. From then on `pump()` does nothing, while `send()` still spools each new batch (the spool cap and drop counting apply as before). 401 is no longer counted in `rejected_batches`; other 4xx (400, 403, 413, 422) are still dropped and counted. The stopped state is per process: a restart starts clean and drains the spool.
- New metric in `SenderMetrics`: gauge `ptp_sender_stopped_token_rejected` (0, or 1 once a 401 stopped the sender).
- `IngestClient` is unchanged (it already raises `IngestRejected(status_code=401)`).

Verification:
- New tests at the fake-API seam: `test_reliable_sender.py` `test_a_rejected_token_mid_run_stops_sending_and_keeps_every_batch_spooled`, `test_a_rejected_token_is_logged_once_not_once_per_batch`, `test_a_restart_with_a_valid_token_delivers_every_spooled_batch_once`, `test_while_stopped_new_batches_are_spooled_up_to_the_cap`; `test_metrics.py` `test_a_rejected_token_shows_as_stopped_and_is_not_counted_as_rejected`. 401 removed from the "other 4xx are dropped" parametrisation.
- Mutation check: removing the stopped guard in `pump()` fails 3 of the new tests.
- `make test` (ruff check + format, mypy --strict, pytest): **86 passed** on the branch; after merging integration/mvp 6c268c6 (ticket 03): mypy on 46 files clean, **101 passed**.

Open: the simulator's exit log does not mention the stopped state yet (left alone because ticket 03 is changing the simulator startup); the metric and the single ERROR line cover it.
