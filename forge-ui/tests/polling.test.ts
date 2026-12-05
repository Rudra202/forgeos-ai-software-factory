import { describe, expect, it } from 'vitest';

import { ApiError, type RunStatus } from '../lib/api';
import { isTransientError, stateAfterError, type DataState } from '../lib/dataState';
import {
  APPROVAL_POLL_MS,
  RUN_LIST_IDLE_POLL_MS,
  RUN_LIST_POLL_MS,
  RUN_POLL_MS,
  runListPollInterval,
  runPollInterval,
} from '../lib/runs';

type Run = { status: RunStatus; cancel_requested: boolean };
const ready = (run: Run): DataState<Run> => ({ status: 'ready', data: run });
/** What the run page polls with, given its data state (mirrors app/(app)/runs/[id]/page.tsx). */
const pagePoll = (state: DataState<Run>) => runPollInterval(state.status === 'ready' ? state.data : undefined);

describe('run page polling', () => {
  it('polls fast while running, slowly while waiting for approval, and stops when finished', () => {
    expect(runPollInterval({ status: 'queued', cancel_requested: false })).toBe(RUN_POLL_MS);
    expect(runPollInterval({ status: 'running', cancel_requested: false })).toBe(RUN_POLL_MS);
    expect(runPollInterval({ status: 'waiting_for_approval', cancel_requested: false })).toBe(APPROVAL_POLL_MS);
    expect(runPollInterval({ status: 'waiting_for_approval', cancel_requested: true })).toBe(RUN_POLL_MS);
    for (const status of ['completed', 'failed', 'cancelled', 'rejected'] as const) {
      expect(runPollInterval({ status, cancel_requested: false })).toBeNull();
    }
    expect(runPollInterval(undefined)).toBeNull();
  });

  it('a 401 during polling leaves the ready state, so polling stops (the auth layer redirects to login)', () => {
    let state = ready({ status: 'running', cancel_requested: false });
    expect(pagePoll(state)).toBe(RUN_POLL_MS);
    state = stateAfterError(state, new ApiError('Not authenticated', 401));
    expect(state.status).toBe('error');
    expect(pagePoll(state)).toBeNull();
  });

  it.each([403, 404])('a %i during polling (access revoked, run gone) also stops polling', (status) => {
    const state = stateAfterError(ready({ status: 'running', cancel_requested: false }), new ApiError('x', status));
    expect(state.status).toBe('error');
    expect(pagePoll(state)).toBeNull();
  });

  it('a transient failure keeps the last data on screen and keeps polling', () => {
    for (const err of [new ApiError('Cannot reach the ForgeOS API', 0), new ApiError('Bad gateway', 502)]) {
      const state = stateAfterError(ready({ status: 'running', cancel_requested: false }), err);
      expect(state).toMatchObject({ status: 'ready', data: { status: 'running' }, refreshError: err });
      expect(pagePoll(state)).toBe(RUN_POLL_MS);
    }
  });

  it('a failed first load is an error, never stale data', () => {
    expect(stateAfterError({ status: 'loading' }, new ApiError('down', 503))).toMatchObject({ status: 'error' });
  });

  it('classifies transient errors', () => {
    expect(isTransientError(new ApiError('x', 0))).toBe(true);
    expect(isTransientError(new ApiError('x', 500))).toBe(true);
    for (const status of [400, 401, 403, 404, 409, 422]) expect(isTransientError(new ApiError('x', status))).toBe(false);
  });
});

describe('project run history polling', () => {
  it('refreshes while any run can change and stops when all are finished', () => {
    expect(runListPollInterval([{ status: 'completed' }, { status: 'running' }])).toBe(RUN_LIST_POLL_MS);
    expect(runListPollInterval([{ status: 'completed' }, { status: 'waiting_for_approval' }])).toBe(RUN_LIST_IDLE_POLL_MS);
    expect(runListPollInterval([{ status: 'completed' }, { status: 'failed' }])).toBeNull();
    expect(runListPollInterval([])).toBeNull();
  });

  it('stops after a 401 on the list', () => {
    const state = stateAfterError<{ status: 'running' }[]>({ status: 'ready', data: [{ status: 'running' }] }, new ApiError('Not authenticated', 401));
    expect(runListPollInterval(state.status === 'ready' ? state.data : undefined)).toBeNull();
  });
});
