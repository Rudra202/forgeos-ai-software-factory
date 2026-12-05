/** Pure helpers for presenting workflow runs (no React, unit-tested). */

import type { Role, RunDetail, RunEvent, RunStatus, StepInput, StepStatus } from './api';

export type Tone = 'neutral' | 'indigo' | 'green' | 'amber' | 'red';

const TERMINAL: ReadonlySet<RunStatus> = new Set(['completed', 'failed', 'cancelled', 'rejected']);

export function isTerminal(status: RunStatus): boolean {
  return TERMINAL.has(status);
}

/** Runs whose state can change without user action and should be polled. */
export function isActive(status: RunStatus): boolean {
  return status === 'queued' || status === 'running';
}

/** Editors and owners may act on runs (start, approve/reject, cancel, retry); viewers only read. */
export function canActOnRuns(role: Role): boolean {
  return role === 'owner' || role === 'editor';
}

/** Cancel is offered while the run can still change and no cancellation is pending. */
export function canCancel(run: Pick<RunDetail, 'status' | 'role' | 'cancel_requested'>): boolean {
  return canActOnRuns(run.role) && !isTerminal(run.status) && !run.cancel_requested;
}

/** Retry resumes a failed run in place (POST /runs/{id}/retry; the API answers 409 for any other status). */
export function canRetry(run: Pick<RunDetail, 'status' | 'role'>): boolean {
  return canActOnRuns(run.role) && run.status === 'failed';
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

export interface DisplayField {
  key: string;
  label: string;
  value: string | string[];
}

const META_KEYS = new Set(['provider', 'model', 'simulated']);

/** Split agent output into displayable fields (lists and text), hiding provider metadata. */
export function outputFields(output: Record<string, unknown> | null): DisplayField[] {
  if (!output) return [];
  return Object.entries(output)
    .filter(([key]) => !META_KEYS.has(key))
    .map(([key, value]) => ({
      key,
      label: key.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase()),
      value: Array.isArray(value) ? value.map(String) : typeof value === 'string' ? value : JSON.stringify(value),
    }));
}

/** Display fields for a step's input snapshot: its parameters (JSON) and the earlier steps whose results it received. */
export function inputFields(input: StepInput | null): DisplayField[] {
  if (!input) return [];
  const params = input.params ?? {};
  return [
    { key: 'params', label: 'Parameters', value: Object.keys(params).length ? JSON.stringify(params, null, 2) : 'None' },
    {
      key: 'previous_steps',
      label: 'Received results from',
      value: (input.previous_steps ?? []).map((p) => `${p.step_key} (${p.status})`),
    },
  ];
}

/** "Retried 2 times" — empty when the run was never retried. */
export function retrySummary(retryCount: number): string {
  if (retryCount <= 0) return '';
  return `Retried ${retryCount} ${retryCount === 1 ? 'time' : 'times'}`;
}

// ---- event log paging ----------------------------------------------------------------------------

/** Page size for GET /runs/{id}/events (the API allows at most 500). */
export const EVENT_PAGE_SIZE = 500;
/** Events kept in memory on the run page; older ones are dropped. */
export const MAX_EVENTS_KEPT = 2000;

/**
 * Fetch every event after `after`, page by page, until a page comes back short.
 * Stops early if the API ever returns a page whose ids do not advance (guards against looping forever).
 */
export async function fetchEventPages(
  fetchPage: (after: number, limit: number) => Promise<RunEvent[]>,
  after = 0,
  limit = EVENT_PAGE_SIZE,
): Promise<RunEvent[]> {
  const collected: RunEvent[] = [];
  let cursor = after;
  for (;;) {
    const page = await fetchPage(cursor, limit);
    collected.push(...page);
    const next = page.reduce((max, e) => Math.max(max, e.id), cursor);
    if (page.length < limit || next <= cursor) return collected;
    cursor = next;
  }
}

/** Merge new events into the kept list: dedupe by id, keep ascending order, keep only the newest `cap`. */
export function mergeEvents(
  existing: RunEvent[],
  incoming: RunEvent[],
  cap = MAX_EVENTS_KEPT,
): { events: RunEvent[]; truncated: boolean } {
  const byId = new Map<number, RunEvent>();
  for (const e of existing) byId.set(e.id, e);
  for (const e of incoming) byId.set(e.id, e);
  const all = [...byId.values()].sort((a, b) => a.id - b.id);
  return all.length > cap ? { events: all.slice(-cap), truncated: true } : { events: all, truncated: false };
}

/**
 * Wrap an async task so calls never overlap and are never lost: a call made while the task is running
 * schedules exactly one more run after it finishes (several such calls coalesce into that one run).
 * The task must handle its own errors; a throw ends the current run and is passed to its callers.
 */
export function singleFlight(task: () => Promise<void>): () => Promise<void> {
  let running: Promise<void> | null = null;
  let again = false;
  return () => {
    if (running) {
      again = true;
      return running;
    }
    running = (async () => {
      try {
        do {
          again = false;
          await task();
        } while (again);
      } finally {
        running = null;
      }
    })();
    return running;
  };
}
