import type { Anomaly, Node } from "../api/types";
import { recentAnomalies } from "../lib/anomalies";
import { formatDuration, formatValue } from "../lib/format";

interface Props {
  anomalies: Anomaly[] | undefined;
  nodes: Node[];
  now: number;
  onSelect: (nodeId: string) => void;
}

const LIMIT = 20;

export function AnomalyList({ anomalies, nodes, now, onSelect }: Props) {
  if (anomalies === undefined) return null; // Loading, or the first request failed (App shows the error).
  if (anomalies.length === 0) return <p className="empty">No Anomalies in this range.</p>;

  const byId = new Map(nodes.map((n) => [n.node_id, n]));
  const unitOf = (nodeId: string, metric: string) =>
    byId.get(nodeId)?.capabilities.metrics.find((m) => m.name === metric)?.unit ?? null;

  return (
    <table className="anomalies">
      <thead>
        <tr>
          <th scope="col">Node</th>
          <th scope="col">Metric</th>
          <th scope="col">Started</th>
          <th scope="col">Lasted</th>
          <th scope="col" className="num">Peak</th>
          <th scope="col" className="num">Baseline</th>
          <th scope="col" className="num">Peak z</th>
        </tr>
      </thead>
      <tbody>
        {recentAnomalies(anomalies, LIMIT).map((a) => (
          <tr key={a.id} className={a.end === null ? "ongoing" : undefined}>
            <td>
              <button type="button" className="link" onClick={() => onSelect(a.node_id)}>
                {byId.get(a.node_id)?.name ?? a.node_id.slice(0, 8)}
              </button>
            </td>
            <td>{a.metric}</td>
            <td>
              <time dateTime={a.start}>{new Date(a.start).toLocaleString()}</time>
            </td>
            <td>{formatDuration(a.start, a.end, now)}</td>
            <td className="num">{formatValue(a.peak_value, unitOf(a.node_id, a.metric))}</td>
            <td className="num">{formatValue(a.baseline_mean, unitOf(a.node_id, a.metric))}</td>
            <td className="num">{a.peak_z.toFixed(1)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
