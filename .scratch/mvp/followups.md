# Follow-ups found during the MVP build

Items raised by implementers that belong to no ticket yet. Triage before the code review.

- `ingest_batches` (idempotency table) has no retention; it grows forever. Likely fix: drop rows older than the raw-Sample retention. (Raised by ticket 06.) DONE in ticket 16: hourly job drops a batch once raw retention has dropped all its data (migration 0016).
- Flaky test: `test_rollups.py::test_each_resolution_keeps_samples_for_its_configured_retention` failed once after the 05 merge (1h resolution returned ['4d','6d'], expected ['4d','6d','40d']), then passed 3/3. FIXED in 7a67090 (merge of fix/flaky-retention-test, 40b69ae): cause was the API re-adding every retention policy on each start, which rescheduled the jobs to run mid-test; `apply_retention` now leaves a policy alone when its period matches config (covers process_snapshots too). (Raised by the 05 merger.)
- 401 from ingest (revoked token): DECIDED by owner 2026-12-06: stop sending, log an error, keep batches spooled. Ticket 15. (Raised by ticket 05.)
- Sender drop counters reset on restart: DECIDED by owner 2026-12-06: keep as is (process-lifetime counters; metrics history keeps totals). No work. (Raised by ticket 05.)
- Clock-skew threshold (60 s) and latency histogram buckets are guesses; revisit with real numbers in ticket 14. (Raised by ticket 11.)
- Compose healthcheck could use `/readyz` instead of `/healthz`. (Raised by ticket 11.) DONE in ticket 16.
- A Node that loses its credentials file cannot re-register under the same name (409). (Raised by ticket 03.)
- Ingest does not check Samples against the Node's declared Capabilities. (Raised by ticket 03.)
- Simulator exit log does not mention the stopped-on-401 state. (Raised by ticket 15.)
- Attribution: only the top 5 processes per snapshot are counted, so idle power is spread over them; `energy_j` assumes evenly spaced power Samples; `/efficiency` runs one Attribution per Node. Fine for the MVP, but document it in the README. (Raised by ticket 07.)
- Simulated fleet runs in one thread, so a hung API stalls every Simulated node. Matters for the M2 load test. (Raised by ticket 08.)
- `describe_node` cannot report unavailable Sources with a reason: the Capabilities contract carries only available metrics. The Collector (ticket 04, not built) should report skipped Sources too. (Raised by ticket 10.) DONE in ticket 04: optional `Capabilities.unavailable_sources` (source, reason), shown by `describe_node`.
- `GET /v1/compare` (added by ticket 10) scans raw Samples over the whole window; use rollups for long windows. (Raised by ticket 10.) NOT DONE in 10-finish, because it is not a small change. (1) `p95` is exact by contract (`NodeMetricStats`), and the rollups keep only avg/min/max/sum/count, so a rollup mode needs a contract change: a nullable or approximate `p95` plus a field saying which mode was used, followed through the MCP models. (2) Window edges rarely fall on bucket boundaries, so exact avg/min/max/count would need raw Samples at the edges stitched to 1m/1h buckets in the middle. Worth doing together with this: raw retention is 7 days, so a window longer than that today silently covers only the last 7 days of raw data.
- Ticket 04 (real Collector with hardware detection) is still not built. It is owner-written (🧑) and blocks nothing, but the demo needs it for the Mac/Linux real Node. DONE: `make collect`.
- Collector: a machine with both amdgpu and NVIDIA GPUs reports only amdgpu's `gpu.N.*` (NVML skipped with a reason, as both number from 0). Give NVML an index offset if it ever matters. (Raised by ticket 04.)
- `GET /v1/compare`: `metric: Annotated[str, MetricName, Query()]` drops MetricName's pattern, so a NUL byte reaches PostgreSQL (500). Schemathesis caught it once; use `Annotated[MetricName, Query()]` as `/metrics` does. (Raised by ticket 09.) FIXED in `4fe9a9d` (ticket 10-finish): a NUL byte, a space or an empty name now gives 422 (`test_compare_refuses_a_malformed_metric_name`, red before: one 500 and two 200s). The Schemathesis contract test passed 3 runs in a row: 13 passed each time.
- Ground truth: `power-spike` faults don't list `mem.used_pct`, which moves 22 → 38 % during the fault. (Raised by ticket 09.)
- `/v1/anomalies` serves every detector version; after a settings change, old and new Anomalies show side by side. Add a version filter or serve only the current one? (Raised by ticket 09.)
- `/v1/anomalies` returns every detector version together; consider filtering by version (default: current). (Raised by ticket 09.)
- Ticket 08 ground truth omits `mem.used_pct` for power-spike faults. (Raised by ticket 09.)
