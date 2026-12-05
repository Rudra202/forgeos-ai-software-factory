import { afterEach, describe, expect, it, vi } from 'vitest';

import { runsApi } from '../features/runs/api';
import { ApiError, actionErrorMessage, parseRetryAfter } from '../lib/api';

const DETAIL = 'This project already has 5 workflow runs queued or running (limit 5). Wait for one to finish or cancel one.';

function stub429(retryAfter: string | null) {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (retryAfter !== null) headers['Retry-After'] = retryAfter;
  const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify({ detail: DETAIL }), { status: 429, headers }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Retry-After parsing', () => {
  it('reads delay-seconds and HTTP dates', () => {
    expect(parseRetryAfter('30')).toBe(30);
    expect(parseRetryAfter(' 0 ')).toBe(0);
    const now = Date.parse('2026-12-05T10:00:00Z');
    expect(parseRetryAfter('Sat, 05 Dec 2026 10:00:45 GMT', now)).toBe(45);
    expect(parseRetryAfter('Sat, 05 Dec 2026 09:59:00 GMT', now)).toBe(0);
  });

  it('ignores missing or malformed values', () => {
    expect(parseRetryAfter(null)).toBeUndefined();
    expect(parseRetryAfter('')).toBeUndefined();
    expect(parseRetryAfter('soon')).toBeUndefined();
    expect(parseRetryAfter('-5')).toBeUndefined();
  });
});

describe('429 on run actions (start, approve, retry)', () => {
  it.each([
    ['start', () => runsApi.start('p1', { workflow_key: 'feature_planning', task: 'Add rate limiting' })],
    ['approve', () => runsApi.approve('r1', { step_key: 'review', comment: 'ok' })],
    ['retry', () => runsApi.retry('r1')],
  ])('%s: the error carries the API detail and Retry-After seconds', async (_name, call) => {
    stub429('30');
    const err = await call().then(
      () => undefined,
      (e: unknown) => e,
    );
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 429, message: DETAIL, retryAfterSeconds: 30 });
    expect(actionErrorMessage(err as ApiError)).toBe(`${DETAIL} Try again in 30 s.`);
  });

  it('without Retry-After shows the API detail alone', async () => {
    stub429(null);
    const err = (await runsApi.retry('r1').catch((e: unknown) => e)) as ApiError;
    expect(err.retryAfterSeconds).toBeUndefined();
    expect(actionErrorMessage(err)).toBe(DETAIL);
  });

  it('other errors are shown unchanged, even if they carry Retry-After', () => {
    expect(actionErrorMessage(new ApiError('Editor role required', 403))).toBe('Editor role required');
    expect(actionErrorMessage(new ApiError('Service unavailable', 503, {}, 10))).toBe('Service unavailable');
  });
});
