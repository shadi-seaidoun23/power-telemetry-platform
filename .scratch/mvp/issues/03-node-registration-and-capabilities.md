# 03: Node registration and Capabilities

**What to build:** An edge program registers its Node with the Capabilities it has and receives a Node ID and token; re-registering after a restart updates Capabilities. `GET /v1/nodes` and `GET /v1/nodes/{id}` show every Node with its kind (real/simulated), Capabilities, last-seen time and whether it is stale.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] `POST /v1/nodes/register` returns a Node ID and token; the token is stored hashed
- [ ] Re-registering the same Node updates its Capabilities without creating a duplicate
- [ ] Ingest updates last-seen time; a Node silent longer than a configurable threshold is reported as stale
- [ ] Simulated nodes register on startup instead of relying on a seeded Node
- [ ] Integration tests cover register, re-register, list, detail and the stale flag
