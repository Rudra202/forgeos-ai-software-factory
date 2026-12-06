import { describe, expect, it, vi } from 'vitest';

import { apiRequest } from '../lib/api';
import { canActOnRuns, canCancel, canRetry, formatDuration, inputFields, isActive, retryLimitReached, retrySummary, isTerminal, outputFields, runStatusLabel, runStatusTone, stepStatusLabel, stepStatusTone } from '../lib/runs';

describe('run status helpers', () => {
  it('classifies terminal and active states', () => {
    expect(['completed', 'failed', 'cancelled', 'rejected'].every((s) => isTerminal(s as never))).toBe(true);
    expect(isTerminal('waiting_for_approval')).toBe(false);
    expect(isActive('running')).toBe(true);
    expect(isActive('queued')).toBe(true);
    expect(isActive('waiting_for_approval')).toBe(false);
  });

  it('labels and colours statuses', () => {
    expect(runStatusLabel('waiting_for_approval')).toBe('Waiting for approval');
    expect(runStatusTone('failed')).toBe('red');
    expect(runStatusTone('completed')).toBe('green');
    expect(stepStatusLabel('pending')).toBe('Not run');
    expect(stepStatusTone('interrupted')).toBe('red');
    expect(stepStatusTone('awaiting_approval')).toBe('amber');
  });

  it('formats durations', () => {
    expect(formatDuration(null, null)).toBe('—');
    expect(formatDuration('2026-12-05T10:00:00Z', '2026-12-05T10:00:00.250Z')).toBe('250 ms');
    expect(formatDuration('2026-12-05T10:00:00Z', '2026-12-05T10:00:42Z')).toBe('42s');
    expect(formatDuration('2026-12-05T10:00:00Z', '2026-12-05T10:02:05Z')).toBe('2m 5s');
    expect(formatDuration('2026-12-05T10:00:00Z', null, Date.parse('2026-12-05T10:00:03Z'))).toBe('3s');
  });

  it('extracts agent output fields without provider metadata', () => {
    const fields = outputFields({ goal: 'Ship it', requirements: ['a', 'b'], provider: 'mock', model: 'm', simulated: true });
    expect(fields).toEqual([
      { key: 'goal', label: 'Goal', value: 'Ship it' },
      { key: 'requirements', label: 'Requirements', value: ['a', 'b'] },
    ]);
    expect(outputFields(null)).toEqual([]);
  });
});

describe('step input and retry display', () => {
  it('turns an input snapshot into display fields', () => {
    expect(inputFields(null)).toEqual([]);
    expect(inputFields({ params: { depth: 2 }, previous_steps: [{ step_key: 'plan', status: 'approved' }] })).toEqual([
      { key: 'params', label: 'Parameters', value: JSON.stringify({ depth: 2 }, null, 2) },
      { key: 'previous_steps', label: 'Received results from', value: ['plan (approved)'] },
    ]);
    expect(inputFields({ params: {}, previous_steps: [] })[0]!.value).toBe('None');
  });

  it('summarises retries', () => {
    expect(retrySummary(0)).toBe('');
    expect(retrySummary(1)).toBe('Retried 1 time');
    expect(retrySummary(4)).toBe('Retried 4 times');
  });
});

describe('run permissions', () => {
  it('lets only editors and owners act', () => {
    expect(canActOnRuns('owner')).toBe(true);
    expect(canActOnRuns('editor')).toBe(true);
    expect(canActOnRuns('viewer')).toBe(false);
  });

  it('offers retry only for failed runs to editors and owners', () => {
    expect(canRetry({ status: 'failed', role: 'editor' })).toBe(true);
    expect(canRetry({ status: 'failed', role: 'owner' })).toBe(true);
    expect(canRetry({ status: 'failed', role: 'viewer' })).toBe(false);
    for (const status of ['queued', 'running', 'waiting_for_approval', 'completed', 'cancelled', 'rejected'] as const) {
      expect(canRetry({ status, role: 'owner' })).toBe(false);
    }
  });

  it('stops offering retry once the retry limit is used up', () => {
    expect(canRetry({ status: 'failed', role: 'owner', retry_count: 2, retry_limit: 3 })).toBe(true);
    expect(canRetry({ status: 'failed', role: 'owner', retry_count: 3, retry_limit: 3 })).toBe(false);
    expect(canRetry({ status: 'failed', role: 'owner', retry_count: 0, retry_limit: 0 })).toBe(false);
    expect(retryLimitReached({ retry_count: 3, retry_limit: 3 })).toBe(true);
    expect(retryLimitReached({ retry_count: 1, retry_limit: 3 })).toBe(false);
    expect(retryLimitReached({})).toBe(false); // older API responses without the field
  });

  it('offers cancel only while the run can still change', () => {
    expect(canCancel({ status: 'running', role: 'editor', cancel_requested: false })).toBe(true);
    expect(canCancel({ status: 'waiting_for_approval', role: 'owner', cancel_requested: false })).toBe(true);
    expect(canCancel({ status: 'running', role: 'editor', cancel_requested: true })).toBe(false);
    expect(canCancel({ status: 'running', role: 'viewer', cancel_requested: false })).toBe(false);
    expect(canCancel({ status: 'failed', role: 'owner', cancel_requested: false })).toBe(false);
  });
});

describe('runs API calls', () => {
  it('sends approval with CSRF header to the run endpoint', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    await apiRequest('/runs/abc/approve', { method: 'POST', body: { step_key: 'review', comment: '' }, fetchImpl });
    const [url, init] = fetchImpl.mock.calls[0]!;
    expect(url).toBe('/api/v1/runs/abc/approve');
    expect(init.headers['X-Forge-Request']).toBe('1');
    expect(JSON.parse(init.body)).toEqual({ step_key: 'review', comment: '' });
  });
});
