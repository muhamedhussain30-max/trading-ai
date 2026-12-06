/**
 * Generic data-fetching hook with loading/error state.
 */
import { useCallback, useEffect, useRef, useState } from 'react';

export interface UseApiState<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  refetch: () => void;
}

export function useApi<T>(
  fetcher: () => Promise<T>,
  deps: unknown[] = [],
  options: { autoFetch?: boolean; interval?: number } = {},
): UseApiState<T> {
  const { autoFetch = true, interval } = options;
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(autoFetch);
  const [error, setError] = useState<string | null>(null);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;

  const execute = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await fetcherRef.current();
      setData(result);
    } catch (err: unknown) {
      const msg =
        err instanceof Error ? err.message : 'An unexpected error occurred';
      setError(msg);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (autoFetch) execute();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoFetch, ...deps]);

  useEffect(() => {
    if (!interval) return;
    const id = setInterval(execute, interval);
    return () => clearInterval(id);
  }, [execute, interval]);

  return { data, loading, error, refetch: execute };
}
