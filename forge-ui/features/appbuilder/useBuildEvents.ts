'use client';

import { useEffect, useRef, useState } from 'react';

import { appBuilderApi } from '@/features/appbuilder/api';
import { useAuth } from '@/features/auth/AuthProvider';
import { ApiError } from '@/lib/api';
import { eventsPollInterval, mergeEvents, type BuildEvent, type BuildStatus } from '@/lib/appbuilder';

export interface BuildEventsState {
  events: BuildEvent[];
  loading: boolean;
  error: string | null;
  done: boolean;
}

const MAX_PAGES_PER_TICK = 3;

/**
 * Stage events of one version, read from the API with `after=next_after`. While the build is active it polls every
 * second; once the API answers `done` it stops. Switching versions starts over.
 */
export function useBuildEvents(projectId: string, version: number | null, status: BuildStatus | undefined): BuildEventsState {
  const { handleUnauthorized } = useAuth();
  const [state, setState] = useState<BuildEventsState>({ events: [], loading: version !== null, error: null, done: false });
  const cursor = useRef(0);
  const key = `${projectId}:${version}`;
  const keyRef = useRef(key);

  // Reset when the version changes.
  useEffect(() => {
    keyRef.current = key;
    cursor.current = 0;
    setState({ events: [], loading: version !== null, error: null, done: false });
  }, [key, version]);

  const pollMs = eventsPollInterval(status, state.done);

  useEffect(() => {
    if (version === null) return;
    const controller = new AbortController();
    const myKey = key;
    let busy = false;
    const tick = async () => {
      if (busy || (typeof document !== 'undefined' && document.visibilityState === 'hidden')) return;
      busy = true;
      try {
        for (let page = 0; page < MAX_PAGES_PER_TICK; page++) {
          const res = await appBuilderApi.events(projectId, version, cursor.current, controller.signal);
          if (controller.signal.aborted || keyRef.current !== myKey) return;
          const advanced = res.next_after > cursor.current;
          cursor.current = Math.max(cursor.current, res.next_after);
          setState((s) => ({ events: mergeEvents(s.events, res.events), loading: false, error: null, done: res.done }));
          if (!advanced || res.events.length === 0) break;
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        const apiErr = err instanceof ApiError ? err : new ApiError('Unexpected error', 0);
        if (apiErr.status === 401) handleUnauthorized();
        const message = apiErr.status === 404 ? 'Activity for this version is not available.' : apiErr.message;
        setState((s) => ({ ...s, loading: false, error: message }));
      } finally {
        busy = false;
      }
    };
    void tick();
    if (pollMs === null) return () => controller.abort();
    const id = window.setInterval(() => void tick(), pollMs);
    return () => {
      window.clearInterval(id);
      controller.abort();
    };
    // Re-run when the build changes state (e.g. finishes) so the final events are fetched.
  }, [key, projectId, version, pollMs, status, handleUnauthorized]);

  return state;
}
