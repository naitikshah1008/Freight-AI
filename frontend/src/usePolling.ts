import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Load data now and every `ms` after, so the UI follows the worker without a refresh.
 * Changing `key` starts over (e.g. a different tenant or email); `key = null` pauses.
 */
export function usePolling<T>(key: string | null, load: () => Promise<T>, ms = 2000) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string>();
  const loadRef = useRef(load);
  loadRef.current = load;
  const runRef = useRef<() => void>(() => {});

  useEffect(() => {
    setData(undefined);
    setError(undefined);
    if (key === null) return;

    let cancelled = false;
    const run = () =>
      loadRef.current().then(
        (d) => !cancelled && (setData(d), setError(undefined)),
        (e: Error) => !cancelled && setError(e.message),
      );
    runRef.current = run;
    run();
    const id = setInterval(run, ms);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [key, ms]);

  const refresh = useCallback(() => runRef.current(), []);
  return { data, error, setData, refresh };
}
