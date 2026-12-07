# 09: Anomaly detector

**What to build:** A detector job runs every minute over the 1-minute rollups, computes a rolling z-score per (Node, metric), merges consecutive points above threshold into one Anomaly, and stores it. `GET /v1/anomalies` serves them. A scoring script matches Anomalies to Injected faults and reports precision, recall and detection delay.

**Blocked by:** 06, 08

**Status:** done

- [x] Window size and threshold are configurable; each Anomaly records the detector version
- [x] Anomalies store Node, metric, start, end, peak z-score, peak value and baseline mean/std
- [x] Re-running the detector over the same data does not create duplicate Anomalies
- [x] `GET /v1/anomalies?start&end&node` returns them
- [x] Scoring script prints precision, recall and median detection delay per scenario
- [x] Test asserts a minimum recall on the `power-spike` scenario; other scores are reported, not asserted

## Comments

**2026-12-07, implementer (agent):** All boxes done and verified on `ticket/09-anomaly-detector` (40ac3fb). integration/mvp was merged in twice: `dc8bf6b` (tickets 10, 12, 16) at eaaa6e7, then tip `1d64822` (ticket 04) after it. Each Dockerfile also copies `edge/collector`'s pyproject.

What exists:
- **Detector** (`services/detector`, package `ptp-detector`, module `ptp_detector`). `run_once(conn, DetectorConfig, now)` reads `samples_1m` (`value_avg`) over `lookback` (default 3 h) up to the last bucket that ended at least `settle` (1 min) ago. Per (Node, metric) series it computes a rolling z-score:
  - The baseline is the last `window` (30) points that were *not* flagged. Flagged points stay out, so a long or repeated fault doesn't raise its own baseline.
  - A point is scored once the baseline holds `min_points` (15). It is flagged at |z| ≥ `threshold` (4). The std is the population std, floored at `min_std_ratio` (0.01) × |mean|, so a near-constant metric doesn't flag changes that are too small to matter.
  - Consecutive flagged buckets merge into one Anomaly over [first bucket, end of last bucket). A missing bucket ends it. When the last bucket examined is flagged, the Anomaly is ongoing (`end` null).
  - A departure that lasts a whole `window` becomes the new normal. That Anomaly ends, and the baseline restarts from the new level, so a lasting level shift isn't one endless Anomaly.
  - Peak = the point with the largest |z| (signed z, value). Baseline mean/std are those the Anomaly departed from.
- `detector_version` = `zscore-1(window=30,threshold=4,min_points=15,min_std_ratio=0.01)`: the algorithm plus every setting that changes results.
- **Idempotent:** rows are unique on (Node, metric, version, start), and a re-run upserts. That gives an ongoing Anomaly its end and a later peak, without adding rows. Anomalies that start in a run's first `window` minutes, where the baseline is still forming, are left as earlier runs stored them.
- **Job:** `python -m ptp_detector` runs every `PTP_DETECTOR_INTERVAL_S` (60). `--once` runs a single time. Logs are JSON lines, and a DB outage is logged and retried at the next run. Settings: `PTP_DETECTOR_WINDOW/THRESHOLD/MIN_POINTS/MIN_STD_RATIO/LOOKBACK/SETTLE/INTERVAL_S` (in `.env.example`). Compose service `detector` (`deploy/detector.Dockerfile`) starts after the API is healthy, because the API owns the schema.
- **Migration `0009_anomalies.sql`:** table `anomalies` (id uuid, node_id, metric_id, starts_at, ends_at NULL = ongoing, peak_z, peak_value, baseline_mean, baseline_std, detector_version, detected_at, updated_at), with an index on starts_at.
- **Contract** `ptp_contracts.Anomaly`.

`GET /v1/anomalies` answers to the open points from 13 and 10. Contract kept as both clients built it:
- Params are `start` and `end` (required, timezone-aware, else 422; `end` ≤ `start` gives 422) and `node` (optional Node ID; leaving it out gives the whole fleet; a non-UUID gives 422). An unknown Node gives `200 []`, never 404, so both clients can keep reading 404 as "no detector".
- The response is a **bare JSON list**, oldest start first. Items are `{id, node_id, metric, start, end, peak_z, peak_value, baseline_mean, baseline_std, detector_version}`. `id` is a UUID **string**. `metric` is the metric **name**. Extra fields beyond what 13 and 10 read are additive.
- An ongoing Anomaly has **`end: null`**, not a provisional end. A later run fills it in.
- **Overlap** semantics: an Anomaly is served if `start < end_param` and (`end` is null or `end > start_param`). Ongoing ones overlap every window after their start.

Scoring (seam 4):
- `ptp_detector.scoring.score(truth, anomalies)` matches by Node plus time overlap, on any metric. Precision = Anomalies overlapping a fault / Anomalies. Every Anomaly on a fault-free Node counts as a false+.
- Recall = faults detected / faults. Delay = from fault start to the end of the first flagged minute, which is the earliest the data allows; the running job adds up to `settle` + 1 interval.
- `offline` faults and Anomalies overlapping them are excluded, and the report says so.
- Each scenario gets a row, plus an `all` row.
- `make score` (`python -m ptp_detector.score`, `SCORE_ARGS=` for `--seed/--nodes/--minutes/--window/--threshold/...`) starts a Testcontainers TimescaleDB and runs the API in-process. It plays 10 Simulated nodes (2 per scenario) for 100 simulated minutes, ending now: 40 min of baseline, then 3-min faults every 20 min. It then refreshes `samples_1m`, runs the detector once over the run and reads `/v1/anomalies`. About 50 s.

`make score` output (seed 7, defaults):
```
scenario          nodes  faults  detected  anomalies  false+  precision  recall  median_delay
idle              2      0       0         1          1       0.00       n/a     n/a
steady-load       2      0       0         0          0       n/a        n/a     n/a
power-spike       2      6       6         31         1       0.97       1.00    42s
thermal-throttle  2      6       6         18         0       1.00       1.00    36s
goes-offline      2      0       0         1          1       0.00       n/a     n/a
all               10     12      12        51         3       0.94       1.00    39s
Not scored: 6 offline faults (and Anomalies during them). ...
```
Seed 3 gave: all precision 0.96, recall 1.00, median 28s (power-spike 22s, thermal 51s); 2 false+, on idle and goes-offline.

Verification:
- `make test` after the last merge: ruff and format clean, `mypy --strict` clean (102 files), **267 passed**, coverage 92.8% (232 before ticket 04 came in) (detector.py 96%; `score.py`'s container `main` and `__main__` are run by hand, not counted).
- New tests:
  - `services/api/tests/test_anomalies.py` (17, through `/v1`): spike → one Anomaly with exact peak/baseline (z = 110 against a 9/11 baseline); version string; a higher threshold passes; a whole-window departure becomes the baseline; a negative peak; std floor; re-runs (also later `now`) give the same single row; ongoing `end: null`, then closed with the same id; a missing minute splits; per metric; overlap vs start-in-window; ongoing overlaps later windows; fleet-wide without `node`; unknown Node `[]`; 422s.
  - `services/api/tests/test_detector_score.py` (1): a real API fleet (2 power-spike Nodes + 1 idle, 70 min) asserts power-spike recall ≥ 0.9 (got 1.00; 6/6).
  - `services/detector/tests/test_scoring.py` (7) and `test_detector_settings.py` (3).
- Mutation checks, each made the tests fail: closing ongoing Anomalies; no gap split; flagged points in the baseline; no baseline reset; end in the upsert key; start-in-window instead of overlap; ongoing excluded; signed instead of |z| peak; no std floor; recall test with threshold 500.
- Manual: `python -m ptp_detector --once` against a migrated Testcontainers DB logged a run. With a dead DB it logged "database unavailable" and exited cleanly. `docker compose config` is valid. Each Dockerfile's `uv sync --frozen --package` was replayed in a scratch dir with only the files the Dockerfile copies, and it resolved. Images were not built (shared Docker). Containers were cleaned up.

Merge notes (eaaa6e7):
- 12's Schemathesis check needed `/v1/anomalies` to document its hand-written 422.
- 10's MCP tests: the `anomalies_api` stand-in now *replaces* the real route (it still checks the query the tools send). The "not available" test runs against an API without the route. `get_events_around` now expects `available: true, anomalies: []`. A new test, `test_find_anomalies_lists_what_the_detector_found`, runs the real detector and reads its Anomaly through `find_anomalies`, so 10's model parses 09's response.
- `api.Dockerfile` lacked `services/mcp_server/pyproject.toml` (from 10), and both Dockerfiles now copy it and the detector's.

Open / for others:
- 10: replace `ptp_mcp/anomalies.py` with `ptp_contracts.Anomaly` (compatible as is), then tick its boxes.
- 13: the contract matches `web/src/api/types.ts`. Tick the Anomalies box after a `make up` check.
- 08: the ground truth for `power-spike` doesn't list `mem.used_pct`, but memory moves 22 → 38 % in the fault. Scoring matches on time, so no harm, but the list is incomplete.
- Changing detector settings adds Anomalies under a new version next to the old ones, and `/v1/anomalies` serves all versions. Should it take a `detector_version` filter, or default to the current one? Owner's call.
- Seen once: 12's Schemathesis test failed on `GET /v1/compare` (from 10), with a NUL byte in `metric` giving a DB `DataError`/500. The cause is `Annotated[str, MetricName, Query()]`, which drops MetricName's pattern; `/metrics` uses `Annotated[MetricName, Query()]`. It passed 3/3 reruns. Not fixed here (not 09's code).
