# PLAN: Power & Telemetry Monitoring Platform with an AI Agent (MCP)

A small but real monitoring platform for power and telemetry from several **Nodes**, with an MCP server so an AI agent can investigate what the hardware did, in plain English.

- **Spec:** `.scratch/mvp/spec.md` (user stories, API contract, data model, failure modes, testing decisions)
- **Tickets:** `.scratch/mvp/issues/01–14`
- **Vocabulary:** `GLOSSARY.md` · **Decisions:** `docs/adr/` · **Research:** `.scratch/research/`
- **Rule:** personal project. Public tools, public docs and the owner's own hardware only. Nothing from the owner's employer.

---

## 1. Decisions made (planning interview, 2026-12-06)

| # | Question | Decision |
|---|---|---|
| Q1/Q8 | Hardware | The **Collector** detects available **Sources** at startup and reports **Capabilities**; the MCP server only reads the API (ADR-0003). Fleet scale comes from **Simulated nodes**; real data from any Linux machine available, psutil-only on macOS. |
| Q2 | Time | ~10–12 h/week; MVP by **2026-12-20**; M2/M3 in January. |
| Q3 | Agent | Tools-only MCP server used from Claude Desktop / Claude Code. No LLM calls in the server. |
| Q4 | Collector language | Python (typed, tested package). Go port is an M3 option. |
| Q5/Q17 | Frontend | Minimal React + Vite + TS + Recharts page, 5 s polling. First thing cut to M2 if time runs short. |
| Q6 | Emphasis | Pipeline engineering is the core; MCP is the standout feature. |
| Q7 | Repo | Public GitHub repo (to be created once `gh` is installed and logged in). |
| Q9 | Transport | HTTP/JSON batches to versioned `/v1`; retries + disk spool. gRPC is an M3 option. |
| Q10 | Database | TimescaleDB `2.32.2-pg18` (ADR-0001). |
| Q11 | Schema | Narrow Samples + metric catalog (ADR-0002). |
| Q12 | Sampling | 1 Hz; flush every 5 s or 500 Samples. |
| Q13 | Workloads | Top-5 process snapshots per interval; Attribution always labelled an estimate. |
| Q14 | Anomalies | Detector job every minute, rolling z-score on 1-minute rollups, stored in a table. |
| Q15 | MCP transport | Separate stdio process calling the public API. |
| Q16 | Simulated nodes | 5 scenarios + ground-truth file of **Injected faults**. |
| Q18 | Auth | Per-Node token, stored hashed; reads open on localhost. |
| Q19 | Scope | MVP / M2 / M3 as below. |
| Q20 | Who builds | Mixed: 🧑 tickets hand-written by the owner, the rest by agents with owner review. |
| Q21 | Retention | Raw 7 d (compressed after 1 d), 1-min 90 d, 1-h 1 y. |
| Q22 | MCP tools | 7 tools + `incident_summary` prompt. |
| Q23 | Repo layout | uv workspace monorepo + Makefile. |
| Q24 | Testing | pytest + Hypothesis, Testcontainers, Schemathesis, in-memory MCP client, Vitest; 80% gate. |
| Q25 | Latency | End-to-end = Sample taken → batch committed, as a histogram on `/metrics`. |

---

## 2. Scope

### MVP (by 2026-12-20)
**In:** Collector with hardware detection (psutil, CPU energy counters, hwmon, amdgpu, NVML check) · shared edge sender with batching, retries and disk spool · Simulated nodes with 5 scenarios · `/v1` ingest + read API with OpenAPI · TimescaleDB schema, rollups, compression, retention · anomaly detector + precision/recall script · process snapshots + Attribution · MCP server (7 tools, 1 prompt) · minimal dashboard · Docker Compose, Makefile · CI with lint, types, unit/integration/contract tests, image builds · platform health, readiness, metrics and JSON logs · README with measured numbers.
**Out:** alerts, load-test report, stored Incident summaries, AMD SMI, Go, gRPC, cloud, ML, user accounts, TLS.

### M2 (January)
Alerts via webhook · load test to 50+ Nodes with a written report (throughput, p99, DB size) · stored Incident summaries · dashboard polish (time range picker, Node comparison) · AMD SMI Source.

### M3 (pick one or two)
Go Collector (and an honest comparison with the Python one) · gRPC transport · cloud deploy on one small VM · ML anomaly detection (isolation forest) scored against the z-score detector.

---

## 3. Tech stack

| Area | Choice | Rejected alternative and why |
|---|---|---|
| Collector | Python 3.12+, psutil, `nvidia-ml-py` | Go: NVML/AMD SMI bindings need cgo, losing the single-binary benefit; slower for a 2-week MVP |
| Transport | HTTP/JSON batches | gRPC: harder to debug and load-test; less visible in OpenAPI |
| API | FastAPI + Pydantic v2 | — |
| Database | TimescaleDB | Plain Postgres + pg_partman (rebuild rollups by hand); InfluxDB/VictoriaMetrics (hide schema design); Prometheus (pull model) |
| Anomalies | Rolling z-score job | Query-time computation: nothing stored for alerts or scoring |
| MCP | Official `mcp` SDK v2 (`MCPServer`), stdio | `fastmcp` (separate project, don't mix); HTTP transport (M3) |
| Frontend | React + Vite + TS + Recharts | Grafana: fast but shows little of the owner's own work |
| Tooling | uv workspace, ruff, mypy `--strict`, Make | — |

---

## 4. Architecture

```
 Real node                          Simulated nodes (xN)
 ┌──────────────────────────┐       ┌──────────────────────────┐
 │ Collector                │       │ scenarios + Injected     │
 │  probe Sources → Caps    │       │ faults (ground truth)    │
 │  read 1 Hz → Samples     │       │                          │
 │  edge sender: batch,     │       │  same edge sender        │
 │  retry+jitter, disk spool│       │                          │
 └────────────┬─────────────┘       └────────────┬─────────────┘
              │  HTTPS/JSON POST /v1/ingest (Node token)
              ▼                                  ▼
        ┌───────────────────────────────────────────────┐
        │ Ingestion & read API (FastAPI, /v1, OpenAPI)   │
        │ /healthz /readyz /metrics · JSON logs          │
        └───────┬──────────────────────────▲────────────┘
                │ SQL                      │ HTTP /v1 (reads)
                ▼                          │
        ┌────────────────────┐    ┌────────┴─────────┐   ┌──────────────┐
        │ TimescaleDB         │◄──│ Detector job (1m) │   │ Web dashboard │
        │ samples (hyper)     │   └──────────────────┘   │ React, 5 s    │
        │ samples_1m / _1h    │                          └──────┬───────┘
        │ process_snapshots   │    ┌──────────────────┐         │
        │ anomalies, nodes    │    │ MCP server (stdio)│─────────┘ both read /v1
        └────────────────────┘    └────────┬─────────┘
                                           ▼
                                Claude Desktop / Claude Code
```

### Data model (sketch)
```
nodes(id, name, kind real|simulated, token_hash, capabilities jsonb, registered_at, last_seen_at)
metrics(id, name e.g. 'cpu.package.power_w', unit, source)
samples(time, node_id, metric_id, value)            -- hypertable; idx (node_id, metric_id, time desc)
samples_1m / samples_1h(bucket, node_id, metric_id, avg, min, max, count)   -- continuous aggregates
process_snapshots(time, node_id, pid, name, cpu_pct, gpu_pct null, rank)    -- hypertable
anomalies(id, node_id, metric_id, start, end, peak_z, peak_value, baseline_mean, baseline_std, detector_version)
ingest_batches(batch_id, node_id, committed_at)     -- idempotency
```

### API endpoints (`/v1`)
`POST /nodes/register` · `POST /ingest` · `GET /nodes` · `GET /nodes/{id}` · `GET /nodes/{id}/metrics?metric&start&end&resolution=raw|1m|1h` · `GET /compare?metric&start&end` · `GET /anomalies?start&end&node` · `GET /nodes/{id}/processes?at&window` · `GET /nodes/{id}/attribution?start&end` · `GET /efficiency?start&end` · plus `/healthz`, `/readyz`, `/metrics`.

### MCP tools (inputs → structured outputs)
| Tool | Input | Output |
|---|---|---|
| `list_nodes` | — | `[{id, name, kind, last_seen, stale}]` |
| `describe_node` | `node` | `{id, capabilities:[{source, metrics, available, reason}], last_seen}` |
| `get_metrics` | `node, metric, start, end, resolution` | `{unit, resolution, points:[{t, avg, min, max}]}` |
| `compare_nodes` | `metric, window` | `[{node, avg, p95, max}]` ranked |
| `find_anomalies` | `window, node?, detector_version?` | `[{node, metric, start, end, peak_z, peak_value, detector_version}]` |
| `get_events_around` | `node, timestamp, window` | `{anomalies, top_processes, attribution{estimate:true, method, shares}}` |
| `get_power_efficiency` | `window` | `[{workload, energy_j, cpu_s, j_per_cpu_s}]` ranked |
| prompt `incident_summary` | `node, timestamp` | guidance for the client LLM to gather evidence and write a short Incident summary |

### Failure modes
API down → retry with backoff and jitter, then disk spool · spool full → drop oldest, count it · duplicate after retry → idempotent batch ID · Source missing/denied → marked unavailable with reason, others continue · counter wraparound → corrected with max range · clock skew → logged and counted · Node offline → stale flag · DB down → `/readyz` 503, ingest 503, Collectors spool · bad batch → 413/422. Details in the spec.

---

## 5. Repo structure

```
.
├── services/
│   ├── api/            FastAPI app, migrations
│   ├── detector/       anomaly job + scoring script
│   └── mcp_server/     stdio MCP server
├── edge/
│   ├── collector/      Sources + probe
│   ├── simulator/      Simulated nodes + scenarios
│   └── sender/         shared batching, retry, spool
├── packages/contracts/ shared Pydantic models (API contract)
├── web/                React dashboard
├── deploy/             docker-compose.yml, Dockerfiles, udev rule example
├── docs/adr/           decisions
├── .github/workflows/  CI
├── GLOSSARY.md · PLAN.md · README.md · CLAUDE.md
├── pyproject.toml      uv workspace root
└── Makefile            up · down · test · lint · demo · score · latency
```
Config: typed settings from environment variables with `.env.example`; no secrets committed.

**README contents:** pitch · GIF · architecture diagram · quickstart (`make up`, `make demo`) · numbers table · Claude Desktop setup + example questions · hardware notes (udev rule, kernel 5.11+ for AMD Zen, macOS limits) · ADR links · testing approach · personal-project note.

---

## 6. Testing and CI

| Level | Tool | What |
|---|---|---|
| Unit / property | pytest + Hypothesis | counter wraparound, spool ordering and cap, z-score merging |
| Collector | fake sysfs trees under a configurable root | permission denied, no GPU, amdgpu variants |
| Integration | Testcontainers + Timescale image | ingest → storage → rollups → read API, Attribution, Anomalies |
| Contract | Schemathesis | API vs its own OpenAPI |
| MCP | in-memory MCP client | every tool against seeded data |
| Detector quality | simulator ground truth | precision, recall, detection delay |
| Web | Vitest | data formatting |

CI (GitHub Actions, ubuntu-latest): ruff → mypy `--strict` → pytest with 80% coverage gate → Schemathesis → Docker image builds.

---

## 7. Metrics for the resume (measure, don't estimate)

| Metric | How it's measured |
|---|---|
| Samples ingested per minute | `/metrics` counter, read by `make latency` during a fixed-size simulator run |
| End-to-end latency p50/p99 | histogram (Sample taken → batch committed) on `/metrics` |
| Number of Nodes | Simulated + real Nodes in the measured run (M2 pushes to 50+) |
| Anomaly precision/recall | `make score` against Injected faults |
| Data loss during outage | stop API for N minutes; compare sent vs stored Samples |
| Test coverage | CI coverage report |
| Setup time | clean clone → `make up` healthy, timed |

Only numbers produced by these commands go in the README or on the resume.

---

## 8. MVP tickets (`.scratch/mvp/issues/`)

| # | Ticket | Blocked by | Who |
|---|---|---|---|
| 01 | Walking skeleton | — | agent |
| 02 | First Sample end to end | 01 | agent (owner changed 2026-12-06) |
| 03 | Node registration and Capabilities | 02 | agent |
| 04 | Real Collector with hardware detection | 03 | 🧑 |
| 05 | Reliable delivery | 02 | 🧑 |
| 06 | Downsampling and retention | 02 | 🧑 |
| 07 | Process snapshots and Attribution | 03 | agent |
| 08 | Simulated-node scenarios | 03 | agent |
| 09 | Anomaly detector | 06, 08 | 🧑 |
| 10 | MCP server | 07, 09 | agent |
| 11 | Platform observability | 02 | agent |
| 12 | Contract tests and CI hardening | 03 | agent |
| 13 | Dashboard | 09 | agent |
| 14 | Demo and README | 10, 11, 13 | agent |

Critical path: 01 → 02 → 03 → 08 → 09 → 10 → 14. After 02, tickets 03, 05, 06 and 11 can run in parallel.

---

## 9. Demo script (2 minutes) and GIF plan

**Script** (about 5 minutes live, measured in ticket 14; a 2-minute recording cuts the two waits)
1. *(0:00)* `make demo COLLECTOR=1`. The platform and five Simulated nodes start; one real Collector (the laptop) joins. It returns after about 30 s; show the Collector's startup log: Sources found and skipped, with reasons.
2. *(0:30)* Dashboard: six Nodes, live power charts.
3. *(about 1:30, wait)* node-3 plays its `power-spike` scenario, a minute after `make demo` returned.
4. *(about 3:30, wait)* About 2 minutes after the spike began (the detector runs once a minute and waits for each minute to close), the Anomaly appears as a shaded span.
5. *(3:40)* In Claude Desktop: "Why did node-3's power spike just now?" The agent calls `find_anomalies` → `get_events_around` and answers with the workload and an estimated share.
6. *(4:10)* "Write an incident summary" via the `incident_summary` prompt.
7. *(4:30)* `make demo-outage`: the API is down for 20 s, the Nodes spool, then deliver; the gap fills in and the dropped counter stays at 0. Close on the README numbers table.

**GIF (≈20 s, for the top of the README):** dashboard with the spike appearing (6 s) → Claude Desktop asking the question and the tool calls expanding (10 s) → the Incident summary (4 s). Record at 1280×720, keep under 5 MB.

---

## 10. System-design interview questions this prepares you for

- Design a metrics/telemetry ingestion system for 10k machines. Where are the bottlenecks, and how does it scale?
- Push vs pull for metrics; why not Prometheus here?
- How do you handle a client offline for an hour? Backpressure, spool sizing, ordering, at-least-once delivery and idempotency.
- Narrow vs wide time-series schema; indexing; how compression and continuous aggregates work; choosing retention.
- How do you guarantee an API change doesn't break old Collectors? (Versioning, contract tests.)
- How do you measure end-to-end latency honestly, and what skews it (clock skew)?
- Detecting anomalies without labels; how do you evaluate a detector (precision/recall on Injected faults)?
- Why does the MCP server go through the API instead of the DB? Trade-offs of putting an LLM agent on top of production data.
- How would you make this multi-tenant, add auth, or deploy it to the cloud?
- What would you change to go from 1 machine to 1,000? (Batch sizes, DB write throughput, horizontal API scaling, a queue in front of ingest.)
