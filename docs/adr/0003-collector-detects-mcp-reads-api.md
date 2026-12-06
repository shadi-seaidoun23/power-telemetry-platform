# The Collector detects hardware; the MCP server reads only the API

Hardware detection happens in the Collector at startup, which probes every known Source and reports the Capabilities it found. The MCP server never touches hardware or the database: it is a separate stdio process that calls the platform's public `/v1` API. This keeps one data-access path and one contract to test, and means the agent sees exactly what a human using the API would see.

## Considered Options

- **MCP server probes hardware directly**: only works for the machine the MCP server runs on, not a fleet.
- **MCP server queries the database directly**: faster to build, but duplicates query logic and skips the API's validation and versioning.
