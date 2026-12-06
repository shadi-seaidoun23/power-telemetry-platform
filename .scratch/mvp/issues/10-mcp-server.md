# 10: MCP server

**What to build:** From Claude Desktop or Claude Code, a user can ask about the fleet in plain English. A separate stdio MCP server (official `mcp` SDK v2, `MCPServer`, pinned `mcp>=2,<3`) exposes seven tools and one prompt, all backed by the public `/v1` API (ADR-0003). It makes no LLM calls.

**Blocked by:** 07, 09

**Status:** ready-for-agent

- [ ] Tools: `list_nodes`, `describe_node`, `get_metrics`, `compare_nodes`, `find_anomalies`, `get_events_around`, `get_power_efficiency`
- [ ] Every tool returns Pydantic models (typed structured output); Attribution results carry `estimate: true`
- [ ] Prompt `incident_summary(node, timestamp)` guides the client to gather evidence with the tools and write a short Incident summary
- [ ] API URL is configurable; API errors become clear tool errors, not crashes
- [ ] Each tool is tested through the in-memory MCP client against a running API with seeded data
- [ ] README shows the Claude Desktop config snippet and three example questions

## Comments

- 2026-12-06 (lead, from ticket 06): `get_metrics` must pass `resolution` through and turn the read API's 422 (too many points / bad resolution) into a clear tool error suggesting a coarser resolution.
