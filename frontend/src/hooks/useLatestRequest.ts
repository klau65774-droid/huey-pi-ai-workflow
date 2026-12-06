import { useCallback, useLayoutEffect, useRef, useState } from "react";
import { ApiClientError, isAbortError } from "../api/client";

export function useLatestRequest(active: boolean) {
  const controller = useRef<AbortController | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useLayoutEffect(() => {
    if (!active) setLoading(false);
    return () => {
      controller.current?.abort();
      controller.current = null;
    };
  }, [active]);

  const run = useCallback(async <T>(
    request: (signal: AbortSignal) => Promise<T>,
    onSuccess: (data: T) => void,
    failureMessage: string,
  ) => {
    controller.current?.abort();
    const current = new AbortController();
    controller.current = current;
    setLoading(true);
    setError(null);
    try {
      const data = await request(current.signal);
      if (!current.signal.aborted) onSuccess(data);
    } catch (err) {
      if (current.signal.aborted || isAbortError(err)) return;
      setError(err instanceof ApiClientError ? err.message : failureMessage);
    } finally {
      if (controller.current === current) {
        controller.current = null;
        setLoading(false);
      }
    }
  }, []);

  return { run, loading, error };
}
