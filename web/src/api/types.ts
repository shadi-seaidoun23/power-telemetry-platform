// Shapes served by the /v1 API (mirrors packages/contracts; keep in step).

export type NodeKind = "real" | "simulated";

export interface MetricCapability {
  name: string;
  unit: string;
  source: string;
}

export interface Capabilities {
  metrics: MetricCapability[];
}

/** `GET /v1/nodes` item. Times are ISO 8601 with timezone. */
export interface Node {
  node_id: string;
  name: string;
  kind: NodeKind;
  capabilities: Capabilities;
  registered_at: string;
  last_seen_at: string | null;
  stale: boolean;
}

export type Resolution = "raw" | "1m" | "1h";

/** A raw Sample, or (with min/max/count) one 1m/1h bucket starting at `time`. */
export interface SeriesPoint {
  time: string;
  value: number;
  min?: number;
  max?: number;
  count?: number;
}

/** `GET /v1/nodes/{id}/metrics` response. */
export interface MetricSeries {
  node_id: string;
  metric: string;
  unit: string | null;
  resolution: Resolution;
  start: string;
  end: string;
  points: SeriesPoint[];
}

/**
 * `GET /v1/anomalies` item, per the spec's data model. Ticket 09 builds the
 * endpoint; `end` may turn out to be null for an Anomaly still in progress.
 */
export interface Anomaly {
  id: string;
  node_id: string;
  metric: string;
  start: string;
  end: string | null;
  peak_z: number;
  peak_value: number;
}
