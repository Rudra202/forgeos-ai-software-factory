// QA gap tests for the runs UI layer (complements runs.test.ts; does not repeat it).
// vitest runs in a node environment (no DOM), so components are covered through the pure helpers
// that decide which controls render, and through the runsApi client with a stubbed fetch.
import { afterEach, describe, expect, it, vi } from 'vitest';

import { runsApi } from '../features/runs/api';
import { ApiError, type Role, type RunStatus } from '../lib/api';
import { canActOnRuns, canCancel, canRetry, isActive, isTerminal } from '../lib/runs';

const STATUSES: RunStatus[] = ['queued', 'running', 'waiting_for_approval', 'completed', 'failed', 'cancelled', 'rejected'];
const ROLES: Role[] = ['owner', 'editor', 'viewer'];

function stubFetch(status = 200, body: unknown = {}) {
  const fetchMock = vi.fn().mockResolvedValue(
    new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }),
  );
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function call(fetchMock: ReturnType<typeof vi.fn>) {
  const [url, init] = fetchMock.mock.calls[0]!;
  return { url: url as string, init: init as RequestInit & { headers: Record<string, string> } };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('run action visibility (drives the approve/reject/cancel/retry controls)', () => {
  it('only editors and owners may act; viewers are read-only', () => {
    expect(ROLES.filter(canActOnRuns)).toEqual(['owner', 'editor']);
  });

  it('offers retry only for failed runs and only to editors/owners', () => {
    for (const role of ROLES) {
      for (const status of STATUSES) {
        expect(canRetry({ role, status })).toBe(status === 'failed' && role !== 'viewer');
      }
    }
  });

  it('offers cancel only while the run can change and no cancel is pending', () => {
    for (const role of ROLES) {
      for (const status of STATUSES) {
        const expected = role !== 'viewer' && !isTerminal(status);
        expect(canCancel({ role, status, cancel_requested: false })).toBe(expected);
        expect(canCancel({ role, status, cancel_requested: true })).toBe(false);
      }
    }
  });

  it('every status is exactly one of active, paused or terminal (polling stops when not active)', () => {
    for (const status of STATUSES) {
      const kinds = [isActive(status), status === 'waiting_for_approval', isTerminal(status)].filter(Boolean);
      expect(kinds).toHaveLength(1);
    }
  });
});

describe('runsApi client', () => {
  it('retry POSTs to the run retry endpoint with the CSRF header and no body', async () => {
    const fetchMock = stubFetch(200, { id: 'r1', status: 'queued' });
    const result = await runsApi.retry('r1');
    const { url, init } = call(fetchMock);
    expect(url).toBe('/api/v1/runs/r1/retry');
    expect(init.method).toBe('POST');
    expect(init.headers['X-Forge-Request']).toBe('1');
    expect(init.body).toBeUndefined();
    expect(init.credentials).toBe('same-origin');
    expect(result).toEqual({ id: 'r1', status: 'queued' });
  });

  it('reject sends step and comment; cancel sends no body', async () => {
    let fetchMock = stubFetch();
    await runsApi.reject('r1', { step_key: 'review', comment: 'Too risky' });
    let req = call(fetchMock);
    expect(req.url).toBe('/api/v1/runs/r1/reject');
    expect(req.init.headers['X-Forge-Request']).toBe('1');
    expect(JSON.parse(req.init.body as string)).toEqual({ step_key: 'review', comment: 'Too risky' });

    fetchMock = stubFetch();
    await runsApi.cancel('r1');
    req = call(fetchMock);
    expect(req.url).toBe('/api/v1/runs/r1/cancel');
    expect(req.init.method).toBe('POST');
    expect(req.init.body).toBeUndefined();
  });

  it('start POSTs workflow and task to the project runs endpoint', async () => {
    const fetchMock = stubFetch(201, { id: 'r2' });
    await runsApi.start('p1', { workflow_key: 'feature_development', task: 'Add login' });
    const { url, init } = call(fetchMock);
    expect(url).toBe('/api/v1/projects/p1/runs');
    expect(JSON.parse(init.body as string)).toEqual({ workflow_key: 'feature_development', task: 'Add login' });
  });

  it('reads are GETs without the CSRF header; events request the 500 limit', async () => {
    let fetchMock = stubFetch(200, []);
    await runsApi.events('r1');
    let req = call(fetchMock);
    expect(req.url).toBe('/api/v1/runs/r1/events?limit=500');
    expect(req.init.method).toBe('GET');
    expect(req.init.headers['X-Forge-Request']).toBeUndefined();

    fetchMock = stubFetch(200, []);
    await runsApi.list('p1');
    req = call(fetchMock);
    expect(req.url).toBe('/api/v1/projects/p1/runs');
  });

  it('encodes ids so they cannot escape the run path', async () => {
    const fetchMock = stubFetch();
    await runsApi.get('../../admin?x=1');
    expect(call(fetchMock).url).toBe('/api/v1/runs/..%2F..%2Fadmin%3Fx%3D1');
  });

  it('surfaces 409 retry refusals and 404 hidden runs as ApiError with the server message', async () => {
    stubFetch(409, { detail: 'Only failed runs can be retried (status: completed)' });
    const conflict = await runsApi.retry('r1').catch((e: unknown) => e);
    expect(conflict).toBeInstanceOf(ApiError);
    expect((conflict as ApiError).status).toBe(409);
    expect((conflict as ApiError).message).toContain('Only failed runs');

    stubFetch(404, { detail: 'Run not found' });
    const hidden = await runsApi.get('someone-elses-run').catch((e: unknown) => e);
    expect((hidden as ApiError).status).toBe(404);
    expect((hidden as ApiError).message).toBe('Run not found');
  });
});
