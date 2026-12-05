'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { useAuth } from '@/features/auth/AuthProvider';
import { ApiError, type RunEvent } from '@/lib/api';
import { fetchEventPages, mergeEvents, singleFlight } from '@/lib/runs';

import { runsApi } from './api';

interface EventsState {
  events?: RunEvent[];
  /** True once older events have been dropped to respect MAX_EVENTS_KEPT. */
  truncated: boolean;
  loading: boolean;
  error?: string;
}

/**
 * Run event log with incremental paging: the first load pages through every event, and each
 * `fetchNew()` (poll tick, refresh, status change) asks only for events after the newest id already seen.
 * Calls made while a fetch is in flight are not dropped: one more fetch follows it (`singleFlight`).
 */
export function useRunEvents(runId: string) {
  const { handleUnauthorized } = useAuth();
  const unauthorizedRef = useRef(handleUnauthorized);
  unauthorizedRef.current = handleUnauthorized;
  const [state, setState] = useState<EventsState>({ loading: true, truncated: false });
  const lastId = useRef(0);
  const generation = useRef(0);
  const controllerRef = useRef<AbortController | null>(null);
  const disposed = useRef(false);

  const fetchOnce = useCallback(async () => {
    if (disposed.current) return; // unmounted: drop a fetch queued by singleFlight
    const gen = generation.current;
    const controller = new AbortController();
    controllerRef.current = controller;
    try {
      const incoming = await fetchEventPages((after, limit) => runsApi.events(runId, controller.signal, { after, limit }), lastId.current);
      if (gen !== generation.current) return;
      lastId.current = incoming.reduce((max, e) => Math.max(max, e.id), lastId.current);
      setState((prev) => {
        const merged = mergeEvents(prev.events ?? [], incoming);
        return { events: merged.events, truncated: prev.truncated || merged.truncated, loading: false };
      });
    } catch (err) {
      if (controller.signal.aborted || gen !== generation.current) return;
      const apiErr = err instanceof ApiError ? err : new ApiError('Unexpected error', 0);
      if (apiErr.status === 401) unauthorizedRef.current();
      setState((prev) => ({ ...prev, loading: false, error: apiErr.message }));
    }
  }, [runId]);
  const fetchNew = useMemo(() => singleFlight(fetchOnce), [fetchOnce]);

  useEffect(() => {
    disposed.current = false;
    generation.current += 1;
    lastId.current = 0;
    setState({ loading: true, truncated: false });
    void fetchNew();
    return () => {
      disposed.current = true;
      controllerRef.current?.abort();
    };
  }, [fetchNew]);

  return { ...state, fetchNew };
}
