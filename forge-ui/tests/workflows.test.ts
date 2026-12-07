import { describe, expect, it } from 'vitest';

import type { RunDetail, RunStep, Workflow, WorkflowStep } from '../lib/api';
import { runStatusMeta, stepOutcome, stepProgressText, stepStatusMeta } from '../lib/runs';
import {
  FEED_FILTERS,
  crumbLabel,
  definitionStep,
  feedFilter,
  feedPollInterval,
  feedQuery,
  findWorkflow,
  runsOfWorkflow,
  statusCounts,
  stepMarkers,
  workflowStats,
  workflowSummary,
} from '../lib/workflows';

const wstep = (o: Partial<WorkflowStep> = {}): WorkflowStep => ({
  key: 'plan',
  title: 'Plan',
  agent_key: 'planner',
  requires_approval: false,
  on_error: 'fail',
  max_retries: 0,
  ...o,
});

const WF: Workflow = {
  key: 'feature_development',
  name: 'Feature development',
  description: 'd',
  version: '1.0.0',
  steps: [
    wstep(),
    wstep({ key: 'arch', agent_key: 'architect', on_error: 'continue' }),
    wstep({ key: 'review', agent_key: 'reviewer', requires_approval: true, max_retries: 2 }),
    wstep({ key: 'plan2', agent_key: 'planner' }),
  ],
};

describe('workflow definitions', () => {
  it('derives stats from the definition only', () => {
    expect(workflowStats(WF)).toEqual({ steps: 4, gates: 1, retrying: 1, continueOnError: 1, agents: ['planner', 'architect', 'reviewer'] });
    expect(workflowSummary(WF)).toBe('4 steps · 1 approval gate · 3 agents');
    expect(workflowSummary({ steps: [wstep()] })).toBe('1 step · 1 agent');
  });

  it('marks gates, retries and on_error exactly as defined', () => {
    expect(stepMarkers(wstep()).map((m) => m.key)).toEqual(['fail']);
    const review = stepMarkers(WF.steps[2]!);
    expect(review.map((m) => m.label)).toEqual(['Approval gate', 'Retries ×2', 'Stops on error']);
    expect(review[1]!.description).toContain('up to 2 more times');
    expect(stepMarkers(wstep({ max_retries: 1 }))[0]!.description).toContain('1 more time.');
    expect(stepMarkers(WF.steps[1]!).map((m) => m.key)).toEqual(['continue']);
  });

  it('finds workflows and definition steps, tolerating removed definitions', () => {
    expect(findWorkflow([WF], 'feature_development')).toBe(WF);
    expect(findWorkflow([WF], 'gone')).toBeUndefined();
    expect(definitionStep(WF, 'review')?.max_retries).toBe(2);
    expect(definitionStep(undefined, 'review')).toBeUndefined();
  });

  it('shortens only long breadcrumb labels', () => {
    expect(crumbLabel('Feature development')).toBe('Feature development');
    const long = 'Project_with_an_unbrokenidentifierlikename_a1b2c3';
    expect(crumbLabel(long)).toHaveLength(32);
    expect(crumbLabel(long).endsWith('…')).toBe(true);
  });
});

describe('run feed helpers', () => {
  it('builds GET /runs queries', () => {
    expect(feedQuery(null, 25)).toEqual({ limit: '25' });
    expect(feedQuery(['queued', 'running'], 100, 'r9')).toEqual({ limit: '100', status: 'queued,running', before: 'r9' });
    expect(feedQuery([], 10)).toEqual({ limit: '10' });
  });

  it('maps filters to API statuses and falls back to all', () => {
    expect(feedFilter('active').statuses).toEqual(['queued', 'running']);
    expect(feedFilter('stopped').statuses).toEqual(['cancelled', 'rejected']);
    expect(feedFilter('nope').key).toBe('all');
    expect(feedFilter(undefined).statuses).toBeNull();
    // Every run status is reachable through some filter.
    const covered = new Set(FEED_FILTERS.flatMap((f) => f.statuses ?? []));
    for (const s of ['queued', 'running', 'waiting_for_approval', 'completed', 'failed', 'cancelled', 'rejected']) expect(covered.has(s as never)).toBe(true);
  });

  it('polls only while runs can change', () => {
    expect(feedPollInterval(undefined)).toBeNull();
    expect(feedPollInterval([{ status: 'completed' }])).toBeNull();
    expect(feedPollInterval([{ status: 'completed' }, { status: 'running' }])).toBe(3000);
    expect(feedPollInterval([{ status: 'waiting_for_approval' }])).toBe(10000);
  });

  it('filters one workflow and counts statuses', () => {
    const runs = [
      { workflow_key: 'a', status: 'failed' as const },
      { workflow_key: 'b', status: 'completed' as const },
      { workflow_key: 'a', status: 'failed' as const },
    ];
    expect(runsOfWorkflow(runs, 'a')).toHaveLength(2);
    expect(statusCounts(runsOfWorkflow(runs, 'a'))).toEqual({ failed: 2 });
  });
});

const rstep = (o: Partial<RunStep>): RunStep => ({
  id: 's',
  position: 0,
  step_key: 'plan',
  agent_key: 'planner',
  title: 'Plan',
  requires_approval: false,
  status: 'succeeded',
  attempts: 1,
  summary: null,
  input: null,
  output: null,
  error: null,
  simulated: true,
  started_at: null,
  finished_at: null,
  ...o,
});

const runOf = (status: RunDetail['status'], steps: RunStep[]) => ({ status, steps });

describe('status meta (shared with dashboard and agents)', () => {
  it('uses the §3 tones; skipped is never success', () => {
    expect(runStatusMeta('completed')).toEqual({ label: 'Completed', tone: 'success' });
    expect(runStatusMeta('waiting_for_approval')).toEqual({ label: 'Waiting for approval', tone: 'warning' });
    expect(runStatusMeta('running').tone).toBe('running');
    expect(runStatusMeta('cancelled').tone).toBe('neutral');
    expect(stepStatusMeta('skipped')).toEqual({ label: 'Skipped', tone: 'neutral' });
    expect(stepStatusMeta('succeeded').tone).toBe('success');
    expect(stepStatusMeta('pending').label).toBe('Not run');
  });
});

describe('stepOutcome', () => {
  it('distinguishes succeeded, skipped, failed, awaiting approval and interrupted', () => {
    const steps = [rstep({ status: 'succeeded' })];
    const kinds = (['succeeded', 'skipped', 'failed', 'awaiting_approval', 'interrupted', 'approved', 'rejected', 'running', 'cancelled'] as const).map(
      (status) => stepOutcome(rstep({ status }), runOf('failed', steps)),
    );
    expect(kinds.map((k) => k.kind)).toEqual(['succeeded', 'skipped', 'failed', 'awaiting_approval', 'interrupted', 'approved', 'rejected', 'running', 'cancelled']);
    expect(new Set(kinds.map((k) => k.label)).size).toBe(kinds.length);
    expect(kinds[1]!.tone).not.toBe(kinds[0]!.tone); // skipped never looks like success
    expect(kinds[4]!.note).toContain('Retry resumes');
  });

  it('says when a failed step let the run continue (on_error: continue)', () => {
    const failed = rstep({ position: 1, status: 'failed' });
    const later = rstep({ id: 's3', position: 2, status: 'succeeded' });
    const run = runOf('running', [rstep({}), failed, later]);
    expect(stepOutcome(failed, run, 'continue')).toMatchObject({ kind: 'failed_continued', tone: 'warning' });
    expect(stepOutcome(failed, run, 'fail').kind).toBe('failed');
    expect(stepOutcome(failed, run, undefined).kind).toBe('failed'); // definition unknown: no claim
    expect(stepOutcome(failed, runOf('failed', [rstep({}), failed]), 'continue').kind).toBe('failed');
  });

  it('separates "not reached" (run ended) from "not run yet"', () => {
    const pending = rstep({ position: 2, status: 'pending' });
    expect(stepOutcome(pending, runOf('running', [pending]))).toMatchObject({ kind: 'pending', label: 'Not run' });
    expect(stepOutcome(pending, runOf('failed', [pending]))).toMatchObject({ kind: 'not_reached', label: 'Not reached' });
  });

  it('counts finished steps honestly', () => {
    expect(stepProgressText([rstep({}), rstep({ status: 'skipped' }), rstep({ status: 'running' }), rstep({ status: 'pending' })])).toBe('2 of 4 steps finished');
    expect(stepProgressText([rstep({ status: 'awaiting_approval' })])).toBe('0 of 1 step finished');
  });
});
