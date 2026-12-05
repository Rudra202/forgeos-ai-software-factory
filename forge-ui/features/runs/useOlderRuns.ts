'use client';

import { useCallback, useEffect, useState } from 'react';

import { useMutation } from '@/hooks/useApiData';
import type { RunSummary } from '@/lib/api';
import { RUN_PAGE_SIZE, combineRunHistory, hasMoreRuns } from '@/lib/runs';

import { runsApi } from './api';

/**
 * "Load older runs" for a project's history. `firstPage` is the polled newest page; older pages are
 * fetched with `before=<last run shown>` and kept until the project changes. Older pages are not polled.
 */
export function useOlderRuns(projectId: string, firstPage: RunSummary[] | undefined) {
  const [older, setOlder] = useState<RunSummary[]>([]);
  /** Length of the last older page fetched; null until the first "Load older runs". */
  const [lastPageLength, setLastPageLength] = useState<number | null>(null);
  const [error, setError] = useState<string>();
  const { pending, run: mutate } = useMutation();

  useEffect(() => {
    setOlder([]);
    setLastPageLength(null);
    setError(undefined);
  }, [projectId]);

  const runs = firstPage ? combineRunHistory(firstPage, older) : undefined;
  // A short page (first or older) is the last one; a full last page is followed by one empty page.
  const hasMore = firstPage !== undefined && hasMoreRuns(lastPageLength ?? firstPage.length);

  const loadOlder = useCallback(async () => {
    const last = runs?.at(-1);
    if (!last) return;
    setError(undefined);
    const result = await mutate(() => runsApi.list(projectId, undefined, { before: last.id, limit: RUN_PAGE_SIZE }));
    if (!result.ok) {
      setError(result.error.status === 404 ? 'The run list changed; refresh to start again.' : result.error.message);
      return;
    }
    setOlder((prev) => [...prev, ...result.data]);
    setLastPageLength(result.data.length);
  }, [mutate, projectId, runs]);

  return { runs, hasMore, loadOlder, pending, error };
}
