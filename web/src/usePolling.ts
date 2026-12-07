import { useEffect, useRef, useState } from "react";

export const POLL_INTERVAL_MS = 5_000;

export interface Polled<T> {
  data: T | undefined;
  error: Error | undefined;
  /** When the last successful load finished (epoch ms). */
  updatedAt: number | undefined;
}

/**
 * Calls `load` now and then every `intervalMs` after each call settles, and again
 * from scratch whenever `key` changes. The last good data stays shown through errors.
 */
export function usePolling<T>(
  key: string,
  load: (signal: AbortSignal) => Promise<T>,
  intervalMs = POLL_INTERVAL_MS,
): Polled<T> {
  const [state, setState] = useState<Polled<T> & { key: string }>({
    key,
    data: undefined,
    error: undefined,
    updatedAt: undefined,
  });
  const loadRef = useRef(load);
  useEffect(() => {
    loadRef.current = load;
  });

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;

    const tick = async () => {
      try {
        const data = await loadRef.current(controller.signal);
        if (controller.signal.aborted) return;
        setState({ key, data, error: undefined, updatedAt: Date.now() });
      } catch (error) {
        if (controller.signal.aborted) return;
        setState((prev) => ({
          ...(prev.key === key ? prev : { data: undefined, updatedAt: undefined }),
          key,
          error: error instanceof Error ? error : new Error(String(error)),
        }));
      }
      timer = setTimeout(tick, intervalMs);
    };
    void tick();

    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [key, intervalMs]);

  // Data loaded for an earlier key (another Node or range) is not shown for this one.
  if (state.key !== key) return { data: undefined, error: undefined, updatedAt: undefined };
  return state;
}
