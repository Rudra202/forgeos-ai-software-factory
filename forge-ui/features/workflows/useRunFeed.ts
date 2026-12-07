'use client';

import { useCallback, useEffect, useState } from 'react';

import { runsApi } from '@/features/runs/api';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import type { RunFeedItem, RunStatus } from '@/lib/api';
import { combineRunHistory, hasMoreRuns } from '@/lib/runs';
import { feedPollInterval } from '@/lib/workflows';

/**
 * The cross-project run feed (`GET /runs`). The newest page is polled while it contains runs that can still change;
 * older pages are fetched on demand with `before=<last run shown>` and reset when the filter changes.
 */
export function useRunFeed(statuses: RunStatus[] | null, limit: number) {
  const key = statuses ? statuses.join(',') : 'all';
  const first = useApiData((signal) => runsApi.feed(statuses, limit, signal), [key, limit]);
  const [older, setOlder] = useState<RunFeedItem[]>([]);
  const [lastPageLength, setLastPageLength] = useState<number | null>(null);
  const [olderError, setOlderError] = useState<string>();
  const { pending, run: mutate } = useMutation();

  useEffect(() => {
    setOlder([]);
    setLastPageLength(null);
    setOlderError(undefined);
  }, [key, limit]);

  const firstPage = first.status === 'ready' ? first.data : undefined;
  const pollMs = feedPollInterval(firstPage);
  useInterval(first.reload, pollMs ?? 0, pollMs !== null);

  const runs = firstPage ? combineRunHistory(firstPage, older) : undefined;
  const hasMore = firstPage !== undefined && hasMoreRuns(lastPageLength ?? firstPage.length, limit);

  const loadOlder = useCallback(async () => {
    const last = runs?.at(-1);
    if (!last) return;
    setOlderError(undefined);
    const result = await mutate(() => runsApi.feed(statuses, limit, undefined, last.id));
    if (!result.ok) {
      setOlderError(result.error.status === 404 ? 'The run list changed; refresh to start again.' : result.error.message);
      return;
    }
    setOlder((prev) => [...prev, ...result.data]);
    setLastPageLength(result.data.length);
  }, [mutate, statuses, limit, runs]);

  return { first, runs, hasMore, loadOlder, loadingOlder: pending, olderError, live: pollMs !== null };
}
