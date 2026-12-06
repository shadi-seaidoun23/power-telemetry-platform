# 07: Process snapshots and Attribution

**What to build:** Each interval, edge programs send the top 5 processes by CPU (and GPU where available) alongside Samples. The API stores them and can show the processes around a moment, an estimated per-process share of power over a window, and workloads ranked by energy per CPU-second. Every Attribution result says it is an estimate and names its method.

**Blocked by:** 03

**Status:** ready-for-agent

- [ ] Ingest accepts process snapshots in the same batch; they are stored in a `process_snapshots` hypertable
- [ ] `GET /v1/nodes/{id}/processes?at&window` returns the top processes around that time
- [ ] `GET /v1/nodes/{id}/attribution?start&end` splits power by CPU-time share (GPU share where available) and returns `estimate: true` plus the method name
- [ ] `GET /v1/efficiency?start&end` ranks workloads by energy per CPU-second
- [ ] Simulated nodes send plausible process snapshots that match their scenario (e.g. a named workload during a power spike)
- [ ] Integration tests verify Attribution sums to the window's total power within rounding
