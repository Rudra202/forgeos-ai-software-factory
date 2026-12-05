import { describe, expect, it, vi } from 'vitest';

import { apiRequest } from '../lib/api';
import { formatDuration, isActive, isTerminal, outputFields, runStatusLabel, runStatusTone, stepStatusLabel, stepStatusTone } from '../lib/runs';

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
