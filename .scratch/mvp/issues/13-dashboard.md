# 13: Dashboard

**What to build:** A minimal web page shows the fleet live: a list of Nodes (with stale ones marked), a power chart for the selected Node, and recent Anomalies highlighted on the chart and in a list. It refreshes every 5 s from the `/v1` API. If time runs short, this ticket moves to M2 first.

**Blocked by:** 09

**Status:** ready-for-agent

- [ ] React + Vite + TypeScript + Recharts, served by Compose with `make up`
- [ ] Node list shows kind, Capabilities summary, last seen, stale flag
- [ ] Power chart picks resolution from the selected time range
- [ ] Anomalies appear as shaded spans on the chart and as a list
- [ ] Vitest covers the data-formatting logic
- [ ] Works with 5+ Simulated nodes without visible lag
