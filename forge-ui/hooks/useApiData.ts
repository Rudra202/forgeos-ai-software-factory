'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { useAuth } from '@/features/auth/AuthProvider';
import { ApiError } from '@/lib/api';
import { stateAfterError, type DataState } from '@/lib/dataState';

export type { DataState };

/**
 * Load data from the API with loading/error states and a `reload()`.
 * A 401 means the session expired or was revoked: hand off to the auth layer (redirect to login).
 * A transient failure of a reload keeps the data on screen with `refreshError` (see `stateAfterError`).
 */
export function useApiData<T>(loader: (signal: AbortSignal) => Promise<T>, deps: unknown[]) {
  const { handleUnauthorized } = useAuth();
  const [state, setState] = useState<DataState<T>>({ status: 'loading' });
  const [version, setVersion] = useState(0);
  const loaderRef = useRef(loader);
  loaderRef.current = loader;
  const depsKey = JSON.stringify(deps);
  const lastKey = useRef<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    // New resource -> show loading; same resource reloaded -> keep current data visible.
    if (lastKey.current !== depsKey) setState({ status: 'loading' });
    lastKey.current = depsKey;
    loaderRef
      .current(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setState({ status: 'ready', data });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        const apiErr = err instanceof ApiError ? err : new ApiError('Unexpected error', 0);
        if (apiErr.status === 401) handleUnauthorized();
        setState((prev) => stateAfterError(prev, apiErr));
      });
    return () => controller.abort();
  }, [depsKey, version, handleUnauthorized]); // loader is read via ref; callers list its inputs in `deps`

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  return { ...state, reload };
}

/** Wrap a mutation: tracks pending state, maps 401 to the auth layer, returns the ApiError otherwise. */
export function useMutation() {
  const { handleUnauthorized } = useAuth();
  const [pending, setPending] = useState(false);

  const run = useCallback(
    async <T,>(fn: () => Promise<T>): Promise<{ ok: true; data: T } | { ok: false; error: ApiError }> => {
      setPending(true);
      try {
        return { ok: true, data: await fn() };
      } catch (err) {
        const apiErr = err instanceof ApiError ? err : new ApiError('Unexpected error', 0);
        if (apiErr.status === 401) handleUnauthorized();
        return { ok: false, error: apiErr };
      } finally {
        setPending(false);
      }
    },
    [handleUnauthorized],
  );
  return { pending, run };
}
