# 13: Dashboard

**What to build:** A minimal web page shows the fleet live: a list of Nodes (with stale ones marked), a power chart for the selected Node, and recent Anomalies highlighted on the chart and in a list. It refreshes every 5 s from the `/v1` API. If time runs short, this ticket moves to M2 first.

**Blocked by:** 09

**Status:** in-progress (anomalies pending 09)

- [x] React + Vite + TypeScript + Recharts, served by Compose with `make up`
- [x] Node list shows kind, Capabilities summary, last seen, stale flag
- [x] Power chart picks resolution from the selected time range
- [ ] Anomalies appear as shaded spans on the chart and as a list
- [x] Vitest covers the data-formatting logic
- [ ] Works with 5+ Simulated nodes without visible lag

## Comments

**2026-12-07, implementer (agent):** Built on `ticket/13-dashboard` (commit 037f2d6, integration/mvp tip `e743a2b` already contained). Everything except the Anomaly data is wired to endpoints that exist; the Anomalies parts are built against the spec's contract and show "This API does not serve Anomalies yet" while `GET /v1/anomalies` is 404.

What exists:
- `web/`: React 19 + Vite + TypeScript + Recharts. `src/api/types.ts` (mirrors `ptp_contracts`: `Node`, `MetricSeries`, points `{time, value, min?, max?, count?}`; `Anomaly {id, node_id, metric, start, end|null, peak_z, peak_value}` from the spec's data model), `src/api/client.ts` (`listNodes`, `getMetrics`, `listAnomalies` → `{available: false}` on 404), `src/usePolling.ts` (5 s, restarts on Node/metric/range change, keeps last good data through errors), `src/lib/` (pure logic, Vitest), `src/components/` (NodeList, PowerChart, AnomalyList, RangePicker), `src/App.tsx`.
- Node list: kind, "4 metrics from amdgpu, hwmon, powercap, psutil", last seen ("12 s ago"), stale shown by word and hollow red marker, plus a notice above the chart for a stale selected Node.
- Chart: metrics in `W` (CPU package power first; picker when a Node has several). Ranges 15 min/1 h/6 h/24 h/7 d; resolution = finest keeping ≤1500 points at 1 Hz raw (15 min raw, 1–24 h `1m`, 7 d `1h`); a 422 steps one resolution coarser and retries. Rollups draw the average line plus a min–max band. Anomalies on the selected Node and charted metric are hatched amber spans clipped to the window; one with `end: null` runs to the window end.
- Anomaly list: fleet-wide (no `node` param) for the range, latest-starting first, max 20; Node name links select that Node.
- Serving: `deploy/web.Dockerfile` (node:22-alpine build → nginx:1.29-alpine), `web/nginx.conf` proxies `/v1/` to `api:8000` and answers `/healthz`. Compose service `web` on `127.0.0.1:${WEB_HOST_PORT:-8080}` (in `.env.example`), depends on a healthy API. `make web-dev` (Vite dev, `/v1` → `API_URL`), `make web-test`. CI job `web` (separate from `checks`): `npm ci`, `npm run lint && npm test && npm run build`.

Verification:
- `npm run lint` clean, `npm test` 25 passed (resolution choice and fallback, last-seen, Capabilities summary, durations, value formatting, power metric choice, chart points, Anomaly spans incl. clipping/ongoing, newest-first list), `npm run build` (tsc + Vite) OK. Each test was seen red before its code.
- `docker compose config` validates. Not run: `make up`, the web image build and nginx (per instructions; shared Docker, tight disk). First `make up` should check the page on :8080 and `/v1` through nginx.
- Vite dev against a mock `/v1` API with 6 Nodes (2 stale, one never seen): headless-Chrome screenshots at 1400 px and 600 px, with `/v1/anomalies` 404 (message shown, chart and list otherwise fine) and with 5 Anomalies (hatched spans incl. an ongoing one, list sorted). Not yet seen with real Simulated nodes, so the "5+ Simulated nodes without visible lag" box stays open (only one chart is drawn, ≤1500 points, so lag is unlikely).

Re-check once 09 merges:
- `GET /v1/anomalies` query names (`start`, `end`, `node`) and that `node` is optional; the dashboard omits it to get the whole fleet.
- Response shape: a bare JSON list vs a wrapper object (the client expects a list); field names `id`, `node_id`, `metric` (a metric *name*, not a metric ID), `start`, `end`, `peak_z`, `peak_value`; `id` type (string or int; only used as a React key, but `Anomaly.id` is typed `string`).
- Whether an in-progress Anomaly has `end: null` (handled) or a provisional end; and whether the query returns Anomalies overlapping the window or only those starting in it (the chart clips either way).
- Then tick the Anomalies box, run against `make up` with ≥5 Simulated nodes incl. a `power-spike` scenario (tick the last box), and set Status to `done`.
