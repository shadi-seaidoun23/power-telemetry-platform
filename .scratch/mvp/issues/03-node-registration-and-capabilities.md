# 03: Node registration and Capabilities

**What to build:** An edge program registers its Node with the Capabilities it has and receives a Node ID and token; re-registering after a restart updates Capabilities. `GET /v1/nodes` and `GET /v1/nodes/{id}` show every Node with its kind (real/simulated), Capabilities, last-seen time and whether it is stale.

**Blocked by:** 02

**Status:** done

- [x] `POST /v1/nodes/register` returns a Node ID and token; the token is stored hashed
- [x] Re-registering the same Node updates its Capabilities without creating a duplicate
- [x] Ingest updates last-seen time; a Node silent longer than a configurable threshold is reported as stale
- [x] Simulated nodes register on startup instead of relying on a seeded Node
- [x] Integration tests cover register, re-register, list, detail and the stale flag

## Comments

**2026-12-06, implementer (agent):** All boxes done and verified on `ticket/03-node-registration` (integration/mvp tip `3eec48f`, with tickets 05, 06 and 11, merged in). No migration: `nodes.capabilities`/`last_seen_at` and `metrics.unit`/`source` already existed from 0001.

What exists:
- Contracts (`ptp_contracts.nodes`): `NodeRegistration {name, kind: real|simulated, capabilities}`, `Capabilities {metrics: [MetricCapability {name, unit, source}]}` (each metric once, else 422), `NodeCredentials {node_id, token}`, `Node {node_id, name, kind, capabilities, registered_at, last_seen_at|null, stale}`.
- `POST /v1/nodes/register`: without a token creates a Node, **201** `{node_id, token}`; the token (256 random bits) is stored only as its SHA-256. With `Authorization: Bearer <token>` it re-registers that Node, **200**, same ID and token, name/kind/Capabilities replaced (no new row). **401** for a token that belongs to no Node; **409** for a name another Node has (re-register with its token instead), or for a unit that contradicts the catalog.
- Metric catalog: registration adds each declared metric and fills a NULL `unit`/`source`. A metric has one unit fleet-wide (needed by compare), so a different unit is refused (409, registers nothing). The Source may differ per Node (amdgpu vs NVML for `gpu.0.*`): each Node's own Source is in its Capabilities; the catalog keeps the first declared. `MetricSeries.unit` is now filled.
- `GET /v1/nodes` (ordered by name) and `GET /v1/nodes/{id}` (404 if unknown). Ingest (also a duplicate batch) moves `last_seen_at` in its own short statement after the batch commits. `stale` = nothing heard for longer than `PTP_NODE_STALE_AFTER_S` (default 60) since the last batch, or since registering if none; computed on the DB clock.
- Edge: `ptp_sender.register(http, registration, credentials_file)` keeps `{node_id, token}` in a 0600 file. Next start re-registers with it; if the platform no longer knows the token (DB reset), it registers anew. `ptp_simulator.start(...)` registers with the scenario's Capabilities (`IdleScenario.capabilities`: powercap/psutil/hwmon on a desktop), then runs through 05's reliable sender. CLI: `python -m ptp_simulator --name sim-1 [--credentials-file]` (default `$XDG_STATE_HOME` or `~/.local/state/ptp/nodes/<name>.json`); `--token` is gone.
- Stopgap removed: `ptp_api.seed_node` and `make seed-node`; ticket 11's `test_db_down.py` now registers its Node through the API. `start(..., metrics_port=)` serves 11's sender metrics, so `--metrics-port` still works. `make simulate [NAME=sim-1] [DURATION=15]` registers by itself. The test fixture `node` registers through the API.

Verification:
- `make test` (final, after merging 11): ruff and format clean, `mypy --strict` clean (46 files), **97 passed**, 3 runs in a row. Before 11 it was 82 (incl. 13 in `test_nodes.py`: register, re-register, list, detail, 404, 409 name, 409 unit, 401, 422, hashed token, catalog unit, last-seen, stale and un-stale with a 1 s threshold; 3 in `test_simulated_node.py`: register on startup + read back, restart keeps the ID, forgotten token registers anew). The tests written after their behaviour already passed were mutation-checked (plain-text token, name made unique) and failed as expected.
- Found on the way: a test that starts a second app (my stale test, with a 1 s threshold) re-schedules ticket 06's policy jobs at startup, and a background retention run then broke `test_rollups.py::test_each_resolution_keeps_samples_for_its_configured_retention` (failed 3/3 in the full suite, passed alone). Calling the `pause_policies` fixture after that app starts fixed it. Ticket 11's `own_api` fixture (`test_observability.py`) had the same gap; the merge adds the same call there. This may be the cause of the flaky rollup test in `followups.md`: any test that starts an app without pausing policies can trigger it.
- Real sockets, no `make up`: a script started a Testcontainers TimescaleDB and uvicorn on a random port, ran `make simulate NAME=sim-smoke DURATION=6` twice: first `201`, "registered new Node 7b6a…", second `200`, "re-registered Node 7b6a…"; 2 batches delivered each, 0 spooled. `GET /v1/nodes` listed one `sim-smoke`, kind simulated, 4 Capabilities with units, `last_seen_at` set, `stale: false`; credentials file mode 0600. Container and scratch files removed.

Notes for later tickets:
- 04 (Collector): build a `NodeRegistration` from the probed Sources and call `ptp_sender.register`. Use the units the Simulated nodes use (`W`, `%`, `°C`) or registration gets 409.
- Lost token: a Node whose credentials file is gone can't reclaim its name (409). Open: an operator reset (e.g. a CLI that rotates a Node's token) if that ever matters.
- Open: ingest does not yet check Samples against the Node's Capabilities (an undeclared metric is still stored, with a NULL unit in the catalog).
