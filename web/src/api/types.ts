// Shapes served by the /v1 API (mirrors packages/contracts; keep in step). Checked against
// the OpenAPI schema by services/api/tests/test_web_types.py.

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
 * `GET /v1/anomalies` item (mirrors `ptp_contracts.Anomaly`). The API serves a
 * bare list, oldest start first, of the Anomalies overlapping [start, end).
 */
export interface Anomaly {
  /** UUID. */
  id: string;
  node_id: string;
  /** Metric name, e.g. `cpu.package.power_w`. */
  metric: string;
  start: string;
  /** Null while the Anomaly is still in progress; a later detector run fills it in. */
  end: string | null;
  peak_z: number;
  peak_value: number;
  /** The baseline the Anomaly departed from. */
  baseline_mean: number;
  baseline_std: number;
  detector_version: string;
}
