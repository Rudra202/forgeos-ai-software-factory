import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

import type { RunDetail, RunStep } from '../lib/api';

// Components read the auth context only to hand 401s to the login redirect.
vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));

const { ApprovalPanel, EventLog, RetryHistoryNote, RetryRunButton, RunList, RunTimeline, StartRunForm } = await import('../features/runs/components');

function step(overrides: Partial<RunStep> = {}): RunStep {
  return {
    id: 's1',
    position: 0,
    step_key: 'plan',
    agent_key: 'planner',
    title: 'Plan the change',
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
    ...overrides,
  };
}

function run(overrides: Partial<RunDetail> = {}): RunDetail {
  return {
    id: 'r1',
    project_id: 'p1',
    workflow_key: 'feature_planning',
    task: 'Add rate limiting',
    status: 'running',
    provider: 'mock',
    provider_simulated: true,
    error: null,
    created_by: 'u1',
    created_at: '2026-12-05T10:00:00Z',
    started_at: '2026-12-05T10:00:01Z',
    finished_at: null,
    retry_count: 0,
    last_retried_at: null,
    workflow_version: '1',
    current_step_index: 0,
    decision: null,
    cancel_requested: false,
    retry_limit: 3,
    role: 'editor',
    steps: [step()],
    approvals: [],
    ...overrides,
  };
}

const noop = () => {};
const html = (node: React.ReactElement) => renderToStaticMarkup(node);

describe('RetryRunButton', () => {
  it('shows retry and the resume note to editors and owners of a failed run', () => {
    for (const role of ['editor', 'owner'] as const) {
      const out = html(<RetryRunButton run={run({ status: 'failed', role })} onRetried={noop} />);
      expect(out).toContain('Retry');
      expect(out).toContain('Resumes from the failed step; earlier results are kept.');
    }
  });

  it('is hidden on archived projects (the API refuses with 409)', () => {
    expect(html(<RetryRunButton run={run({ status: 'failed' })} onRetried={noop} projectArchived />)).toBe('');
  });

  it('renders nothing for viewers or for runs that did not fail', () => {
    expect(html(<RetryRunButton run={run({ status: 'failed', role: 'viewer' })} onRetried={noop} />)).toBe('');
    expect(html(<RetryRunButton run={run({ status: 'completed' })} onRetried={noop} />)).toBe('');
    expect(html(<RetryRunButton run={run({ status: 'running' })} onRetried={noop} />)).toBe('');
  });

  it('explains the retry limit instead of offering a retry the API would refuse', () => {
    const out = html(<RetryRunButton run={run({ status: 'failed', retry_count: 3, retry_limit: 3 })} onRetried={noop} />);
    expect(out).toContain('Retry limit reached (3)');
    expect(out).not.toContain('<button');
    expect(html(<RetryRunButton run={run({ status: 'failed', role: 'viewer', retry_count: 3, retry_limit: 3 })}
      onRetried={noop} />)).toBe('');
  });
});

describe('ApprovalPanel', () => {
  const waiting = { status: 'waiting_for_approval' as const, steps: [step({ status: 'awaiting_approval', requires_approval: true })] };

  it('offers approve and reject to editors, with a comment field for the reason', () => {
    const out = html(<ApprovalPanel run={run(waiting)} onDecided={noop} />);
    expect(out).toContain('Approve and continue');
    expect(out).toContain('Reject');
    expect(out).toContain('Comment (required to reject)');
  });

  it('on an archived project offers reject only, and says why', () => {
    const out = html(<ApprovalPanel run={run(waiting)} onDecided={noop} projectArchived />);
    expect(out).not.toContain('Approve and continue');
    expect(out).toContain('Reject');
    expect(out).toContain('This project is archived');
  });

  it('tells viewers an editor must decide and offers no buttons', () => {
    const out = html(<ApprovalPanel run={run({ ...waiting, role: 'viewer' })} onDecided={noop} />);
    expect(out).toContain('You have viewer access');
    expect(out).not.toContain('Approve and continue');
  });

  it('is hidden when nothing awaits approval', () => {
    expect(html(<ApprovalPanel run={run()} onDecided={noop} />)).toBe('');
  });
});

describe('RunTimeline', () => {
  it('lists steps in order and shows failure details', () => {
    const out = html(
      <RunTimeline
        run={run({
          status: 'failed',
          steps: [step(), step({ id: 's2', position: 1, step_key: 'review', title: 'Review', status: 'failed', attempts: 3, error: 'Agent output invalid' })],
        })}
        agentNames={{ planner: 'Planner' }}
      />,
    );
    expect(out.indexOf('Plan the change')).toBeLessThan(out.indexOf('Review'));
    expect(out).toContain('Agent output invalid');
    expect(out).toContain('3 attempts');
    expect(out).toContain('Planner');
  });

  it('labels interrupted and not-yet-run steps', () => {
    const out = html(<RunTimeline run={run({ steps: [step({ status: 'interrupted' }), step({ id: 's2', position: 1, status: 'pending' })] })} agentNames={{}} />);
    expect(out).toContain('Interrupted');
    expect(out).toContain('Not run');
  });
});

describe('step inputs', () => {
  it('shows the input snapshot beside the output when the step has one', () => {
    const out = html(
      <RunTimeline
        run={run({
          steps: [
            step({
              status: 'failed', // failed steps start expanded
              input: { params: { depth: 2 }, previous_steps: [{ step_key: 'plan', status: 'succeeded' }] },
              output: { findings: ['x'] },
            }),
          ],
        })}
        agentNames={{}}
      />,
    );
    expect(out).toContain('aria-label="Inputs"');
    expect(out).toContain('Parameters');
    expect(out).toContain('&quot;depth&quot;: 2');
    expect(out).toContain('Received results from');
    expect(out).toContain('plan (succeeded)');
    expect(out).toContain('aria-label="Output"');
    expect(out).toContain('Findings');
  });

  it('omits the inputs section when input is null (step not started, or run created before 0003)', () => {
    const out = html(<RunTimeline run={run({ steps: [step({ status: 'failed', input: null, output: { findings: ['x'] } })] })} agentNames={{}} />);
    expect(out).not.toContain('aria-label="Inputs"');
    expect(out).toContain('aria-label="Output"');
  });

  it('shows "None" for empty params and for a first step with no earlier results', () => {
    const out = html(<RunTimeline run={run({ steps: [step({ status: 'failed', input: { params: {}, previous_steps: [] } })] })} agentNames={{}} />);
    expect(out).toContain('aria-label="Inputs"');
    expect(out.match(/None/g)?.length).toBe(2);
  });
});

describe('retry history', () => {
  it('shows how often and when the run was retried', () => {
    const out = html(<RetryHistoryNote run={{ retry_count: 2, last_retried_at: '2026-12-05T10:05:00Z' }} />);
    expect(out).toContain('Retried 2 times');
    expect(out).toContain('(last ');
    expect(html(<RetryHistoryNote run={{ retry_count: 1, last_retried_at: null }} />)).toContain('Retried 1 time<');
  });

  it('renders nothing for runs that were never retried', () => {
    expect(html(<RetryHistoryNote run={{ retry_count: 0, last_retried_at: null }} />)).toBe('');
  });

  it('offers "Load older runs" only when more may exist, and shows paging errors with a retry', () => {
    const { steps: _s, approvals: _a, ...summary } = run();
    expect(html(<RunList runs={[summary]} hasMore onLoadOlder={noop} />)).toContain('Load older runs');
    expect(html(<RunList runs={[summary]} hasMore={false} onLoadOlder={noop} />)).not.toContain('Load older runs');
    const failed = html(<RunList runs={[summary]} hasMore olderError="The run list changed; refresh to start again." onLoadOlder={noop} />);
    expect(failed).toContain('role="alert"');
    expect(failed).toContain('The run list changed');
    expect(failed).not.toContain('Load older runs');
  });

  it('marks retried runs in the history list', () => {
    const { steps: _s, approvals: _a, ...summary } = run({ retry_count: 3 });
    expect(html(<RunList runs={[summary]} />)).toContain('retried 3×');
  });
});

describe('EventLog states', () => {
  it('shows loading, error with retry, empty, and events', () => {
    expect(html(<EventLog loading events={undefined} onRetry={noop} />)).toContain('Loading');
    const err = html(<EventLog loading={false} error="Cannot reach the ForgeOS API" onRetry={noop} />);
    expect(err).toContain('role="alert"');
    expect(err).toContain('Cannot reach the ForgeOS API');
    expect(err).toContain('Retry');
    expect(html(<EventLog loading={false} events={[]} onRetry={noop} />)).toContain('No events yet');
    const out = html(
      <EventLog loading={false} events={[{ id: 1, step_key: 'plan', level: 'error', message: 'Step failed', created_at: '2026-12-05T10:00:00Z' }]} onRetry={noop} />,
    );
    expect(out).toContain('[plan]');
    expect(out).toContain('Step failed');
    expect(out).not.toContain('Showing the latest');
  });

  it('notes when older events were dropped', () => {
    const events = [{ id: 9, step_key: null, level: 'info' as const, message: 'x', created_at: '2026-12-05T10:00:00Z' }];
    expect(html(<EventLog loading={false} events={events} truncated onRetry={noop} />)).toContain('Showing the latest 1 events');
  });
});

describe('empty states', () => {
  it('shows an empty run history', () => {
    expect(html(<RunList runs={[]} />)).toContain('No runs yet');
  });

  it('shows when no workflows are registered', () => {
    expect(html(<StartRunForm projectId="p1" workflows={[]} onStarted={noop} />)).toContain('No workflows registered');
  });
});
