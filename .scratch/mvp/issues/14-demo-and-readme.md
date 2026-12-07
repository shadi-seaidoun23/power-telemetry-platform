# 14: Demo and README

**What to build:** `make demo` runs the 2-minute demo (see PLAN.md): it starts the platform and five Simulated nodes with a power spike, so the viewer sees the Anomaly on the dashboard and asks the agent about it. The README tells the story with measured numbers.

**Blocked by:** 10, 11, 13

**Status:** done (GIF recording pending)

- [x] `make demo` works from a clean checkout and prints what to do next
- [x] README: one-paragraph pitch, architecture diagram, quickstart, Claude Desktop setup, ADR links
- [x] README numbers table filled with real measured values: Samples ingested per minute, end-to-end p50/p99, Node count, detector precision/recall, test coverage, setup time
- [ ] README GIF recorded following the GIF plan in PLAN.md: plan written (shot list, timings, ffmpeg command in README "GIF (recording pending)"), recording pending (needs Claude Desktop on screen)
- [x] README states the personal-project rule (public sources and own hardware only)

## Comments

**2026-12-07, implementer (agent):** Built on `ticket/14-demo-readme`, with integration/mvp merged in up to `2d7185e` (tickets 10-finish and 13-finish).

What exists:
- **`make demo`** (Makefile) runs `make up`, then `deploy/demo_history.py`, which plays the five demo Nodes' last 30 min through the real `start_fleet` on fake time (no faults, same names/scenarios/seed as the live fleet) so the detector has its 15-point baseline. It then starts `python -m ptp_simulator --nodes 5 --name node --scenario idle,steady-load,power-spike,thermal-throttle,goes-offline --seed 7 --fault-start 60 --fault-duration 180 --fault-jitter 30` in the background for `DEMO_MINUTES` (30), with sender metrics on ports 9101-9105, and prints the dashboard URL and three questions. `COLLECTOR=1` also runs the Collector as a real Node and prints its found/skipped Sources. If `node-1` already exists, the history is not replayed. State (credentials, logs, pids, ground truth) goes in `DEMO_STATE` (`~/.local/state/ptp/demo`).
- **`make demo-outage`** stops the API container for `OUTAGE_S` (20) s, brings it back with `up --wait`, waits 20 s, and prints each Node's send failures, dropped Samples and spool depth.
- **`make demo-stop`** kills the background fleet and Collector, then runs `make down V=1`. It does not delete `DEMO_STATE`, because stale credentials are harmless: the sender re-registers when the new DB doesn't know the token.
- Tests: `deploy/tests/test_demo_history.py` (3; seam: `backfill()` at the HTTP boundary with a fake API). They check that every second of the last N minutes up to the last whole minute is played for node-1..5, that node-3 (power-spike) has no spike in its history, and that credentials are kept as `<dir>/<name>.json` for the live fleet. Each was red first (missing module). Mutation checks: the default fault schedule fails the no-spike test, and not flooring to the minute fails the timing test. `pyproject.toml`: `deploy` was added to pytest `testpaths` and `pythonpath`, and to the mypy `files` and `mypy_path`.
- **README.md**: pitch, dashboard screenshot (docs/img from 13), numbers table with the command for each number, architecture diagram and parts table, ADR links, quickstart, demo (with a verified run and the GIF plan), Claude Desktop/Code setup (links the MCP README), limits (the Attribution caveats from followups, Linux and GPU Sources untested on real hardware, `/v1/compare` raw-only and 7-day, all detector versions served, single-thread fleet), and the personal-project rule.

Measured (Apple M1, 8 GB, macOS 15.5, Docker capped at 4 GB; another agent's single Testcontainers DB was running during the demo run):
- `time make up` from a fresh clone: 29 s on the first build of the api, detector and web images (TimescaleDB already pulled); 13 s with the images built.
- `make simulate NODES=20 SCENARIO=all DURATION=300 SEED=7`, then `make latency` at 4.5 min: p50 3.538 s, p99 7.414 s over 27,100 Samples; 5,740 Samples/min. All 20 Nodes ended with 0 spooled and 0 dropped. Containers at that point: db 89 MB, api 53 MB.
- `make score` (seed 7): all precision 0.94, recall 1.00 (12/12), median delay 39 s. Same as ticket 09's figures.
- `make test` after the merge: ruff, format and mypy clean, **273 passed**, coverage 92.82 %. Before the merge, 1 failure (`/v1/compare` NUL byte, Schemathesis), which 10-finish fixed in `4fe9a9d`.
- `make demo COLLECTOR=1` from a fresh clone of this branch: returned in 30 s. The Collector printed psutil found, and powercap, hwmon, amdgpu and nvml skipped with reasons. node-3's power passed 60 W at 12:04:40 UTC and its Anomaly was stored at 12:06:42 (peak 110.9 W; detected_at from the DB). node-4's thermal Anomalies were stored at 12:07:42. One false positive from the history: node-5 `cpu.util_pct` z = 4.04. MCP tools through the in-memory client against the live API: `find_anomalies` (node-3, 15m) returned the spike, and `get_events_around` gave `blender` as the top process with Attribution share 0.9156 (93.5 of 102.1 W).
- `make demo-outage`: each live Node had 4 send failures and 0 dropped, and spool depth was 0 after 20 s (node-5 still had 47 batches from its own simulated outage; it was 0 a minute later). For 12:08-12:10, node-1, node-3, node-5 and the real Node each have 120/120 raw `cpu.util_pct` points.
- `make demo-stop`: no simulator or collector processes, `ptp-*` containers or the `ptp_db-data` volume were left. Then the stack was brought down with `make down V=1` after each run, and the built `ptp-api`, `ptp-detector` and `ptp-web` images were removed.

Open:
- The GIF is not recorded (it needs Claude Desktop). The README has the shot list.
- The demo's three faults start within about 30 s of each other (one schedule for the whole fleet in the CLI), so node-4 and node-5 events show up alongside node-3's spike.
- The latency histogram includes everything since API start, so `make latency` after `make demo` is skewed by the replayed history (minutes old by design). Measure on a fresh `make up` as above.
- PLAN's "clock-skew threshold and histogram buckets are guesses" follow-up: the measured p99 (7.4 s) sits well inside the 0.1-3600 s buckets, and no skew was logged. No change made.
