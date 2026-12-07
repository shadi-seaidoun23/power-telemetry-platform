import type { AnomalyFeed } from "../api/client";
import type { Node } from "../api/types";
import { recentAnomalies } from "../lib/anomalies";
import { formatDuration, formatValue } from "../lib/format";

interface Props {
  feed: AnomalyFeed | undefined;
  nodes: Node[];
  onSelect: (nodeId: string) => void;
}

const LIMIT = 20;

export function AnomalyList({ feed, nodes, onSelect }: Props) {
  if (feed === undefined) return <p className="empty">Loading Anomalies.</p>;
  if (!feed.available) {
    return <p className="empty">This API does not serve Anomalies yet; they appear here once the detector is running.</p>;
  }
  if (feed.anomalies.length === 0) return <p className="empty">No Anomalies in this range.</p>;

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
          <th scope="col" className="num">Peak z</th>
        </tr>
      </thead>
      <tbody>
        {recentAnomalies(feed.anomalies, LIMIT).map((a) => (
          <tr key={a.id}>
            <td>
              <button type="button" className="link" onClick={() => onSelect(a.node_id)}>
                {byId.get(a.node_id)?.name ?? a.node_id.slice(0, 8)}
              </button>
            </td>
            <td>{a.metric}</td>
            <td>
              <time dateTime={a.start}>{new Date(a.start).toLocaleString()}</time>
            </td>
            <td>{formatDuration(a.start, a.end)}</td>
            <td className="num">{formatValue(a.peak_value, unitOf(a.node_id, a.metric))}</td>
            <td className="num">{a.peak_z.toFixed(1)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
