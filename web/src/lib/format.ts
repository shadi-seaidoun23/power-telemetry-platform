import type { Capabilities } from "../api/types";

/** "never", "12 s ago", "4 min ago", "3 h ago" or "2 d ago", rounded down. */
export function formatLastSeen(lastSeenAt: string | null, nowMs: number): string {
  if (lastSeenAt === null) return "never";
  const seconds = Math.max(0, Math.floor((nowMs - Date.parse(lastSeenAt)) / 1000));
  if (seconds < 60) return `${seconds} s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return `${Math.floor(hours / 24)} d ago`;
}

/** "4 metrics from hwmon, powercap, psutil": how many metrics a Node reports, and from which Sources. */
export function summarizeCapabilities(capabilities: Capabilities): string {
  const count = capabilities.metrics.length;
  if (count === 0) return "no metrics";
  const sources = [...new Set(capabilities.metrics.map((m) => m.source))].sort();
  return `${count} ${count === 1 ? "metric" : "metrics"} from ${sources.join(", ")}`;
}

/**
 * How long an Anomaly lasted: "45 s", "5 min", "2 h 30 min"; one without an end
 * (still in progress) reads "ongoing, 4 min so far", measured to `now`.
 */
export function formatDuration(start: string, end: string | null, now: number = Date.now()): string {
  if (end === null) return `ongoing, ${formatSpan(now - Date.parse(start))} so far`;
  return formatSpan(Date.parse(end) - Date.parse(start));
}

function formatSpan(ms: number): string {
  const seconds = Math.max(0, Math.round(ms / 1000));
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const rest = minutes % 60;
  return `${Math.floor(minutes / 60)} h${rest ? ` ${rest} min` : ""}`;
}

/** A Sample value with its unit: whole numbers from 100 up, one decimal below. */
export function formatValue(value: number, unit: string | null): string {
  const number = Math.abs(value) >= 100 ? value.toFixed(0) : value.toFixed(1);
  if (unit === null) return number;
  return unit === "%" ? `${number}%` : `${number} ${unit}`;
}
