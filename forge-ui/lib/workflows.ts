/**
 * Pure helpers for workflow definitions and the cross-project run feed (no React, unit-tested).
 *
 * Workflows are LINEAR: the engine runs steps strictly in order, each after the previous one. There is no
 * dependency graph in the API, so nothing here invents one. Everything is derived from `GET /workflows`
 * (`WorkflowStep`: requires_approval, on_error, max_retries) and `GET /runs` (`RunFeedItem`).
 */

import type { RunFeedItem, RunStatus, Workflow, WorkflowStep } from './api';

// ---- definitions ---------------------------------------------------------------------------------

export interface WorkflowStats {
  steps: number;
  /** Steps that pause the run for a human decision. */
  gates: number;
  /** Steps the engine retries automatically after a failure (max_retries > 0). */
  retrying: number;
  /** Steps whose failure does not stop the run (on_error = continue). */
  continueOnError: number;
  /** Distinct agents, in order of first use. */
  agents: string[];
}

export function workflowStats(w: Pick<Workflow, 'steps'>): WorkflowStats {
  const agents: string[] = [];
  for (const s of w.steps) if (!agents.includes(s.agent_key)) agents.push(s.agent_key);
  return {
    steps: w.steps.length,
    gates: w.steps.filter((s) => s.requires_approval).length,
    retrying: w.steps.filter((s) => s.max_retries > 0).length,
    continueOnError: w.steps.filter((s) => s.on_error === 'continue').length,
    agents,
  };
}

export interface StepMarker {
  key: 'gate' | 'retry' | 'continue' | 'fail';
  label: string;
  /** Full sentence for screen readers and tooltips. */
  description: string;
}

/** What a step does besides running its agent, straight from its definition. */
export function stepMarkers(step: Pick<WorkflowStep, 'requires_approval' | 'max_retries' | 'on_error'>): StepMarker[] {
  const markers: StepMarker[] = [];
  if (step.requires_approval) {
    markers.push({
      key: 'gate',
      label: 'Approval gate',
      description: 'The run pauses after this step until a project editor or owner approves or rejects it.',
    });
  }
  if (step.max_retries > 0) {
    const n = step.max_retries;
    markers.push({
      key: 'retry',
      label: `Retries ×${n}`,
      description: `If the agent fails, the engine retries this step up to ${n} more ${n === 1 ? 'time' : 'times'}.`,
    });
  }
  if (step.on_error === 'continue') {
    markers.push({
      key: 'continue',
      label: 'Continues on error',
      description: 'If this step still fails, the run continues with the next step (on_error: continue).',
    });
  } else {
    markers.push({ key: 'fail', label: 'Stops on error', description: 'If this step still fails, the run fails (on_error: fail).' });
  }
  return markers;
}

/** "3 steps · 1 approval gate · 2 agents" for cards and headers. */
export function workflowSummary(w: Pick<Workflow, 'steps'>): string {
  const s = workflowStats(w);
  const parts = [`${s.steps} ${s.steps === 1 ? 'step' : 'steps'}`];
  if (s.gates) parts.push(`${s.gates} approval ${s.gates === 1 ? 'gate' : 'gates'}`);
  parts.push(`${s.agents.length} ${s.agents.length === 1 ? 'agent' : 'agents'}`);
  return parts.join(' · ');
}

export function findWorkflow(workflows: Workflow[], key: string): Workflow | undefined {
  return workflows.find((w) => w.key === key);
}

/** Definition of a run step, matched by key (definitions can change after a run started, so this may be missing). */
export function definitionStep(workflow: Workflow | undefined, stepKey: string): WorkflowStep | undefined {
  return workflow?.steps.find((s) => s.key === stepKey);
}

// ---- run feed ------------------------------------------------------------------------------------

/** Page size used for the run feed (`GET /runs` allows 1..100). */
export const FEED_PAGE_SIZE = 25;
/** Larger pages when filtering one workflow's runs client-side (the API has no workflow filter). */
export const WORKFLOW_FEED_PAGE_SIZE = 100;

export type FeedFilter = 'all' | 'active' | 'waiting_for_approval' | 'completed' | 'failed' | 'stopped';

export interface FeedFilterDef {
  key: FeedFilter;
  label: string;
  statuses: RunStatus[] | null;
}

const ALL_RUNS: FeedFilterDef = { key: 'all', label: 'All', statuses: null };

export const FEED_FILTERS: FeedFilterDef[] = [
  ALL_RUNS,
  { key: 'active', label: 'Active', statuses: ['queued', 'running'] },
  { key: 'waiting_for_approval', label: 'Needs approval', statuses: ['waiting_for_approval'] },
  { key: 'completed', label: 'Completed', statuses: ['completed'] },
  { key: 'failed', label: 'Failed', statuses: ['failed'] },
  { key: 'stopped', label: 'Cancelled or rejected', statuses: ['cancelled', 'rejected'] },
];

export function feedFilter(key: string | null | undefined): FeedFilterDef {
  return FEED_FILTERS.find((f) => f.key === key) ?? ALL_RUNS;
}

/** Query string values for `GET /runs`. */
export function feedQuery(statuses: RunStatus[] | null, limit: number, before?: string): Record<string, string> {
  return {
    limit: String(limit),
    ...(statuses && statuses.length ? { status: statuses.join(',') } : {}),
    ...(before ? { before } : {}),
  };
}

/** Feed pages are polled while any listed run can still change by itself. */
export function feedPollInterval(runs: Pick<RunFeedItem, 'status'>[] | undefined): number | null {
  if (!runs) return null;
  if (runs.some((r) => r.status === 'queued' || r.status === 'running')) return 3000;
  if (runs.some((r) => r.status === 'waiting_for_approval')) return 10000;
  return null;
}

/**
 * Runs of one workflow among the feed pages loaded so far. The API has no workflow filter, so this is a
 * client-side filter over the newest runs; callers must say so rather than present it as a complete history.
 */
export function runsOfWorkflow<T extends Pick<RunFeedItem, 'workflow_key'>>(runs: T[], workflowKey: string): T[] {
  return runs.filter((r) => r.workflow_key === workflowKey);
}

/** Counts by run status over the given runs (only statuses that occur). */
export function statusCounts(runs: Pick<RunFeedItem, 'status'>[]): Partial<Record<RunStatus, number>> {
  const counts: Partial<Record<RunStatus, number>> = {};
  for (const r of runs) counts[r.status] = (counts[r.status] ?? 0) + 1;
  return counts;
}

/**
 * Breadcrumb labels are not wrappable in the shared `Breadcrumbs` component, so long unbroken names (e.g. a
 * workflow key that is no longer registered) are shortened here; the page heading still shows the full text.
 */
export function crumbLabel(label: string, max = 32): string {
  return label.length > max ? `${label.slice(0, max - 1)}…` : label;
}
