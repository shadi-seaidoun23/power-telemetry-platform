import { useState } from "react";
import { ApiError, getMetrics, listAnomalies, listNodes } from "./api/client";
import type { MetricSeries, Node } from "./api/types";
import { AnomalyList } from "./components/AnomalyList";
import { NodeList } from "./components/NodeList";
import { PowerChart } from "./components/PowerChart";
import { RANGES, RangePicker, type Range } from "./components/RangePicker";
import { anomalySpans, powerMetrics } from "./lib/chart";
import { formatLastSeen, formatValue } from "./lib/format";
import { coarserThan, pickResolution } from "./lib/resolution";
import { usePolling } from "./usePolling";

/** Reads a metric at the resolution the range calls for, stepping coarser if the API says too many points. */
async function loadSeries(node: string, metric: string, rangeMs: number, signal: AbortSignal): Promise<MetricSeries> {
  const end = new Date();
  const start = new Date(end.getTime() - rangeMs);
  let resolution = pickResolution(rangeMs);
  for (;;) {
    try {
      return await getMetrics(node, { metric, start, end, resolution }, signal);
    } catch (error) {
      const coarser = coarserThan(resolution);
      if (!(error instanceof ApiError && error.status === 422 && coarser)) throw error;
      resolution = coarser;
    }
  }
}

export function App() {
  const [range, setRange] = useState<Range>(RANGES[1]);
  const [chosenId, setChosenId] = useState<string>();
  const [chosenMetric, setChosenMetric] = useState<string>();

  const nodesPoll = usePolling("nodes", (signal) => listNodes(signal));
  const nodes: Node[] = nodesPoll.data ?? [];
  const node = nodes.find((n) => n.node_id === chosenId) ?? nodes[0];
  const metrics = node ? powerMetrics(node.capabilities) : [];
  const metric = chosenMetric && metrics.includes(chosenMetric) ? chosenMetric : metrics[0];

  const seriesPoll = usePolling(`${node?.node_id}|${metric}|${range.ms}`, (signal) =>
    node && metric ? loadSeries(node.node_id, metric, range.ms, signal) : Promise.resolve(undefined),
  );
  const anomaliesPoll = usePolling(`anomalies|${range.ms}`, (signal) => {
    const end = new Date();
    return listAnomalies({ start: new Date(end.getTime() - range.ms), end }, signal);
  });

  const series = seriesPoll.data;
  const anomalies = anomaliesPoll.data;
  const spans =
    series && anomalies
      ? anomalySpans(anomalies, series.node_id, series.metric, {
          start: Date.parse(series.start),
          end: Date.parse(series.end),
        })
      : [];
  const latest = series?.points.at(-1);
  const now = nodesPoll.updatedAt ?? 0; // Only read once the Nodes have loaded.

  const select = (nodeId: string) => {
    setChosenId(nodeId);
    setChosenMetric(undefined);
  };

  return (
    <div className="shell">
      <header className="top">
        <h1>Fleet power</h1>
        <RangePicker value={range} onChange={setRange} />
        <p className="freshness" aria-live="polite">
          {nodesPoll.error
            ? `Can't reach the API: ${nodesPoll.error.message}. Retrying every 5 s.`
            : nodesPoll.updatedAt
              ? `Refreshes every 5 s`
              : "Connecting to the API"}
        </p>
      </header>

      <aside className="rail" aria-labelledby="nodes-heading">
        <h2 id="nodes-heading">
          Nodes <span className="count">{nodes.length}</span>
        </h2>
        {nodesPoll.data && <NodeList nodes={nodes} selectedId={node?.node_id} now={now} onSelect={select} />}
      </aside>

      <main className="main">
        <section aria-labelledby="chart-heading" className="panel">
          <div className="readout">
            <h2 id="chart-heading">{node ? node.name : "No Node selected"}</h2>
            {latest && series && (
              <p className="reading">
                <span className="reading-value">{formatValue(latest.value, series.unit)}</span>
                <span className="reading-label">
                  {series.resolution === "raw" ? "latest Sample" : `latest ${series.resolution} average`}
                </span>
              </p>
            )}
            {metrics.length > 1 && (
              <label className="metric-picker">
                Metric
                <select value={metric} onChange={(e) => setChosenMetric(e.target.value)}>
                  {metrics.map((m) => (
                    <option key={m}>{m}</option>
                  ))}
                </select>
              </label>
            )}
          </div>
          {node && node.stale && (
            <p className="notice">
              {node.name} has gone quiet: last heard from {formatLastSeen(node.last_seen_at, now)}.
            </p>
          )}
          {node && !metric && <p className="empty">{node.name} reports no power metric (none in watts).</p>}
          {seriesPoll.error && <p className="notice">Couldn't load the chart: {seriesPoll.error.message}</p>}
          {series && series.points.length === 0 && (
            <p className="empty">No Samples from {node?.name} in the last {range.label}.</p>
          )}
          {series && series.points.length > 0 && <PowerChart series={series} spans={spans} />}
        </section>

        <section aria-labelledby="anomalies-heading" className="panel">
          <h2 id="anomalies-heading">Anomalies in the last {range.label}</h2>
          {anomaliesPoll.error && (
            <p className="notice">Couldn't load Anomalies: {anomaliesPoll.error.message}. Retrying every 5 s.</p>
          )}
          {!anomalies && !anomaliesPoll.error && <p className="empty">Loading Anomalies.</p>}
          <AnomalyList anomalies={anomalies} nodes={nodes} now={anomaliesPoll.updatedAt ?? 0} onSelect={select} />
        </section>
      </main>
    </div>
  );
}
