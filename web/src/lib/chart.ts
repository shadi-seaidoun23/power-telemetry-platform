import type { Anomaly, Capabilities, Resolution, SeriesPoint } from "../api/types";

const PREFERRED_POWER_METRIC = "cpu.package.power_w";

/** A Node's metrics in watts, the CPU package power first, then by name. */
export function powerMetrics(capabilities: Capabilities): string[] {
  return capabilities.metrics
    .filter((m) => m.unit === "W")
    .map((m) => m.name)
    .sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
}

function rank(metric: string): number {
  return metric === PREFERRED_POWER_METRIC ? 0 : 1;
}

export interface ChartPoint {
  /** Epoch milliseconds. */
  t: number;
  /** Null marks a break: no data here, so the line stops instead of bridging the gap. */
  value: number | null;
  /** [min, max] of a rollup bucket; absent for raw Samples. */
  range?: [number, number];
}

const STEP_MS: Record<Resolution, number> = { raw: 1000, "1m": 60_000, "1h": 3_600_000 };
/** Silence longer than this many steps is a gap: raw Samples may arrive a few seconds late; a rollup bucket may not be missing. */
const GAP_STEPS: Record<Resolution, number> = { raw: 10, "1m": 1.5, "1h": 1.5 };

/** Chart points for a series at `resolution`, with a break wherever Samples stopped. */
export function toChartPoints(points: SeriesPoint[], resolution: Resolution = "raw"): ChartPoint[] {
  const step = STEP_MS[resolution];
  const out: ChartPoint[] = [];
  for (const p of points) {
    const point: ChartPoint = { t: Date.parse(p.time), value: p.value };
    if (p.min !== undefined && p.max !== undefined) point.range = [p.min, p.max];
    const prev = out.at(-1);
    if (prev && point.t - prev.t > step * GAP_STEPS[resolution]) out.push({ t: prev.t + step, value: null });
    out.push(point);
  }
  return out;
}

export interface TimeWindow {
  /** Epoch milliseconds. */
  start: number;
  end: number;
}

export interface AnomalySpan {
  id: string;
  x1: number;
  x2: number;
  /** Still in progress (`end: null`): the span runs to the window's end. */
  ongoing: boolean;
}

/** The Anomalies to shade on one Node's chart of one metric, clipped to the window. */
export function anomalySpans(
  anomalies: Anomaly[],
  nodeId: string,
  metric: string,
  window: TimeWindow,
): AnomalySpan[] {
  return anomalies
    .filter((a) => a.node_id === nodeId && a.metric === metric)
    .map((a) => ({
      id: a.id,
      x1: Math.max(window.start, Date.parse(a.start)),
      x2: Math.min(window.end, a.end === null ? window.end : Date.parse(a.end)),
      ongoing: a.end === null,
    }))
    .filter((span) => span.x1 < span.x2);
}
