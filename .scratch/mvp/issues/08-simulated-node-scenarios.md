# 08: Simulated-node scenarios

**What to build:** The Simulated node program can run N Nodes at once, each playing a scenario (`idle`, `steady-load`, `power-spike`, `thermal-throttle`, `goes-offline`), and writes a ground-truth file listing every Injected fault with its Node, kind, start and end. It drives the demo, the detector score and later the load test.

**Blocked by:** 03

**Status:** done

- [x] `--nodes N` and `--scenario` (or a scenario mix) options; each Simulated node registers with plausible Capabilities
- [x] Each scenario produces realistic, noisy values (power, clocks, temperature, utilisation) with a fixed random seed option
- [x] `thermal-throttle` lowers clocks as temperature rises; `goes-offline` stops sending for a set period, then resumes and drains its spool
- [x] Ground-truth file of Injected faults is written in a documented format
- [x] Tests check that each scenario's Injected faults appear in the generated Samples where the ground truth says

## Comments

**2026-12-07, implementer (agent):** All boxes done and verified on `ticket/08-simulator-scenarios`. The tips of integration/mvp were merged in, ending at `d1585a0` (tickets 07, 13, 15 and 16's ticket file). Seam 4: tests read the scenarios' output and the ground-truth file. A fake API at the HTTP boundary (`httpx2.MockTransport`) stands in for the platform, and one test runs against the real API (Testcontainers).

What exists (`edge/simulator`, `ptp_simulator`):
- **Desktop model** (`scenarios.py`). Each tick produces `cpu.package.power_w` (W), `cpu.util_pct` (%), `cpu.temp_c` (°C), **`cpu.freq_mhz` (MHz, source psutil; new)** and `mem.used_pct` (%), all noisy. The clock follows the load. Power is idle + dynamic x util x (clock ratio)^2. Temperature drifts toward ambient + 0.4 °C/W divided by the cooling factor. Throttling is proportional above 85 °C, up to -60 % clock at 97 °C, so clocks fall as temperature rises. A scenario is a baseline `Phase(util_pct, mem_pct, cooling, workload, offline)`, plus an optional fault `Phase` played in the windows of a `FaultSchedule(first_at_s=600, duration_s=180, every_s=1200, jitter_s=60)`. Each Node's faults are shifted by a seeded 0..jitter whole seconds. Times count from the Node's first Sample.
- **Scenarios and Injected faults:**
  - `idle`: about 2 % CPU and 8 W. No faults.
  - `steady-load`: about 55 % CPU, 40-50 W, workload `postgres`. No faults.
  - `power-spike`: baseline about 5 % CPU. Fault `power-spike`: about 95 % CPU and about 100-120 W, workload `blender`.
  - `thermal-throttle`: about 85 % CPU and about 100 W at about 74 °C, workload `stress-ng`. Fault `thermal-throttle`: cooling drops to 0.45, the temperature settles near 89-90 °C within about a minute, clocks drop from about 4.5 to about 3.4 GHz and power from about 100 to about 60 W.
  - `goes-offline`: idle. Fault `offline`: Samples are still taken, but every send fails through the real `ReliableSender` path (`IngestUnavailable`). The spool then drains after backoff. The outage follows the Node's latest tick, not the wall clock.
- **Fleet** (`runner.py`). `plan_fleet(nodes, scenarios, name, seed, schedule)` deals the scenarios round-robin. Names are `sim-1..N` (or `<name>-i`; a single Node is `<name>`/`sim-1`). Node i uses `seed + i`; without a seed, a random one is drawn and logged. `start_fleet(http, plan, credentials_dir, config, ground_truth_file, duration_s, metrics_port)` registers each Node (kind `simulated`, `DESKTOP` Capabilities) and drives all of them in one loop without threads. The loop sleeps only what is left of each second, so a big fleet does not drift. It writes the ground truth at the end, also on Ctrl-C. Each Node spools under `<spool_dir>/<name>` when there are several, and Node i serves its sender metrics on `metrics_port + i`. `start()` (one Node) and `run()` are kept for existing callers. `ptp_sender.build_sender` gained an optional `client=` so the simulator can play the outage.
- **Ground-truth file** (`ground_truth.py`, format `ptp-injected-faults/1`; read it with `ptp_simulator.GroundTruth.model_validate_json`). It holds `{format, seed, run_start, run_end, nodes: [{node_id, name, scenario, seed}], faults: [{node_id, node_name, scenario, kind, start, end, metrics, workload}]}`.
  - Times are UTC on the Node's clock (the same clock as Sample `time`). A fault covers [start, end).
  - A fault still running at the end of the run is cut at `run_end`.
  - `kind` is one of `power-spike`, `thermal-throttle` or `offline`.
  - `metrics` lists the metrics that depart from the Node's baseline, the main one first. It is `[]` for `offline`.
  - `nodes` includes the fault-free Nodes, so any Anomaly on them counts as a false positive.
- **CLI:** `python -m ptp_simulator --nodes N --scenario NAME|a,b,...|all [--name P] [--seed S] [--duration s] [--ground-truth PATH] [--credentials-dir DIR] [--fault-start s --fault-duration s --fault-every s --fault-jitter s]`, plus the existing sender options and `--metrics-port`. Defaults: `$XDG_STATE_HOME/ptp/ground-truth.json` and `$XDG_STATE_HOME/ptp/nodes/` (else `~/.local/state/ptp/...`). `make simulate [NODES=1] [SCENARIO=idle] [NAME=] [SEED=] [DURATION=15]`.
  - **Changed:** `--credentials-file` was replaced by `--credentials-dir` (`<name>.json` per Node). Nothing else used it.
- **Ticket 07 hook:** wired after 07 landed in integration/mvp (merged from integration/mvp, not from `ticket/07-attribution`). `DesktopScenario.processes_at` uses one `ProcessTable` per Node and gives the current workload 90 % of the tick's busy CPU. That workload is `blender` during a spike, `postgres` in steady-load and `stress-ng` in thermal-throttle. Background desktop processes share the rest. `IdleScenario` is now a `DesktopScenario`, so it also gets `processes_at`, with no workload.

Verification:
- `make test`: ruff and format clean, `mypy --strict` clean (58 files), **159 passed** (after the last merge).
- New tests:
  - `edge/simulator/tests/test_scenarios.py` (16):
    - a spike in every ground-truth window and nowhere else;
    - thermal: hot and throttled inside the faults, normal outside, and a temperature/clock correlation below -0.6 while the temperature climbs;
    - every scenario is repeatable for a seed, differs between seeds and is noisy;
    - idle and steady-load stay in their bands with no faults;
    - workload naming;
    - a fault still running at the end is cut at the end;
    - process snapshots: `blender` tops each spike tick with more than 80 % of the busy CPU, is absent outside and keeps one PID; `postgres` leads in steady-load.
  - `test_fleet.py` (8; 10 Nodes, 20 simulated minutes, fake API):
    - registration with Capabilities;
    - ground truth per Node (2 faults for each faulty Node, none for the others);
    - spikes and throttling found in the *delivered* Samples where the truth says;
    - an offline Node posts nothing during its fault, then delivers every second of it within a minute after;
    - every Node delivers each second exactly once;
    - Nodes playing the same scenario differ in values and fault times;
    - an outage due just after the last tick does not hold the final batch back;
    - `plan_fleet` naming, seeds and errors.
  - `test_cli.py` (6).
  - `services/api/tests/test_simulated_fleet.py` (1, real API): 5 Nodes, one of each scenario.
    - Every ground-truth Node is in `/v1/nodes` as simulated.
    - Every second is stored once, including the offline Node's after it drains.
    - The spike shows in `/v1/nodes/{id}/metrics`, and 07's `/attribution` over the spike window names `blender` with more than 80 % share.
    - The thermal fault reads back hot.
- Existing tests updated for the new clock metric: `test_idle.py` (frequency range; batches of 25), `test_simulated_node.py` (5 Capabilities).
- Mutation checks, each of which failed the tests: an outage that never happens; a fault not cut at the end; no cooling failure; no throttle; a small spike; no workload; the same seed for every Node; no jitter; no workload in process snapshots. Two of these (same seed, no jitter) first passed, so I added the "same scenario differs" test.
- Manual, real sockets (Testcontainers TimescaleDB and `python -m ptp_api` on a free port, no `make up`):
  - `make simulate NODES=5 SCENARIO=all SEED=7 DURATION=45` registered `sim-1..5`.
  - `python -m ptp_simulator --nodes 3 --scenario power-spike,goes-offline --name lab --seed 3 --duration 40 --fault-start 10 --fault-duration 12 --fault-every 30 --fault-jitter 2 --ground-truth ...` wrote 3 faults. The spike windows read back at 93-119 W through `/v1`. lab-2 logged "not sent (simulated network outage)", and its 12 s outage window was stored after it drained.
  - That run found the end-of-run outage edge case, now fixed and tested.
  - The container was removed. Other agents' containers were left alone.

Notes for later tickets:
- **09 (detector and scoring):** load the file with `GroundTruth`. Match an Anomaly to a fault on `node_id` plus time overlap (optionally `metric in fault.metrics`). An `offline` fault has no metric; score it separately or skip it, since staleness is not an Anomaly. For a `thermal-throttle` fault, expect about a minute of delay, because the fault starts when the cooling fails. The default schedule gives 10 min of baseline, then 3-min faults every 20 min. For a scoring run, use `--seed` and `--fault-*` to make it short and repeatable.
- **04 (Collector):** use `cpu.freq_mhz` with unit `MHz` for the CPU clock, or registration gets a 409.
- **13 (dashboard):** Simulated nodes now report a fifth metric. Idle values are slightly different, but in the same ranges.
- Open:
  - A fleet runs in one thread, so a slow or hung API stalls every Node until the 10 s HTTP timeout. That is fine for `--nodes` up to tens; the M2 load test may want concurrency.
  - Without `--duration`, the ground truth is only written when the program stops.
