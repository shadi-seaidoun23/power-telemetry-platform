# Power & Telemetry Monitoring Platform

A small but real monitoring platform for power and telemetry from several machines (**Nodes**),
with an MCP server so an AI agent can investigate what the hardware did, in plain English. A
Collector on each Node detects which Sources it has (CPU energy counters, hwmon sensors,
AMD and NVIDIA GPUs, psutil), reads them once a second and ships batches over HTTP with
retries and a disk spool. A FastAPI service stores them in TimescaleDB with rollups,
compression and retention. A detector job flags Anomalies, which are scored against Simulated
nodes that inject known faults. A React dashboard and a tools-only MCP server both read the
same versioned `/v1` API, so Claude Desktop can answer "why did node-3's power spike?" with the
workload behind it and an estimated share of the energy.

![Dashboard: one Node's CPU package power over an hour, with its power spikes shaded as Anomalies and the fleet's Anomaly list below](docs/img/dashboard-anomalies-1h.png)

*Dashboard with 6 Simulated nodes: power spikes on one Node, shaded where the detector flagged
them. The demo GIF is not recorded yet; its plan is under [Demo](#gif-recording-pending).*

**Personal project.** It is built only from public tools, public documentation and the owner's
own hardware. Nothing here comes from the owner's employer: no internal tools, code, data or
specs.

## Numbers

Every number below comes from a command run on 2026-12-07 on one Mac (Apple M1, 8 cores,
8 GB RAM, macOS 15.5, Docker Desktop capped at 4 GB), named next to it. None is a target. The latency quantiles are
the one approximation: they are read off histogram buckets, as Prometheus does (see that row).

| Metric | Measured | Command and how |
|---|---|---|
| Samples ingested per minute | **5,970** | `make up`, then `make simulate NODES=20 SCENARIO=all DURATION=300 SEED=7`; `make latency` 4.5 min in (the API's `ptp_ingest_samples_per_minute`: Samples stored in the last 60 s). 20 Nodes × 5 metrics × 1 Hz is 6,000 at most |
| End-to-end latency p50 / p99 | **≈ 3.2 s / ≈ 6.2 s** | Same run, `make latency` (3.208 s / 6.229 s): interpolated inside the `ptp_ingest_end_to_end_latency_seconds` histogram (Sample taken on the Node → its batch committed) over all 26,530 Samples so far. Its buckets are 0.25 s wide from 0.5 s to 10 s, so each quantile is within 0.25 s of the true value. Most of it is the sender's 5 s batching interval (`PTP_BATCH_INTERVAL_S`), by design |
| Nodes | **20** Simulated (load run); **5 Simulated + 1 real** (this Mac, psutil only) in the demo | The runs above and below |
| Detector precision / recall | **0.94 / 1.00**, median delay **39 s** | `make score` (seed 7): 10 Simulated nodes (2 per scenario), 100 simulated minutes, 12 scored Injected faults, all detected; 3 false positives in 51 Anomalies. power-spike 0.97 / 1.00 (42 s), thermal-throttle 1.00 / 1.00 (36 s) |
| Spike → Anomaly in the live demo | **about 2 min** | `make demo`: node-3's power passed 60 W at 12:04:40 UTC, and its Anomaly was stored at 12:06:42 (`anomalies.detected_at`). The detector runs every minute and waits for a minute to close |
| Data lost during a 20 s API outage | **0 Samples** | `make demo-outage` during `make demo`: every sender reported 0 dropped, and each of the 6 Nodes has 120 of 120 seconds stored for the 2 minutes around the outage (`GET /v1/nodes/{id}/metrics?resolution=raw`) |
| Test coverage | **93.1 %** (293 tests) | CI's `checks` job on commit `4218003` (93.11 %; the job summary prints it): pytest with branch coverage over the Python packages (unit, Hypothesis, Testcontainers integration, Schemathesis, MCP in-memory client). Dashboard coverage: not yet measured |
| Setup time | **13 s** (images already pulled and built); **29 s** first build | `time make up` in a fresh `git clone` until every service is healthy. The 29 s run was the first build of the API, detector and dashboard images on this machine; the TimescaleDB image was already pulled, and the Python, Node and nginx base layers may have been in Docker's cache. Download time for those images is not counted |
| Dashboard rendering | 1 h view: p99 frame **16.8 ms**; 15 min raw view: one **50–65 ms** task per 5 s refresh | Headless Chrome over CDP with 6 Simulated nodes, 30 s per view (details in ticket 13's notes, `.scratch/mvp/issues/13-dashboard.md`) |

Linux run (2026-12-07): the Collector ran as a non-root user for 60 s in a Linux container
(`--pid=host`) on Docker Desktop's VM (kernel 7.0.14-linuxkit, aarch64). It found psutil
(`cpu.util_pct`, `mem.used_pct`; no `cpu.freq_mhz`, as psutil reports none there) and skipped
powercap, hwmon, amdgpu and NVML with reasons; that VM has no `/sys/class/powercap` or
`/sys/class/hwmon` and an empty `/sys/class/drm`. All 120 Samples were stored; the collector
tests pass there (32).

Not yet measured: a load test past 20 Nodes (M2), database size per Node-day, and the
powercap, hwmon, amdgpu and NVML Sources on real x86 or GPU hardware.

## Architecture

```
 Real node                          Simulated nodes (xN)
 ┌──────────────────────────┐       ┌──────────────────────────┐
 │ Collector                │       │ scenarios + Injected     │
 │  probe Sources → Caps    │       │ faults (ground truth)    │
 │  read 1 Hz → Samples     │       │                          │
 │  edge sender: batch,     │       │  same edge sender        │
 │  retry+jitter, disk spool│       │                          │
 └────────────┬─────────────┘       └────────────┬─────────────┘
              │  HTTP/JSON POST /v1/ingest (Node token)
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

| Part | Where | Notes |
|---|---|---|
| Collector | `edge/collector` | Source probing, CPU energy counter wraparound, Linux setup: [edge/collector/README.md](edge/collector/README.md) |
| Edge sender | `edge/sender` | batching (5 s or 500 Samples), retry with backoff and jitter, disk spool (oldest dropped past the cap, counted), idempotent batch IDs |
| Simulated nodes | `edge/simulator` | 5 scenarios (`idle`, `steady-load`, `power-spike`, `thermal-throttle`, `goes-offline`) and a ground-truth file of Injected faults |
| API | `services/api` | FastAPI + Pydantic v2, OpenAPI at `/docs`, Prometheus `/metrics`, JSON logs |
| Detector | `services/detector` | rolling z-score on 1-minute rollups, every minute; `make score` |
| MCP server | `services/mcp_server` | 7 tools + `incident_summary` prompt, stdio, no LLM calls: [services/mcp_server/README.md](services/mcp_server/README.md) |
| Dashboard | `web` | React + Vite + TS + Recharts, 5 s polling |
| Contracts | `packages/contracts` | Pydantic models shared by every part |

Design decisions are recorded as ADRs:
[0001 TimescaleDB for Sample storage](docs/adr/0001-timescaledb-for-samples.md) ·
[0002 Narrow Sample schema](docs/adr/0002-narrow-sample-schema.md) ·
[0003 The Collector detects hardware; the MCP server reads only the API](docs/adr/0003-collector-detects-mcp-reads-api.md).
Vocabulary (Node, Source, Capabilities, Sample, Injected fault, Anomaly, Attribution) is in
[GLOSSARY.md](GLOSSARY.md).

## Quickstart

Needs Docker (with Compose) and [uv](https://docs.astral.sh/uv/). Node.js is needed only for
`make web-dev`.

```sh
git clone <this repo> && cd power-telemetry-platform
make up                                   # TimescaleDB, API, detector, dashboard; waits until healthy
make simulate NODES=5 SCENARIO=all DURATION=300   # five Simulated nodes for 5 min
make collect DURATION=60                  # this computer as a real Node (psutil only on macOS)
make latency                              # p50/p99 end-to-end latency and Samples per minute
make down                                 # stop; `make down V=1` also deletes the data
```

- Dashboard: http://127.0.0.1:8080 · API docs: http://127.0.0.1:8000/docs ·
  metrics: http://127.0.0.1:8000/metrics
- Settings (ports, retention, detector, sender) are in [.env.example](.env.example); copy it to
  `.env` to change them.
- `make test` runs what CI runs: ruff, mypy `--strict`, pytest (unit, property-based,
  Testcontainers integration, Schemathesis contract tests) with an 80 % coverage gate. Docker
  must be running. `make web-test` runs the dashboard's lint, Vitest and build.
- On Linux, the CPU energy counter is root-only by default; the Collector README has the udev
  rule that grants a group read access, and AMD Zen needs kernel 5.11+.

## Demo

```sh
make demo                 # platform + five Simulated nodes; prints what to open and ask
make demo COLLECTOR=1     # ... plus this computer's Collector as a real Node
make demo-outage          # stop the API for 20 s while the Nodes keep sampling
make demo-stop            # stop the Nodes and the platform, delete the demo data
```

`make demo` runs `make up`, then gives five Simulated nodes (`node-1` … `node-5`, one per
scenario) 30 minutes of normal history (`deploy/demo_history.py`), because the detector needs
15 one-minute points of baseline before it can flag anything. Then it starts them live in the
background for 30 minutes (`DEMO_MINUTES`) and prints the dashboard URL and three questions.
About a minute after `make demo` returns, `node-3` plays its `power-spike` (CPU package power
to about 110 W for 3 minutes, workload `blender`), `node-4` overheats and throttles, and
`node-5` loses its network for 3 minutes and spools. The detector flags the spike about
2 minutes after it starts (it runs once a minute and waits for each minute to close; measured
2 min 2 s below): a shaded span on node-3's chart and a row in the Anomaly list.

A verified run (2026-12-07, from a fresh clone, `make demo COLLECTOR=1`): `make demo` returned
after 30 s, with the platform healthy and 30 min of history played. The Collector logged `Source psutil found`
and skipped powercap, hwmon, amdgpu and NVML with reasons. node-3's spike started at
12:04:40 UTC and was an Anomaly at 12:06:42 (peak 110.9 W). node-4's throttling was flagged
a minute later. Calling the MCP tools the way Claude does, `find_anomalies` returned the
spike, and `get_events_around` named `blender` as the top process, with an estimated 91.6 % of
the 102 W (Attribution, `estimate: true`). `make demo-outage` then stopped the API for 20 s.
Each sender counted 4 failed sends and 0 dropped Samples, and all 6 Nodes have every second
stored. node-5 was in its own simulated outage then, and its spool of 47 batches drained a
minute later. `make demo-stop` left no processes, containers or volumes behind.

![Dashboard, 15 minute view: an ongoing Anomaly runs to the right edge of the chart](docs/img/dashboard-ongoing-anomaly-15m.png)

The demo script. Times are wall-clock from typing `make demo`, as measured in the run above;
it takes about 5 minutes live, so a 2-minute recording cuts the two waits (marked *wait*):

1. *(0:00)* `make demo COLLECTOR=1`. It returns after about 30 s; the output lists the
   Collector's Sources, found and skipped with reasons.
2. *(0:30)* Dashboard: six Nodes, live power charts.
3. *(about 1:30, wait)* node-3's CPU package power jumps from about 10 W to about 110 W, a
   minute after `make demo` returned.
4. *(about 3:30, wait)* About 2 minutes after the spike began, the detector flags it: a shaded
   span on node-3's chart and a row under Anomalies.
5. *(3:40)* In Claude Desktop: "Why did node-3's power spike just now?" The agent calls
   `find_anomalies`, then `get_events_around`, and answers with the workload and its estimated
   share.
6. *(4:10)* "Use the incident_summary prompt for node-3 at the start of that spike."
7. *(4:30)* `make demo-outage`: the API is down for 20 s, the Nodes spool, then deliver
   everything; the dropped counter stays at 0 and the chart has no gap (about 50 s in all).
   Close on the numbers table above.

### GIF (recording pending)

Not recorded yet: it needs Claude Desktop on screen. The plan (about 20 s, 1280×720, under
5 MB, for the top of this README):

| Shot | Length | What is on screen |
|---|---|---|
| 1 | 6 s | Dashboard, node-3 selected, 15 min range: the power line jumps from ~10 W to ~110 W and the amber Anomaly span appears (start `make demo` ~4 min before recording) |
| 2 | 10 s | Claude Desktop: type "Why did node-3's power spike just now?"; the `find_anomalies` and `get_events_around` tool calls expand; the answer names `blender` and its estimated share |
| 3 | 4 s | The `incident_summary` result for node-3 |

Record with any screen recorder at 1280×720, convert with
`ffmpeg -i demo.mov -vf "fps=12,scale=1280:-1:flags=lanczos" -loop 0 docs/img/demo.gif`,
and replace the comment at the top of this README with `![demo](docs/img/demo.gif)`.

## Ask the agent (Claude Desktop)

The MCP server is a stdio process that Claude Desktop starts. Add this to
`claude_desktop_config.json` (Settings → Developer → Edit Config), with absolute paths
(`which uv` shows uv's), then restart Claude Desktop:

```json
{
  "mcpServers": {
    "ptp-fleet": {
      "command": "/opt/homebrew/bin/uv",
      "args": [
        "run", "--directory", "/absolute/path/to/power-telemetry-platform",
        "python", "-m", "ptp_mcp"
      ],
      "env": { "PTP_API_URL": "http://127.0.0.1:8000" }
    }
  }
}
```

Claude Code: `claude mcp add --transport stdio --env PTP_API_URL=http://127.0.0.1:8000
ptp-fleet -- uv run --directory /absolute/path/to/power-telemetry-platform python -m ptp_mcp`.

Tools: `list_nodes`, `describe_node`, `get_metrics`, `compare_nodes`, `find_anomalies`,
`get_events_around`, `get_power_efficiency`, plus the `incident_summary` prompt. Inputs,
outputs and error behaviour: [services/mcp_server/README.md](services/mcp_server/README.md).

## Limits, stated honestly

- **Attribution is an estimate**, and the API and MCP tools label it so (`estimate: true`):
  - only the top 5 processes per snapshot are counted, so idle power is spread over them;
  - energy (`energy_j`) assumes the power Samples are evenly spaced;
  - `/v1/efficiency` runs one Attribution per Node.
- **Real hardware tested is one Mac**, where only psutil is available (CPU power on macOS
  needs root via `powermetrics`, out of scope). The Linux Sources (powercap, hwmon, amdgpu)
  are tested on fake sysfs trees and NVML with a fake library; the Collector has run on Linux only in
  an ARM VM with none of those sensors (see Numbers), and on no GPU machine. Fleet scale comes from Simulated nodes.
- **Detector scores are on simulated faults**, not real incidents. The default threshold was
  chosen on the same simulator.
- `/v1/anomalies` (and `find_anomalies`) return Anomalies from every detector version by
  default, so after changing detector settings old and new ones show side by side; each
  carries its `detector_version`, and `?detector_version=` (or the tool's `detector_version`)
  keeps to one.
- `GET /v1/compare` (and so `compare_nodes`) reads raw Samples, so it scans the whole window
  and covers at most the 7 days of raw data that retention keeps. A longer window silently
  covers only the last 7 days.
- A Simulated fleet runs in one thread, so a hung API stalls all its Nodes together.
- No TLS and no user accounts: reads are open on localhost, writes need a per-Node token.
- More open items: [.scratch/mvp/followups.md](.scratch/mvp/followups.md).

## Repository

```
edge/        collector, sender (batching, retries, spool), simulator
services/    api, detector, mcp_server
packages/    contracts (shared Pydantic models)
web/         dashboard
deploy/      Dockerfiles, docker-compose.yml, demo history script
docs/adr/    architecture decisions
.scratch/    plan, spec and tickets (PLAN.md is the overview)
```
