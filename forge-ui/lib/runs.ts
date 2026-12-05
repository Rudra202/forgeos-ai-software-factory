/** Pure helpers for presenting workflow runs (no React, unit-tested). */

import type { RunStatus, StepStatus } from './api';

export type Tone = 'neutral' | 'indigo' | 'green' | 'amber' | 'red';

const TERMINAL: ReadonlySet<RunStatus> = new Set(['completed', 'failed', 'cancelled', 'rejected']);

export function isTerminal(status: RunStatus): boolean {
  return TERMINAL.has(status);
}

/** Runs whose state can change without user action and should be polled. */
export function isActive(status: RunStatus): boolean {
  return status === 'queued' || status === 'running';
}

export function runStatusLabel(status: RunStatus): string {
  return status === 'waiting_for_approval' ? 'Waiting for approval' : status.charAt(0).toUpperCase() + status.slice(1);
}

export function runStatusTone(status: RunStatus): Tone {
  switch (status) {
    case 'completed':
      return 'green';
    case 'failed':
    case 'rejected':
      return 'red';
    case 'waiting_for_approval':
      return 'amber';
    case 'running':
    case 'queued':
      return 'indigo';
    default:
      return 'neutral';
  }
}

export function stepStatusLabel(status: StepStatus): string {
  const labels: Partial<Record<StepStatus, string>> = {
    pending: 'Not run',
    awaiting_approval: 'Awaiting approval',
    interrupted: 'Interrupted',
  };
  return labels[status] ?? status.charAt(0).toUpperCase() + status.slice(1);
}

export function stepStatusTone(status: StepStatus): Tone {
  switch (status) {
    case 'succeeded':
    case 'approved':
      return 'green';
    case 'failed':
    case 'rejected':
    case 'interrupted':
      return 'red';
    case 'awaiting_approval':
      return 'amber';
    case 'running':
      return 'indigo';
    default:
      return 'neutral';
  }
}

export function formatDuration(start: string | null, end: string | null, now: number = Date.now()): string {
  if (!start) return '—';
  const ms = Math.max(0, (end ? Date.parse(end) : now) - Date.parse(start));
  if (ms < 1000) return `${ms} ms`;
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s}s`;
  return `${Math.floor(s / 60)}m ${s % 60}s`;
}

const META_KEYS = new Set(['provider', 'model', 'simulated']);

/** Split agent output into displayable fields (lists and text), hiding provider metadata. */
export function outputFields(output: Record<string, unknown> | null): { key: string; label: string; value: string | string[] }[] {
  if (!output) return [];
  return Object.entries(output)
    .filter(([key]) => !META_KEYS.has(key))
    .map(([key, value]) => ({
      key,
      label: key.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase()),
      value: Array.isArray(value) ? value.map(String) : typeof value === 'string' ? value : JSON.stringify(value),
    }));
}
