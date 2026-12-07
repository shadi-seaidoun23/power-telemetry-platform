// Typed client for the /v1 API, one function per endpoint the dashboard reads.
import type { Anomaly, MetricSeries, Node, Resolution } from "./types";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
  }
}

/** Anomalies, or `available: false` while the API has no `/v1/anomalies` (ticket 09). */
export type AnomalyFeed = { available: true; anomalies: Anomaly[] } | { available: false };

async function getJson<T>(path: string, params: Record<string, string>, signal?: AbortSignal): Promise<T> {
  const query = new URLSearchParams(params).toString();
  const response = await fetch(query ? `${path}?${query}` : path, { signal });
  if (!response.ok) throw new ApiError(response.status, await errorDetail(response));
  return (await response.json()) as T;
}

async function errorDetail(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
  } catch {
    // Not JSON: fall through to the status text.
  }
  return `${response.status} ${response.statusText}`.trim();
}

export function listNodes(signal?: AbortSignal): Promise<Node[]> {
  return getJson<Node[]>("/v1/nodes", {}, signal);
}

export function getMetrics(
  nodeId: string,
  query: { metric: string; start: Date; end: Date; resolution: Resolution },
  signal?: AbortSignal,
): Promise<MetricSeries> {
  return getJson<MetricSeries>(
    `/v1/nodes/${encodeURIComponent(nodeId)}/metrics`,
    {
      metric: query.metric,
      start: query.start.toISOString(),
      end: query.end.toISOString(),
      resolution: query.resolution,
    },
    signal,
  );
}

export async function listAnomalies(
  query: { start: Date; end: Date; node?: string },
  signal?: AbortSignal,
): Promise<AnomalyFeed> {
  const params: Record<string, string> = { start: query.start.toISOString(), end: query.end.toISOString() };
  if (query.node) params.node = query.node;
  try {
    return { available: true, anomalies: await getJson<Anomaly[]>("/v1/anomalies", params, signal) };
  } catch (error) {
    // Until ticket 09 ships the endpoint, the API answers 404 for this route.
    if (error instanceof ApiError && error.status === 404) return { available: false };
    throw error;
  }
}
