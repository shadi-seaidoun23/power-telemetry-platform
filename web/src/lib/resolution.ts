import type { Resolution } from "../api/types";

/** Most points the chart asks for; well under the API's per-read cap (PTP_READ_MAX_POINTS). */
export const MAX_CHART_POINTS = 1500;

// Collectors sample once a second, so raw has one point per second.
const POINT_SPACING_MS: Record<Resolution, number> = {
  raw: 1_000,
  "1m": 60_000,
  "1h": 3_600_000,
};

const FINEST_FIRST: Resolution[] = ["raw", "1m", "1h"];

/** The finest resolution that keeps a range of `spanMs` within MAX_CHART_POINTS. */
export function pickResolution(spanMs: number): Resolution {
  for (const resolution of FINEST_FIRST) {
    if (spanMs / POINT_SPACING_MS[resolution] <= MAX_CHART_POINTS) return resolution;
  }
  return "1h";
}

/** The next coarser resolution (to retry with after the API's too-many-points 422), if any. */
export function coarserThan(resolution: Resolution): Resolution | null {
  return FINEST_FIRST[FINEST_FIRST.indexOf(resolution) + 1] ?? null;
}
