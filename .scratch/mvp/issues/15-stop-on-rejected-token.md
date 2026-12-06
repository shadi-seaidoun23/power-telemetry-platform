# 15: Stop sending when the Node's token is rejected

**What to build:** When the API answers 401 to an ingest, the edge sender stops trying to deliver, logs one clear error saying the Node's token was rejected, and keeps every batch in the spool (including the one that got 401) instead of dropping it. After the token is fixed and the edge program restarts, the spooled batches are delivered. Owner decision 2026-12-06.

**Blocked by:** 05 (done)

**Status:** ready-for-agent

- [ ] A 401 is no longer counted as a rejected batch and never deletes a spooled batch
- [ ] The sender enters a stopped state: no further send attempts, one error log line (not one per batch), and a metric/flag showing it is stopped for an auth failure
- [ ] New batches keep being spooled (subject to the spool cap) while stopped
- [ ] Restarting with a valid token drains the spool; each batch is stored once
- [ ] Tests at the existing sender seam (fake API) cover 401 mid-run, spool kept, restart with a good token delivers everything
