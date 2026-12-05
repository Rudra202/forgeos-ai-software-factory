import { afterEach, describe, expect, it, vi } from 'vitest';

import { runsApi } from '../features/runs/api';
import { RUN_PAGE_SIZE, combineRunHistory, hasMoreRuns } from '../lib/runs';

afterEach(() => {
  vi.unstubAllGlobals();
});

function stubFetch(body: unknown, status = 200) {
  const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('run history paging (GET /projects/{id}/runs?before=&limit=)', () => {
  it('keeps the first-page request unchanged and pages older runs with before=', async () => {
    const fetchMock = stubFetch([]);
    await runsApi.list('p1');
    await runsApi.list('p1', undefined, { before: 'run-50', limit: RUN_PAGE_SIZE });
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual(['/api/v1/projects/p1/runs', '/api/v1/projects/p1/runs?before=run-50&limit=50']);
  });

  it('surfaces a 404 for a cursor that is not a run of the project', async () => {
    stubFetch({ detail: 'Run not found' }, 404);
    await expect(runsApi.list('p1', undefined, { before: 'other-project-run' })).rejects.toMatchObject({ status: 404 });
  });

  it('treats a short page as the last and a full one as possibly followed by more', () => {
    expect(hasMoreRuns(50)).toBe(true);
    expect(hasMoreRuns(49)).toBe(false);
    expect(hasMoreRuns(0)).toBe(false);
    expect(hasMoreRuns(10, 10)).toBe(true);
  });

  it('appends older pages after the polled first page without duplicates; the first page wins', () => {
    const first = [
      { id: 'c', status: 'running' },
      { id: 'b', status: 'completed' },
    ];
    // A new run pushed "b" onto the older page too, with a stale status.
    const older = [
      { id: 'b', status: 'running' },
      { id: 'a', status: 'failed' },
      { id: 'a', status: 'failed' },
    ];
    expect(combineRunHistory(first, older)).toEqual([
      { id: 'c', status: 'running' },
      { id: 'b', status: 'completed' },
      { id: 'a', status: 'failed' },
    ]);
    expect(combineRunHistory(first, [])).toEqual(first);
  });
});
