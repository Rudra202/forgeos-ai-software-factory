/** Pure helpers for presenting workflow runs (no React, unit-tested). */

import type { Role, RunDetail, RunEvent, RunStatus, RunStep, RunSummary, StepInput, StepStatus } from './api';
import type { StatusTone } from '@/components/ui';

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

type RetryInfo = Pick<RunDetail, 'status' | 'role'> & Partial<Pick<RunDetail, 'retry_count' | 'retry_limit'>>;

/** True once a run has used every retry the API allows (it then answers 409; start a new run instead). */
export function retryLimitReached(run: Partial<Pick<RunDetail, 'retry_count' | 'retry_limit'>>): boolean {
  return run.retry_limit !== undefined && run.retry_count !== undefined && run.retry_count >= run.retry_limit;
}

/** Retry resumes a failed run in place (POST /runs/{id}/retry; the API answers 409 for any other status). */
export function canRetry(run: RetryInfo): boolean {
  return canActOnRuns(run.role) && run.status === 'failed' && !retryLimitReached(run);
}

/** Poll intervals (ms). Runs waiting for a human change only when someone acts, so they are polled slowly. */
export const RUN_POLL_MS = 1500;
export const APPROVAL_POLL_MS = 5000;
export const RUN_LIST_POLL_MS = 3000;
export const RUN_LIST_IDLE_POLL_MS = 10000;

/**
 * How often the run page should poll, or null to stop. Waiting-for-approval runs are still polled so a
 * decision or cancellation by another user shows up (and a stale approval form is not acted on).
 */
export function runPollInterval(run: Pick<RunDetail, 'status' | 'cancel_requested'> | undefined): number | null {
  if (!run) return null; // not loaded, or failed (e.g. 401 session expired): no polling
  if (isActive(run.status) || (run.cancel_requested && !isTerminal(run.status))) return RUN_POLL_MS;
  if (run.status === 'waiting_for_approval') return APPROVAL_POLL_MS;
  return null;
}

/** Poll interval for a project's run history, or null when every listed run is finished. */
export function runListPollInterval(runs: Pick<RunSummary, 'status'>[] | undefined): number | null {
  if (!runs) return null;
  if (runs.some((r) => isActive(r.status))) return RUN_LIST_POLL_MS;
  if (runs.some((r) => r.status === 'waiting_for_approval')) return RUN_LIST_IDLE_POLL_MS;
  return null;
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

/** Single source of run status presentation for the design system's `StatusPill` (dashboard, workflows, agents). */
export function runStatusMeta(status: RunStatus): { label: string; tone: StatusTone } {
  const tone: Record<RunStatus, StatusTone> = {
    queued: 'neutral',
    running: 'running',
    waiting_for_approval: 'warning',
    completed: 'success',
    failed: 'danger',
    rejected: 'danger',
    cancelled: 'neutral',
  };
  return { label: runStatusLabel(status), tone: tone[status] ?? 'neutral' };
}

/** Step presentation. `skipped` is deliberately neutral (never success-green) so it can't be mistaken for "done". */
export function stepStatusMeta(status: StepStatus): { label: string; tone: StatusTone } {
  const tone: Record<StepStatus, StatusTone> = {
    pending: 'neutral',
    running: 'running',
    succeeded: 'success',
    approved: 'success',
    skipped: 'neutral',
    awaiting_approval: 'warning',
    failed: 'danger',
    rejected: 'danger',
    interrupted: 'danger',
    cancelled: 'neutral',
  };
  return { label: stepStatusLabel(status), tone: tone[status] ?? 'neutral' };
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

const META_KEYS = new Set(['provider', 'model', 'simulated', 'trace', 'reasoning']);

/** The model call behind a step, as the agent recorded it (`trace` for model-native agents, `reasoning` otherwise). */
export interface StepTrace {
  status: 'succeeded' | 'failed';
  provider: string | null;
  model: string | null;
  simulated: boolean | null;
  traceId: string | null;
  durationMs: number | null;
  tokens: number | null;
  errorKind: string | null;
  retryable: boolean | null;
  error: string | null;
}

const str = (v: unknown): string | null => (typeof v === 'string' && v ? v : null);
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

/** Read the recorded trace from a step's output; null when the step recorded none (never synthesised). */
export function stepTrace(output: Record<string, unknown> | null): StepTrace | null {
  if (!output) return null;
  const raw = (output.reasoning ?? output.trace) as Record<string, unknown> | undefined;
  const hasMeta = typeof output.provider === 'string';
  if ((!raw || typeof raw !== 'object') && !hasMeta) return null;
  const t = raw && typeof raw === 'object' ? raw : {};
  const usage = (t.usage ?? {}) as Record<string, unknown>;
  const tokens = (num(usage.input_tokens) ?? 0) + (num(usage.output_tokens) ?? 0);
  const errorKind = str(t.error_kind);
  const status = t.status === 'failed' || errorKind ? 'failed' : 'succeeded';
  const simulated = typeof t.simulated === 'boolean' ? t.simulated : typeof output.simulated === 'boolean' ? output.simulated : null;
  return {
    status,
    provider: str(t.provider) ?? str(output.provider),
    model: str(t.model) ?? str(output.model),
    simulated,
    traceId: str(t.trace_id),
    durationMs: num(t.duration_ms),
    tokens: tokens > 0 ? tokens : null,
    errorKind,
    retryable: typeof t.retryable === 'boolean' ? t.retryable : null,
    error: str(t.error),
  };
}

/** One-line description of a trace, e.g. "groq · llama-3.3 · 1.2 s · 812 tokens". */
export function traceLine(t: StepTrace): string {
  const parts = [t.provider ?? 'unknown provider', t.model ?? 'unknown model'];
  if (t.durationMs !== null) parts.push(`${(t.durationMs / 1000).toFixed(1)} s`);
  if (t.tokens !== null) parts.push(`${t.tokens} tokens`);
  return parts.join(' · ');
}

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

// ---- run history paging --------------------------------------------------------------------------

/** Page size for GET /projects/{id}/runs (the API default; it allows up to 100). */
export const RUN_PAGE_SIZE = 50;

/** A page shorter than the requested size is the last one (the API has no has_more flag). */
export function hasMoreRuns(pageLength: number, limit = RUN_PAGE_SIZE): boolean {
  return pageLength >= limit;
}

/**
 * The history shown: the (polled) newest page followed by older pages loaded on demand. A run can appear
 * in both when new runs push it off the first page; the first page's copy is newer, so it wins.
 */
export function combineRunHistory<T extends { id: string }>(firstPage: T[], older: T[]): T[] {
  const seen = new Set(firstPage.map((r) => r.id));
  const rest = older.filter((r) => {
    if (seen.has(r.id)) return false;
    seen.add(r.id);
    return true;
  });
  return [...firstPage, ...rest];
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

// ---- execution timeline ----------------------------------------------------------------------------

export type StepOutcomeKind =
  | 'succeeded'
  | 'approved'
  | 'skipped'
  | 'failed'
  | 'failed_continued'
  | 'rejected'
  | 'awaiting_approval'
  | 'interrupted'
  | 'running'
  | 'not_reached'
  | 'pending'
  | 'cancelled';

export interface StepOutcome {
  kind: StepOutcomeKind;
  label: string;
  tone: StatusTone;
  /** One sentence explaining the state (shown in the timeline; never invented beyond the API's fields). */
  note: string;
}

/**
 * How a step ended (or where it stands), distinguishing states that share a colour: skipped vs succeeded,
 * failed vs failed-but-the-run-continued (on_error: continue), interrupted vs failed, not reached vs not yet run.
 * `onError` comes from the workflow definition when it is still known.
 */
export function stepOutcome(
  step: Pick<RunStep, 'status' | 'position'>,
  run: Pick<RunDetail, 'status' | 'steps'>,
  onError?: string,
): StepOutcome {
  const meta = stepStatusMeta(step.status);
  const laterStarted = run.steps.some((s) => s.position > step.position && s.status !== 'pending');
  switch (step.status) {
    case 'succeeded':
      return { kind: 'succeeded', ...meta, note: 'The agent completed this step.' };
    case 'approved':
      return { kind: 'approved', ...meta, note: 'A project editor or owner approved this step’s output.' };
    case 'skipped':
      return { kind: 'skipped', ...meta, note: 'The agent reported this step as skipped (not completed); the run moved on.' };
    case 'failed':
      if (onError === 'continue' && (laterStarted || run.status !== 'failed')) {
        return {
          kind: 'failed_continued',
          label: 'Failed · continued',
          tone: 'warning',
          note: 'This step failed, and the run continued because the step is set to continue on error.',
        };
      }
      return { kind: 'failed', ...meta, note: 'This step failed and the run stopped here.' };
    case 'rejected':
      return { kind: 'rejected', ...meta, note: 'The output was rejected at the approval gate, which ended the run.' };
    case 'awaiting_approval':
      return { kind: 'awaiting_approval', ...meta, note: 'The run is paused until an editor or owner approves or rejects this output.' };
    case 'interrupted':
      return { kind: 'interrupted', ...meta, note: 'The API stopped while this step was running. Retry resumes from this step.' };
    case 'running':
      return { kind: 'running', ...meta, note: 'The agent is working on this step.' };
    case 'cancelled':
      return { kind: 'cancelled', ...meta, note: 'The run was cancelled before this step finished.' };
    case 'pending':
    default:
      return isTerminal(run.status)
        ? { kind: 'not_reached', label: 'Not reached', tone: 'neutral', note: 'The run ended before this step started.' }
        : { kind: 'pending', ...meta, note: 'Waiting for the earlier steps.' };
  }
}

/** "2 of 5 steps finished" — counts steps with a final outcome (pending, running and waiting steps excluded). */
export function stepProgressText(steps: Pick<RunStep, 'status'>[]): string {
  const done = steps.filter((s) => !['pending', 'running', 'awaiting_approval'].includes(s.status)).length;
  return `${done} of ${steps.length} ${steps.length === 1 ? 'step' : 'steps'} finished`;
}
