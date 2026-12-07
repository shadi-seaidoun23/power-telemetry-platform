# 10: MCP server

**What to build:** From Claude Desktop or Claude Code, a user can ask about the fleet in plain English. A separate stdio MCP server (official `mcp` SDK v2, `MCPServer`, pinned `mcp>=2,<3`) exposes seven tools and one prompt, all backed by the public `/v1` API (ADR-0003). It makes no LLM calls.

**Blocked by:** 07, 09

**Status:** done

- [x] Tools: `list_nodes`, `describe_node`, `get_metrics`, `compare_nodes`, `find_anomalies`, `get_events_around`, `get_power_efficiency`
- [x] Every tool returns Pydantic models (typed structured output); Attribution results carry `estimate: true`
- [x] Prompt `incident_summary(node, timestamp)` guides the client to gather evidence with the tools and write a short Incident summary
- [x] API URL is configurable; API errors become clear tool errors, not crashes
- [x] Each tool is tested through the in-memory MCP client against a running API with seeded data (Anomalies seeded by running 09's detector)
- [x] README shows the Claude Desktop config snippet and three example questions

## Comments

- 2026-12-06 (lead, from ticket 06): `get_metrics` must pass `resolution` through and turn the read API's 422 (too many points / bad resolution) into a clear tool error suggesting a coarser resolution.

**2026-12-07, implementer (agent):** Built on `ticket/10-mcp-server` (integration/mvp tip `b4b7b52` merged in). Everything works against the real endpoints except the Anomaly data, which is coded against the spec's contract for `GET /v1/anomalies`.

What exists:
- `services/mcp_server` (package `ptp-mcp-server`, module `ptp_mcp`). It uses `mcp` 2.3.0 (pinned `mcp>=2,<3`) with `from mcp.server import MCPServer`, and runs over stdio: `uv run python -m ptp_mcp [--api-url URL]`. The URL comes from `--api-url`, then `PTP_API_URL`, then `http://127.0.0.1:8000`. There are no LLM calls and no DB access. `ptp_mcp.api.FleetApi` is a typed httpx2 client with one method per `/v1` read endpoint, returning `ptp_contracts` models.
- Tools (each returns a Pydantic model, so results come back as structured output):
  - `list_nodes` gives `{nodes:[{id,name,kind,last_seen,stale,metrics}]}`.
  - `describe_node(node)` gives the Capabilities grouped by Source.
  - `get_metrics(node, metric, start, end, resolution=1m)` passes `resolution` through and returns points `{t,avg,min,max,count}`.
  - `compare_nodes(metric, window, end?)` returns the contract `MetricComparison`.
  - `find_anomalies(window, node?, end?)` returns `{available, note, anomalies:[{node_id,node,metric,start,end,peak_z,peak_value}]}`.
  - `get_events_around(node, timestamp, window=5m)` returns `{anomalies, processes (ProcessesAround), attribution (Attribution, estimate: true)}`.
  - `get_power_efficiency(window, end?)` returns the contract `EfficiencyRanking` (`estimate: true`).
  - `node` takes a name or an ID. `window` takes `90s`/`15m`/`1h`/`2d`/`PT1H`. Naive times are read as UTC.
- Prompt `incident_summary(node, timestamp)`: steps through `describe_node`, `get_events_around`, `get_metrics`, `compare_nodes` and `find_anomalies`, then a summary of at most 150 words (what happened, likely cause, evidence, confidence and gaps, stating that Attribution is an estimate).
- Errors: the API's 4xx/5xx `detail` becomes a `ToolError` reading "The platform API refused the request (422): More than 100 points … Use a coarser `resolution` (`1m` or `1h`) …". An unreachable API gives "Could not reach the platform API at …". An unknown Node gives an error that lists the known Nodes. A metric the Node doesn't report (and has no data for) gives an error that lists the metrics it does report. A bad window gives an error with examples.
- Added `GET /v1/compare?metric&start&end`. The spec lists it, but no ticket built it, and `compare_nodes` needs it. For each Node it returns `avg`, an exact `p95` (`percentile_cont` over raw Samples), `min`, `max` and `sample_count`, highest average first. Contracts `MetricComparison`/`NodeMetricStats` were added, with a 422 for `end` ≤ `start` (documented in OpenAPI, so 12's Schemathesis test covers it).
- Test fixtures: `services/api/tests/conftest.py` moved to `services/conftest.py` (content unchanged), so the MCP tests share the session's TimescaleDB, `api_settings` and `pause_policies()`. Git rename detection carried 16's changes to it through the merge. mypy now uses `explicit_package_bases` plus `mypy_path`, since there are two `conftest.py` files. `ptp_mcp` was added to the coverage sources.
- README: `services/mcp_server/README.md` has the tool table, the Claude Desktop config snippet, `claude mcp add`, and 3 example questions. There is no root README yet; ticket 14 can link to this one.

Verification:
- `make test`: ruff and format clean, `mypy --strict` clean (72 files), **203 passed**, coverage 96% (ptp_mcp: api 92%, server 96%). Green 2 runs in a row after merging integration/mvp. Only a subprocess runs `__main__`, so coverage doesn't count it.
- New tests:
  - `services/mcp_server/tests/test_tools.py` (21): each tool through `mcp.Client(build_server(url))` (in-memory) against the real API under uvicorn on a free port, with seeded Samples and snapshots. They check hand-worked numbers: 1m rollup avg 39.5/min 10/max 69/count 60; compare p95 19.05; efficiency 100 and 20 J/CPU-s; Attribution split 30/10 W, 300/100 J, 30/10 CPU-s. They also cover the 422 point cap, the API's 422 text, an unknown Node, an unsupported metric, bad windows, the unreachable API, output schemas on all 7 tools, and the prompt.
  - `test_stdio.py` (2): `python -m ptp_mcp` as a stdio subprocess, configured by env and by flag.
  - `services/api/tests/test_compare.py` (3).
- Every test was red before its code, except the schema and unreachable-API tests, which passed on first run. I mutation-checked the unreachable-API test: removing the error wrapper made it fail.
- Every fixture that starts an API calls `pause_policies()`. No `make up`. Testcontainers only, and no containers were left behind.

Re-check once 09 merges:
- `GET /v1/anomalies`: the query names `start`, `end` and `node` (a Node ID; the tools send it only for one Node). The response is read as a bare JSON list of `{id (str|int), node_id, metric (a metric name), start, end|null, peak_z, peak_value}`, with extra fields ignored. If 09 wraps the list or uses metric IDs, adjust `ptp_mcp/anomalies.py` and `FleetApi.anomalies`.
- Replace `ptp_mcp/anomalies.py` with the contract model 09 adds to `ptp_contracts`.
- In `services/mcp_server/tests/conftest.py`, delete the `anomalies_api` stand-in route. Rewrite the two tests that use it (`test_find_anomalies_lists_them_with_node_names`, `test_get_events_around_includes_the_nodes_anomalies_in_the_window`) to seed Anomalies by running the detector (or inserting through 09's path), and flip `test_find_anomalies_says_detection_is_not_available…` to expect `available: true`.
- A 404 from `/v1/anomalies` is read as "not available". That's safe only because the tools resolve the Node first. If 09 returns 404 for "no Anomalies", that reading would be wrong.
- Then tick the Tools and testing boxes and set Status to `done`.

Open:
- `describe_node` can't show unavailable Sources with a reason (PLAN's `available`/`reason`): Capabilities carry only metrics that are present. Ticket 04 could add that to the contract.
- `/v1/compare` reads raw Samples, so it is exact but scans the whole window. That's fine at MVP scale; for multi-day windows it may need a cap or a rollup-based mode without p95.
- No `make mcp` target. The server is launched by the client (Claude Desktop/Code), not by hand.

**2026-12-07, implementer (agent), finishing on `ticket/10-finish`:** On top of integration/mvp `7980fd4`, which is still the tip, so no merge was needed. Commits: `0bd0cb8` (MCP tools on 09's contract) and `4fe9a9d` (`/v1/compare` metric validation).

Re-check list against the real `GET /v1/anomalies`:
- Query `start`/`end`/`node` (Node ID) and a bare list with the metric *name*: both match. The only difference was `id`, a UUID string, which was compatible.
- `ptp_mcp/anomalies.py` is deleted. `FleetApi.anomalies` and `AnomalyReport` now use `ptp_contracts.Anomaly`.
- The stand-in route is gone: `anomalies_api`, `api_without_anomalies` and `_without_anomalies` were removed from `services/mcp_server/tests/conftest.py`. The two stand-in tests were rewritten to seed Anomalies by running the real detector (`run_once` after refreshing `samples_1m`):
  - `test_find_anomalies_shows_an_ongoing_anomaly_with_a_null_end` checks the exact output, including `end: null`, and that the `node` filter leaves a second spiking Node out.
  - `test_find_anomalies_across_the_fleet_names_each_node` checks the fleet-wide listing with Node names.
  - `test_get_events_around_includes_an_ongoing_anomaly_that_began_before_the_window` checks that an ongoing Anomaly from 03:30 shows up in [03:32, 03:34).
- The "not available on 404" path is dropped. 09 never returns 404 for "no Anomalies", and an API without the route no longer ships with this server, so a 404 is now an ordinary tool error. `AnomalyReport` lost `available`/`note`, and the "not available" test was deleted. Tool and field descriptions and the prompt now say that `end` is null while an Anomaly is ongoing, and that results overlap the window. The README tool row was updated to match.
- Red first: all 3 new tests failed (on `available`/`note` being present) before the code change.

Verification:
- `uv run pytest services/mcp_server`: 25 passed.
- `make test` (twice): ruff, format and `mypy --strict` clean (101 files), **270 passed**, coverage 92.8%.
- Testcontainers only, and no containers were left behind.

