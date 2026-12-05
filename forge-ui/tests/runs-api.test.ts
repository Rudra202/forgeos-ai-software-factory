import { afterEach, describe, expect, it, vi } from 'vitest';

import { runsApi } from '../features/runs/api';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

function stubFetch(response: Response) {
  const fetchMock = vi.fn().mockResolvedValue(response);
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('runsApi', () => {
  it('lists and starts runs under the project, through the same-origin proxy', async () => {
    const fetchMock = stubFetch(jsonResponse([]));
    await runsApi.list('p 1');
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/v1/projects/p%201/runs');

    fetchMock.mockResolvedValue(jsonResponse({ id: 'r1' }, 201));
    await runsApi.start('p1', { workflow_key: 'feature_planning', task: 'Add rate limiting' });
    const [url, init] = fetchMock.mock.calls[1]!;
    expect(url).toBe('/api/v1/projects/p1/runs');
    expect(init.method).toBe('POST');
    expect(init.headers['X-Forge-Request']).toBe('1');
    expect(JSON.parse(init.body)).toEqual({ workflow_key: 'feature_planning', task: 'Add rate limiting' });
  });

  it('reads events with an explicit limit and no CSRF header', async () => {
    const fetchMock = stubFetch(jsonResponse([]));
    await runsApi.events('r1');
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe('/api/v1/runs/r1/events?limit=500');
    expect(init.headers['X-Forge-Request']).toBeUndefined();
  });

  it.each([
    ['cancel', (id: string) => runsApi.cancel(id)],
    ['retry', (id: string) => runsApi.retry(id)],
  ])('%s posts with no body and the CSRF header', async (action, call) => {
    const fetchMock = stubFetch(jsonResponse({ id: 'r1' }));
    await call('r/1');
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe(`/api/v1/runs/r%2F1/${action}`);
    expect(init.method).toBe('POST');
    expect(init.body).toBeUndefined();
    expect(init.headers['X-Forge-Request']).toBe('1');
  });

  it('sends a rejection with its reason', async () => {
    const fetchMock = stubFetch(jsonResponse({ id: 'r1' }));
    await runsApi.reject('r1', { step_key: 'review', comment: 'Missing tests' });
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe('/api/v1/runs/r1/reject');
    expect(JSON.parse(init.body)).toEqual({ step_key: 'review', comment: 'Missing tests' });
  });

  it.each([
    [401, 'Not authenticated'],
    [403, 'Editor role required'],
    [404, 'Run not found'],
    [409, 'Only failed runs can be retried'],
  ])('surfaces HTTP %i with the API detail', async (status, detail) => {
    stubFetch(jsonResponse({ detail }, status));
    await expect(runsApi.retry('r1')).rejects.toMatchObject({ status, message: detail });
  });
});
