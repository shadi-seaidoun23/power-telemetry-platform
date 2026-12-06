# Spec: Power & Telemetry Monitoring Platform — MVP

**Status:** ready-for-agent
**Target:** MVP done by 2026-12-20 (about 22 hours at 10–12 h/week)
**Glossary:** `GLOSSARY.md` · **ADRs:** `docs/adr/0001`–`0003` · **Research:** `.scratch/research/`

## Problem Statement

I want to understand what my machines' hardware is doing (power, clocks, temperatures, utilisation) across several **Nodes**, and to ask questions like "why did node-3's power spike at 2pm?" in plain English. Today that means running `nvidia-smi`, reading sysfs by hand and lining up timestamps in my head, on one machine at a time, with no history.

As a portfolio piece, it also has to prove software engineering beyond scripting: API design, a reliable data pipeline, time-series schema design, testing at several levels, CI, and observability of the platform itself. Only public tools, public documentation and my own hardware may be used.

## Solution

A small monitoring platform that runs with one command:

- A **Collector** on each **Real node** detects which **Sources** the machine has (its **Capabilities**), reads them once a second, and pushes batched **Samples** to the platform, holding data on disk while the platform is unreachable.
- A **Simulated node** program generates realistic Samples and planned **Injected faults** for any number of Nodes, so the platform can be shown at fleet scale and the detector can be scored.
- A versioned ingestion and read API stores Samples in TimescaleDB, with rollups and retention.
- A detector job finds **Anomalies**; process snapshots let the platform estimate **Attribution**.
- An MCP server exposes this to an AI agent (Claude Desktop or Claude Code), which can investigate and write an **Incident summary**.
- A minimal web dashboard shows Nodes, power over time and Anomalies.

## User Stories

### Operator running the platform
1. As an operator, I want to start the whole platform with one command, so that setup takes minutes, not an afternoon.
2. As an operator, I want to install a Collector on a Linux Node and have it find the available Sources by itself, so that I don't configure each machine by hand.
3. As an operator, I want the Collector to keep working when a Source is missing or unreadable (no GPU, CPU energy counter not readable without permission), so that one missing Source doesn't stop the others.
4. As an operator, I want a clear log line saying which Sources were detected, which were skipped and why, so that I can fix permissions.
5. As an operator, I want each Node to authenticate with its own token, so that a stray process can't write data as another Node.
6. As an operator, I want the Collector to keep data on disk while the API is down and send it later, so that a restart or network blip doesn't leave gaps.
7. As an operator, I want the on-disk buffer capped, dropping the oldest data first and counting what was dropped, so that a long outage can't fill the disk.
8. As an operator, I want sampling interval and batch thresholds configurable, so that I can trade freshness against load.
9. As an operator, I want to start N Simulated nodes with a chosen scenario, so that I can show and test the platform with more machines than I own.
10. As an operator, I want the platform to report its own health, readiness and metrics, so that I can tell whether the monitoring system itself is healthy.
11. As an operator, I want structured JSON logs with request and Node IDs, so that I can trace one batch through the system.
12. As an operator, I want raw Samples kept 7 days, 1-minute rollups 90 days and 1-hour rollups a year, so that storage stays bounded while history stays useful.

### Engineer investigating hardware behaviour
13. As an engineer, I want to list all Nodes with their Capabilities and last-seen time, so that I know what is reporting and what has gone quiet.
14. As an engineer, I want to fetch a metric for a Node over a time range at raw, 1-minute or 1-hour resolution, so that both zoomed-in and long views are fast.
15. As an engineer, I want to compare a metric across Nodes over a window, so that I can spot the outlier machine.
16. As an engineer, I want Anomalies detected automatically per Node and metric, so that I don't have to stare at charts.
17. As an engineer, I want to see the top processes on a Node around a given time, so that I can connect a spike to a workload.
18. As an engineer, I want an estimated per-process share of a Node's power over a window, clearly labelled as an estimate, so that I don't mistake it for a measurement.
19. As an engineer, I want workloads ranked by energy per unit of CPU time, so that I can see which is least power-efficient.
20. As an engineer, I want a dashboard listing Nodes, a power chart per Node and recent Anomalies, refreshing every few seconds, so that I can watch the fleet live.

### AI agent user (via an MCP client)
21. As an agent user, I want to ask in plain English what a Node was doing at a given time, so that I don't have to write queries.
22. As an agent user, I want the agent to know each Node's Capabilities, so that it doesn't ask for metrics a Node cannot report.
23. As an agent user, I want the agent to find Anomalies in a window and pull the events and processes around them, so that it can explain likely causes.
24. As an agent user, I want a ready-made prompt that produces a short Incident summary with its evidence, so that summaries are consistent.
25. As an agent user, I want tool results to be typed and structured, so that the agent's answers rest on exact numbers, not parsed text.
26. As an agent user, I want the agent to see exactly the data the public API serves, so that its answers match what the dashboard shows.

### Portfolio reviewer / interviewer
27. As a reviewer, I want OpenAPI docs for a versioned API, so that I can judge the API design at a glance.
28. As a reviewer, I want a README with an architecture diagram, measured throughput, p50/p99 latency, detector precision/recall and test coverage, so that the claims are backed by numbers.
29. As a reviewer, I want CI that lints, type-checks, tests and builds images on every push, so that I can see engineering discipline.
30. As a reviewer, I want a 2-minute demo and a GIF, so that I can see it work without running it.
31. As a reviewer, I want ADRs explaining the non-obvious choices, so that I can see the reasoning behind the trade-offs.

## Implementation Decisions

### Modules
- **Contracts**: shared Pydantic models for every API request and response (Samples batch, Node registration, Capabilities, metric series, Anomaly, Attribution). The single source of the API contract; the API, Collector, Simulated nodes and MCP server all import it.
- **Ingestion & read API** (FastAPI): all `/v1` endpoints, token auth for writes, health/readiness/metrics endpoints.
- **Storage**: TimescaleDB schema and migrations (ADR-0001), narrow Sample table (ADR-0002).
- **Detector**: a separate job that runs every minute.
- **Edge sender**: a shared library used by both the Collector and Simulated nodes for batching, retries with exponential backoff and jitter, and the capped disk spool. Simulated nodes therefore exercise the same delivery path as real ones.
- **Collector**: Source probes behind one interface (probe → Capabilities; read → Samples). Sources: psutil (CPU %, memory, per-process CPU), powercap CPU energy counters (energy delta per interval converted to watts, wraparound corrected with the counter's max range), hwmon temperatures (coretemp, k10temp), amdgpu hwmon (power, clocks, temperature, busy %; probe both average and input power files), NVML via `nvidia-ml-py` when present. Each Source reads under a configurable root folder (default `/sys`).
- **Simulated nodes**: scenarios `idle`, `steady-load`, `power-spike`, `thermal-throttle`, `goes-offline`; `--nodes N`; writes an Injected-fault ground-truth file.
- **MCP server**: separate stdio process using the official `mcp` Python SDK v2 (`MCPServer`; pin `mcp>=2,<3`). Calls the public API only (ADR-0003). Makes no LLM calls.
- **Web dashboard**: React + Vite + TypeScript + Recharts, polling every 5 s.

### Data model
- **nodes**: node ID, display name, kind (real/simulated), hashed token, Capabilities (structured), registered-at, last-seen-at.
- **metrics** (catalog): metric ID, name (e.g. `cpu.package.power_w`, `gpu.0.temp_c`), unit, Source.
- **samples** (hypertable on time): time, node ID, metric ID, value. Index on (node ID, metric ID, time desc). Compressed after 1 day, segmented by node and metric. Raw retention 7 days.
- **samples_1m / samples_1h**: continuous aggregates (avg, min, max, count) with 90-day and 1-year retention.
- **process_snapshots** (hypertable): time, node ID, pid, process name, CPU %, GPU % (nullable), rank.
- **anomalies**: ID, node ID, metric ID, start, end, peak z-score, peak value, baseline mean/std, detector version.
- Each Sample carries the time it was taken (by the Collector); the API records when its batch committed.

### API contract (`/v1`)
- `POST /v1/nodes/register` → Node ID and token (registration also updates Capabilities on restart).
- `POST /v1/ingest` (token auth) → accepts a batch of Samples and process snapshots; idempotent per batch ID, so a retried batch isn't stored twice. Rejects oversized batches with 413 and a malformed one with 422.
- `GET /v1/nodes`, `GET /v1/nodes/{id}`.
- `GET /v1/nodes/{id}/metrics?metric&start&end&resolution=raw|1m|1h`.
- `GET /v1/compare?metric&start&end`.
- `GET /v1/anomalies?start&end&node`.
- `GET /v1/nodes/{id}/processes?at&window`.
- `GET /v1/nodes/{id}/attribution?start&end` → per-process share with `estimate: true` and the method used.
- `GET /v1/efficiency?start&end` → workloads ranked by energy per CPU-second.
- `GET /healthz`, `GET /readyz` (checks DB), `GET /metrics` (Prometheus text format: ingest counts, Samples per minute, request latency, end-to-end latency histogram).

### MCP tools (all return Pydantic models as structured output)
- `list_nodes()`, `describe_node(node)`, `get_metrics(node, metric, start, end, resolution)`, `compare_nodes(metric, window)`, `find_anomalies(window, node?)`, `get_events_around(node, timestamp, window)` (Anomalies, top processes and Attribution together), `get_power_efficiency(window)`.
- Prompt `incident_summary(node, timestamp)` guides the client LLM to gather evidence with the tools and write a short Incident summary.

### Anomaly detection
- Rolling z-score per (Node, metric) over the 1-minute rollups with a configurable window and threshold; consecutive points above threshold merge into one Anomaly. Versioned so that results can be compared across detector changes.
- Scored by matching Anomalies to Injected faults by time overlap: precision, recall, and detection delay.

### Attribution
- Power over the window is split across processes in proportion to their CPU-time share (GPU share where available). Always returned with `estimate: true` and the method name; no Source gives per-process watts.

### Failure modes and handling
- **API down / network loss:** edge sender retries with backoff and jitter; batches go to the disk spool; when the spool is full, the oldest data is dropped and counted.
- **Duplicate delivery after retry:** idempotent ingest by batch ID.
- **Source unreadable or missing:** probe marks it unavailable with a reason; other Sources continue.
- **Counter wraparound:** corrected with the counter's max range; negative deltas never stored.
- **Clock skew:** Samples keep Collector time; API logs and counts batches whose time is far ahead of server time.
- **Node goes offline:** last-seen time stops moving; `list_nodes` and the dashboard show it as stale after a configurable threshold.
- **DB unavailable:** `/readyz` fails, ingest returns 503, and Collectors spool.
- **Oversized or malformed batch:** 413 / 422 with a clear error body; Collector logs and drops that batch.

### Config & ops
- Environment-based config with typed settings; one Docker Compose file for the platform; a Makefile as the single entry point (`make up`, `make test`, `make demo`).
- uv workspace monorepo: services (API, detector, MCP server), edge programs (Collector, Simulated nodes), shared contracts package, web app, deploy files. The edge folder is named so that "agent" only ever means the AI agent.

## Testing Decisions

- A good test drives external behaviour through a seam and asserts on what comes out, not on internal calls. No test reaches into private functions when the same behaviour is visible through the API.
- **Seam 1 — the `/v1` API:** integration tests run against a real TimescaleDB via Testcontainers (`PostgresContainer` with the pinned Timescale image; smoke-test this pairing first, as it is not a documented example). Storage, rollups, retention, Attribution and Anomalies are verified through API responses. Schemathesis checks the API against its own OpenAPI document.
- **Seam 2 — Source root folder:** Collector tests build fake sysfs trees (counter wraparound, permission denied, no GPU, amdgpu with only one of its power files) and run on macOS and CI.
- **Seam 3 — MCP in-memory client:** each tool is called through the in-memory MCP client against a running API with seeded data.
- **Seam 4 — Simulated nodes as ground truth:** the detector is scored against Injected faults; the score is reported, not asserted at a fixed number, except a minimum recall on the `power-spike` scenario.
- Property-based tests (Hypothesis) for counter wraparound maths and spool ordering/capping.
- Web: Vitest for the data-formatting logic only.
- CI (GitHub Actions, ubuntu-latest): ruff, mypy `--strict`, pytest with an 80% coverage gate on Python services, Schemathesis, Docker image builds.
- No prior art exists in the repo yet; ticket 01 sets the patterns the rest follow.

## Out of Scope

- Alerts and notifications (M2).
- Load test beyond what `--nodes N` gives for free, and its written report (M2).
- Stored Incident summaries, dashboard polish, AMD SMI library support (M2).
- Go Collector, gRPC transport, cloud deploy, ML anomaly detection (M3).
- User accounts, login, multi-tenant access, TLS termination.
- macOS power readings (`powermetrics` needs superuser); the Collector on macOS reports psutil data only.
- Any employer-internal tool, code, data, test name, feature name or threshold.

## Further Notes

- The owner hand-writes the tickets marked `ready-for-human` (schema and ingest, Collector Sources, reliable delivery, downsampling and retention, detector) because those are the parts interviewers will probe; the rest go to agents and are reviewed by the owner.
- If time runs short, the dashboard (ticket 13) moves to M2 first; the pipeline stays whole.
- The CPU energy counter is root-only since CVE-2020-8694; the README documents a udev rule granting a group read access rather than running the Collector as root. AMD Zen needs kernel 5.11+.
