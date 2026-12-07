# MCP server

Ask about the fleet in plain English from Claude Desktop or Claude Code. This is a stdio MCP server built on the official `mcp` Python SDK v2 (`MCPServer`). It reads only the platform's public `/v1` API (ADR-0003) and makes no LLM calls of its own: the client's model does the reasoning, and the tools return typed, structured results.

| Tool | Input | Output |
|---|---|---|
| `list_nodes` | none | every Node: id, name, kind, last seen, stale, metrics |
| `describe_node` | `node` (name or ID) | the Node's Capabilities: metrics with units, by Source |
| `get_metrics` | `node, metric, start, end, resolution` (`raw`/`1m`/`1h`) | unit and points `{t, avg, min, max, count}` |
| `compare_nodes` | `metric, window, end?` | Nodes ranked by average, with p95, min and max |
| `find_anomalies` | `window, node?, end?, detector_version?` | Anomalies overlapping the window `{node, metric, start, end, peak_z, peak_value, detector_version}`, every detector version unless one is given; `end` is null while one is ongoing |
| `get_events_around` | `node, timestamp, window` | Anomalies, top processes and Attribution around that time |
| `get_power_efficiency` | `window, end?` | workloads ranked by estimated joules per CPU-second |
| prompt `incident_summary` | `node, timestamp` | steps for gathering evidence with the tools, then a short Incident summary |

`window` takes `90s`, `15m`, `1h`, `2d` or ISO 8601 (`PT1H`). It ends at `end`, which defaults to now. For `get_events_around`, it extends that far on each side of `timestamp`. Attribution and efficiency results always carry `estimate: true` and name their method. If the API refuses a request (for example, too many points: use a coarser `resolution`), or can't be reached, the model gets a tool error with the reason.

## Run it

The API URL comes from `--api-url`. If that isn't given, the server uses `PTP_API_URL`, and if that isn't set either, `http://127.0.0.1:8000`.

```sh
uv run python -m ptp_mcp --api-url http://127.0.0.1:8000   # speaks MCP on stdin/stdout
```

### Claude Desktop

Add this to `claude_desktop_config.json` (Settings → Developer → Edit Config) and restart Claude Desktop. Use absolute paths. `which uv` shows where uv is.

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

### Claude Code

```sh
claude mcp add --transport stdio --env PTP_API_URL=http://127.0.0.1:8000 ptp-fleet -- \
  uv run --directory /absolute/path/to/power-telemetry-platform python -m ptp_mcp
```

### Example questions

1. "Which Node used the most CPU package power over the last hour, and how far above the others was it?"
2. "Were there any anomalies on sim-3 today? What was it running when the biggest one started?"
3. "Use the incident_summary prompt for sim-2 at 2026-12-01T14:05:00Z."

## Tests

`uv run pytest services/mcp_server` calls each tool through the SDK's in-memory client against the real API. The API runs under uvicorn, backed by a Testcontainers TimescaleDB with seeded data, so Docker must be running. `test_stdio.py` starts the server as a subprocess, the way Claude Desktop does.
