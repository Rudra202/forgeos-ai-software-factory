import { renderToStaticMarkup } from 'react-dom/server';
import type { ReactElement } from 'react';
import { describe, expect, it, vi } from 'vitest';

import type { RunDetail, RunStep, Workflow } from '../lib/api';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));

const { RunView } = await import('../features/runs/RunView');
const { RunTimeline } = await import('../features/runs/components');

const html = (el: ReactElement) => renderToStaticMarkup(el);
const noop = () => {};
const PROJECT = 'Project_with_an_unbrokenidentifierlikename_a1b2c3';

function step(o: Partial<RunStep>): RunStep {
  return {
    id: `s${o.position ?? 0}`,
    position: 0,
    step_key: 'plan',
    agent_key: 'task_planner',
    title: 'Plan the change',
    requires_approval: false,
    status: 'succeeded',
    attempts: 1,
    summary: null,
    input: null,
    output: null,
    error: null,
    simulated: true,
    started_at: '2026-12-07T10:00:00Z',
    finished_at: '2026-12-07T10:00:03Z',
    ...o,
  };
}

const WF: Workflow = {
  key: 'feature_development',
  name: 'Feature development',
  description: 'd',
  version: '1',
  steps: [
    { key: 'plan', title: 'Plan the change', agent_key: 'task_planner', requires_approval: false, on_error: 'fail', max_retries: 2 },
    { key: 'arch', title: 'Architecture', agent_key: 'architecture_analyst', requires_approval: false, on_error: 'continue', max_retries: 0 },
    { key: 'review', title: 'Code review', agent_key: 'code_reviewer', requires_approval: true, on_error: 'fail', max_retries: 0 },
    { key: 'impl', title: 'Implementation plan', agent_key: 'implementation_planner', requires_approval: false, on_error: 'fail', max_retries: 0 },
  ],
};

function run(o: Partial<RunDetail> = {}): RunDetail {
  return {
    id: '7d3f9a2e-51c4-4b8e-9f21-0a6c3e4d5b17',
    project_id: 'p1',
    workflow_key: 'feature_development',
    task: 'Add a password reset endpoint with rate limiting and an audit log entry for every request',
    status: 'waiting_for_approval',
    provider: 'mock',
    provider_simulated: true,
    error: null,
    created_by: null,
    created_at: '2026-12-07T10:00:00Z',
    started_at: '2026-12-07T10:00:00Z',
    finished_at: null,
    retry_count: 0,
    last_retried_at: null,
    workflow_version: '1',
    current_step_index: 2,
    decision: null,
    cancel_requested: false,
    retry_limit: 3,
    role: 'owner',
    steps: [
      step({ position: 0, attempts: 2 }),
      step({ position: 1, step_key: 'arch', agent_key: 'architecture_analyst', title: 'Architecture', status: 'failed', error: 'Agent output invalid' }),
      step({ position: 2, step_key: 'review', agent_key: 'code_reviewer', title: 'Code review', requires_approval: true, status: 'awaiting_approval' }),
      step({ position: 3, step_key: 'impl', agent_key: 'implementation_planner', title: 'Implementation plan', status: 'pending', started_at: null, finished_at: null }),
    ],
    approvals: [],
    ...o,
  };
}

function view(r: RunDetail, extra: { workflow?: Workflow; projectStatus?: string } = {}) {
  return html(
    <RunView
      run={r}
      project={{ id: 'p1', name: PROJECT, status: extra.projectStatus ?? 'active' }}
      workflow={'workflow' in extra ? extra.workflow : WF}
      agentNames={{ task_planner: 'Task planner', code_reviewer: 'Code reviewer' }}
      polling
      pending={false}
      events={{ events: [], loading: false, truncated: false, onRetry: noop }}
      onCancel={noop}
      onRunAgain={noop}
      afterAction={noop}
    />,
  );
}

describe('RunTimeline outcomes', () => {
  it('renders distinct states per step, with agent links, attempts against the retry limit and notes', () => {
    const out = html(<RunTimeline run={run()} agentNames={{ task_planner: 'Task planner' }} workflow={WF} />);
    expect(out).toContain('aria-label="Execution timeline"');
    expect(out).toContain('href="/agents/task_planner"');
    expect(out).toContain('2 attempts (up to 3)');
    expect(out).toContain('Failed · continued'); // arch failed, on_error continue, later steps ran
    expect(out).toContain('the run continued because the step is set to continue on error');
    expect(out).toContain('Awaiting approval');
    expect(out).toContain('Not run');
    expect(out).toContain('Step 3: </span>Code review');
  });

  it('without the definition it makes no on_error claim', () => {
    const out = html(<RunTimeline run={run()} agentNames={{}} />);
    expect(out).not.toContain('Failed · continued');
    expect(out).not.toContain('(up to');
    expect(out).toContain('2 attempts');
  });

  it('shows skipped, interrupted and not-reached differently from success', () => {
    const r = run({
      status: 'failed',
      steps: [
        step({ position: 0, status: 'skipped' }),
        step({ position: 1, status: 'interrupted', step_key: 'arch' }),
        step({ position: 2, status: 'pending', step_key: 'review', started_at: null, finished_at: null }),
      ],
    });
    const out = html(<RunTimeline run={r} agentNames={{}} workflow={WF} />);
    expect(out).toContain('>Skipped<');
    expect(out).toContain('reported this step as skipped');
    expect(out).toContain('>Interrupted<');
    expect(out).toContain('Retry resumes from this step');
    expect(out).toContain('>Not reached<');
    expect(out).not.toContain('>Succeeded<');
    expect(out).toContain('border-dashed'); // skipped / not-reached markers are hollow, not filled
  });

  it('keeps the step detail panel (inputs, output, error) and opens it for failed steps', () => {
    const r = run({ steps: [step({ status: 'failed', input: { params: { depth: 2 }, previous_steps: [] }, output: { findings: ['x'] }, error: 'boom' })] });
    const out = html(<RunTimeline run={r} agentNames={{}} />);
    expect(out).toContain('aria-expanded="true"');
    expect(out).toContain('Hide inputs and output');
    expect(out).toContain('aria-label="Inputs"');
    expect(out).toContain('aria-label="Output"');
    expect(out).toContain('boom');
  });
});

describe('RunView (run page body)', () => {
  it('shows status, progress, project and breadcrumbs back to the workflow', () => {
    const out = view(run());
    expect(out).toContain('href="/workflows"');
    expect(out).toContain('href="/workflows/feature_development"');
    expect(out).toContain('Waiting for approval');
    expect(out).toContain('2 of 4 steps finished'); // plan succeeded + arch failed are finished; review waits, impl pending
  });

  it('never puts the unbroken project name in the breadcrumb (the 13 px overflow at 375 px)', () => {
    const out = view(run());
    const nav = out.slice(out.indexOf('<nav aria-label="Breadcrumb"'), out.indexOf('</nav>'));
    expect(nav).not.toContain(PROJECT);
    // It is shown in a field that wraps anywhere instead.
    expect(out).toMatch(new RegExp(`class="wrap-anywhere[^"]*" title="${PROJECT}"`));
  });

  it('wraps long unbroken content instead of widening the page', () => {
    const long = 'x'.repeat(200);
    const out = view(run({ task: long, error: long, provider: long, workflow_key: long }), { workflow: undefined });
    expect(out).toMatch(/class="[^"]*wrap-anywhere[^"]*">x{200}<\/p>/); // task
    expect(out).toContain('is no longer registered');
    const nav = out.slice(out.indexOf('<nav aria-label="Breadcrumb"'), out.indexOf('</nav>'));
    expect(nav).not.toContain(`>${long}<`); // the visible crumb label is shortened (the href keeps the full key)
    expect(nav).toContain('…</a>');
    expect(out).toContain('grid min-w-0 gap-6 lg:grid-cols-3');
  });

  it('keeps the existing actions: approval panel, cancel, retry, run again', () => {
    expect(view(run())).toContain('Approve and continue');
    expect(view(run())).toContain('Cancel run');
    const failed = view(run({ status: 'failed', steps: [step({ status: 'failed' })] }));
    expect(failed).toContain('>Retry<');
    expect(failed).toContain('Run again');
    expect(view(run({ role: 'viewer' }))).not.toContain('Cancel run');
    const archived = view(run({ status: 'failed', steps: [step({ status: 'failed' })] }), { projectStatus: 'archived', workflow: WF });
    expect(archived).not.toContain('Run again');
    expect(archived).toContain('This project is archived');
  });
});
