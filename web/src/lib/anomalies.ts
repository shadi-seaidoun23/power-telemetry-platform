import type { Anomaly } from "../api/types";

/** The `limit` Anomalies that started last, latest first. */
export function recentAnomalies(anomalies: Anomaly[], limit: number): Anomaly[] {
  return [...anomalies].sort((a, b) => Date.parse(b.start) - Date.parse(a.start)).slice(0, limit);
}
