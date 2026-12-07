import type { Node } from "../api/types";
import { formatLastSeen, summarizeCapabilities } from "../lib/format";

interface Props {
  nodes: Node[];
  selectedId: string | undefined;
  now: number;
  onSelect: (nodeId: string) => void;
}

export function NodeList({ nodes, selectedId, now, onSelect }: Props) {
  if (nodes.length === 0) {
    return (
      <p className="empty">
        No Nodes have registered yet. Start one with <code>make simulate</code>.
      </p>
    );
  }
  return (
    <ul className="node-list">
      {nodes.map((node) => (
        <li key={node.node_id}>
          <button
            type="button"
            className="node"
            data-stale={node.stale}
            aria-pressed={node.node_id === selectedId}
            onClick={() => onSelect(node.node_id)}
          >
            <span className="node-head">
              <span className="node-dot" aria-hidden="true" />
              <span className="node-name">{node.name}</span>
              {node.stale && <span className="stale-tag">stale</span>}
            </span>
            <span className="node-meta">
              {node.kind === "real" ? "Real node" : "Simulated node"}, {summarizeCapabilities(node.capabilities)}
            </span>
            <span className="node-meta">
              Last seen <time dateTime={node.last_seen_at ?? undefined}>{formatLastSeen(node.last_seen_at, now)}</time>
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}
