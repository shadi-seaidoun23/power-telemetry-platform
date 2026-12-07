# 07: Process snapshots and Attribution

**What to build:** Each interval, edge programs send the top 5 processes by CPU (and GPU where available) alongside Samples. The API stores them and can show the processes around a moment, an estimated per-process share of power over a window, and workloads ranked by energy per CPU-second. Every Attribution result says it is an estimate and names its method.

**Blocked by:** 03

**Status:** done

- [x] Ingest accepts process snapshots in the same batch; they are stored in a `process_snapshots` hypertable
- [x] `GET /v1/nodes/{id}/processes?at&window` returns the top processes around that time
- [x] `GET /v1/nodes/{id}/attribution?start&end` splits power by CPU-time share (GPU share where available) and returns `estimate: true` plus the method name
- [x] `GET /v1/efficiency?start&end` ranks workloads by energy per CPU-second
- [x] Simulated nodes send plausible process snapshots that match their scenario (e.g. a named workload during a power spike)
- [x] Integration tests verify Attribution sums to the window's total power within rounding

## Comments

**2026-12-07, implementer (agent):** All boxes done and verified on `ticket/07-attribution` (integration/mvp tip `e743a2b` with ticket 15 merged in).

What exists:
- Migration `0007_process_snapshots.sql` (named after the ticket, like 0006, so other branches' migrations can't collide with it; depends only on 0001). It adds the `process_snapshots` hypertable `(time, node_id, rank, pid, name, cpu_pct, gpu_pct NULL)` with 6 h chunks and an index on `(node_id, time DESC)`, plus `ingest_batches.process_count`. Retention follows `PTP_RETENTION_RAW` (added to `apply_retention`).
- Contracts (`ptp_contracts.processes`): `ProcessSnapshot {time, rank>=1, pid, name, cpu_pct (% of one core, psutil semantics), gpu_pct|null}`. `SampleBatch.processes` is optional (default `[]`), and `IngestResult.processes_accepted` also comes back on a duplicate. A batch with more than `PTP_INGEST_MAX_SAMPLES` snapshots gets 413. A resent batch stores its snapshots once.
- `GET /v1/nodes/{id}/processes?at&window` returns snapshots in [at - window, at + window]. `window` is ISO 8601 or seconds, default 60 s, at most 6 h. The response is `{snapshot_count, nearest: {time, processes}, top: [{pid, name, cpu_pct_avg, cpu_pct_max, gpu_pct_avg, seen}]}`. The averages are over the window's snapshots, and a process missing from one counts as 0 there.
- `GET /v1/nodes/{id}/attribution?start&end` uses method `cpu-gpu-time-share`. Each power Sample (`cpu.package.power_w`, `gpu.N.power_w`) is matched to the snapshot nearest in time, within `PTP_ATTRIBUTION_SNAPSHOT_MAX_AGE_S` (default 10). CPU power is split by CPU share; GPU power is split by GPU share, or by CPU share where the snapshot has no GPU data. Power with no snapshot nearby goes to `unattributed_power_w`. The response is `{estimate: true, method, method_description, power_metrics, power_w (window average), energy_j, unattributed_power_w, processes: [{pid, name, share, power_w, energy_j, cpu_seconds}]}`.
- `GET /v1/efficiency?start&end` groups each Node's Attribution by process name across Nodes. It ranks workloads by `joules_per_cpu_second`, highest (least efficient) first, and leaves out workloads with no CPU time.
- Edge: `BatchingSender.add(samples, processes=())` carries snapshots in the batch of their interval; snapshots never start a batch on their own. `ptp_simulator.ProcessTable.snapshot(time, busy_pct=, workloads={name: cpu%}, gpu={name: gpu%})` gives the top 5 with stable PIDs: named workloads first, then background desktop processes sharing the rest of `cpu.util_pct`. `IdleScenario.processes_at` uses it, and the runner calls `processes_at` on any scenario that has it (`ProcessScenario`).

Verification:
- `make test`: ruff and format clean, `mypy --strict` clean (53 files), **128 passed**, 3 runs in a row.
- New tests:
  - `services/api/tests/test_processes.py` (10): round trip, GPU, empty window, duplicate, 422 x4, 413, 404.
  - `test_attribution.py` (10): hand-worked CPU split 22.5/15/2.5 W of 40 W with cpu_seconds, GPU split, GPU fallback to CPU share, unattributed beyond 10 s, **sum of processes + unattributed = window average power within 0.01 W over 300 random Samples**, no power metrics, 404, 422, and efficiency across 2 Nodes (render 55 J/CPU-s, build 10, a 0-CPU process left out).
  - `test_simulated_node.py` (+1): an idle Simulated node's processes and Attribution read back through `/v1`.
  - `edge/simulator/tests/test_simulated_processes.py` (4) and `edge/sender/tests/test_batching.py` (+2).
- Mutation checks: an extra divisor in the per-process sum failed the sums test, and a runner that drops processes failed the simulator and end-to-end tests.
- `test_rollups.py::test_restarting_the_api_keeps_one_retention_policy_per_table_from_config` now also expects `process_snapshots` (5 d in tests).
- No `make up`. Testcontainers only, and none of mine are left.

Notes for later tickets:
- 08: for `power-spike` etc., keep a `ProcessTable` per scenario and pass the fault's workload, e.g. `snapshot(t, busy_pct=util, workloads={"stress-ng": 760.0})`. Add `processes_at` to each scenario; the runner picks it up. `busy_pct` must be the tick's `cpu.util_pct`, so the top 5 never exceed the machine's CPU.
- 04: the Collector sends psutil's top 5 per interval as `processes` with the same timestamp as its Samples. GPU power must be named `gpu.N.power_w` to be attributed.
- 10: `get_events_around` can call `/processes` and `/attribution`, and `get_power_efficiency` can call `/efficiency`.
- Open:
  - Only the top N processes are in a snapshot, so idle power and the power of the long tail are spread over them. This is documented in `method_description`.
  - `energy_j` assumes the power Samples cover the window evenly.
  - `/efficiency` runs one Attribution query per Node with snapshots in the window, which is fine at MVP scale.
