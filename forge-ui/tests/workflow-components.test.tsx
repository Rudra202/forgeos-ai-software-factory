import { renderToStaticMarkup } from 'react-dom/server';
import type { ReactElement } from 'react';
import { describe, expect, it, vi } from 'vitest';

import type { RunFeedItem, Workflow } from '../lib/api';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));

const { FeedFilterBar, RunFeed, RunFeedSkeleton, WorkflowCard, WorkflowGrid, WorkflowPipeline } = await import('../features/workflows/components');

const html = (el: ReactElement) => renderToStaticMarkup(el);
const noop = () => {};

const WF: Workflow = {
  key: 'feature_development',
  name: 'Feature development',
  description: 'Plans, reviews and gates a feature.',
  version: '1.2.0',
  steps: [
    { key: 'plan', title: 'Plan the change', agent_key: 'task_planner', requires_approval: false, on_error: 'fail', max_retries: 1 },
    { key: 'arch', title: 'Architecture review', agent_key: 'architecture_analyst', requires_approval: false, on_error: 'continue', max_retries: 0 },
    { key: 'review', title: 'Code review', agent_key: 'code_reviewer', requires_approval: true, on_error: 'fail', max_retries: 0 },
  ],
};

function feed(o: Partial<RunFeedItem> = {}): RunFeedItem {
  return {
    id: 'r1',
    project_id: 'p1',
    workflow_key: 'feature_development',
    task: 'Add a password reset endpoint',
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
    project_name: 'Project_with_an_unbrokenidentifierlikename_a1b2c3',
    workspace_id: 'w1',
    workspace_name: 'Audit workspace',
    current_step: { step_key: 'review', title: 'Code review', agent_key: 'code_reviewer', status: 'awaiting_approval' },
    ...o,
  };
}

describe('WorkflowCard / WorkflowGrid', () => {
  it('shows the definition: name, key, ordered steps, gate and counts; links to the detail page', () => {
    const out = html(<WorkflowGrid workflows={[WF]} />);
    expect(out).toContain('href="/workflows/feature_development"');
    expect(out).toContain('Feature development');
    expect(out).toContain('title="feature_development"'); // Identifier: truncated with the full key as title
    expect(out.indexOf('Plan the change')).toBeLessThan(out.indexOf('Architecture review'));
    expect(out.indexOf('Architecture review')).toBeLessThan(out.indexOf('Code review'));
    expect(out).toContain('(approval gate)');
    expect(out).toContain('3 steps · 1 approval gate · 3 agents');
    expect(out).toContain('1 with retries');
    expect(out).toContain('1 continue on error');
    expect(out).toContain('grid-cols-[repeat(auto-fill,minmax(16rem,1fr))]');
  });

  it('encodes unusual keys in links', () => {
    expect(html(<WorkflowCard workflow={{ ...WF, key: 'a/b c' }} />)).toContain('href="/workflows/a%2Fb%20c"');
  });
});

describe('WorkflowPipeline', () => {
  it('is an ordered sequence with no invented branches, linking each agent', () => {
    const out = html(<WorkflowPipeline workflow={WF} agentNames={{ task_planner: 'Task planner' }} />);
    expect(out).toMatch(/^<ol aria-label="Steps, in execution order"/);
    expect(out.match(/<li class="relative flex/g)).toHaveLength(3);
    expect(out).toContain('Step 1: </span>Plan the change');
    expect(out).toContain('href="/agents/task_planner"');
    expect(out).toContain('Task planner');
    expect(out).toContain('href="/agents/code_reviewer"'); // unknown name: falls back to the key
    expect(out).toContain('Retries ×1');
    expect(out).toContain('Continues on error');
    expect(out).toContain('Approval gate');
    expect(out).toContain('Stops on error');
  });
});

describe('FeedFilterBar', () => {
  it('is a group of toggle buttons with the current filter pressed', () => {
    const out = html(<FeedFilterBar value="failed" onChange={noop} />);
    expect(out).toContain('role="group"');
    expect(out).toMatch(/aria-pressed="true"[^>]*>Failed</);
    expect(out).toMatch(/aria-pressed="false"[^>]*>All</);
    expect(out.match(/aria-pressed="true"/g)).toHaveLength(1);
    expect(out.match(/<button/g)).toHaveLength(6);
  });
});

describe('RunFeed', () => {
  it('lists runs with project, workspace, live step + agent and status, linking to the run', () => {
    const out = html(<RunFeed runs={[feed()]} workflowNames={{ feature_development: 'Feature development' }} agentNames={{ code_reviewer: 'Code reviewer' }} empty={null} />);
    expect(out).toContain('href="/runs/r1"');
    expect(out).toContain('Add a password reset endpoint');
    expect(out).toContain('Feature development · Audit workspace / Project_with_an_unbrokenidentifierlikename_a1b2c3');
    expect(out).toContain('Code review · Code reviewer');
    expect(out).toContain('(awaiting approval)');
    expect(out).toContain('Waiting for approval');
    expect(out).toMatch(/class="[^"]*truncate[^"]*"[^>]*title="Add a password reset endpoint"/);
  });

  it('shows no step line for finished runs and never invents one', () => {
    const out = html(<RunFeed runs={[feed({ status: 'completed', current_step: null, finished_at: '2026-12-07T10:01:00Z' })]} workflowNames={{}} agentNames={{}} empty={null} />);
    expect(out).not.toContain('Code review');
    expect(out).toContain('Completed');
    expect(out).toContain('feature_development · '); // unknown workflow name: the key
  });

  it('renders the empty state, paging and paging errors', () => {
    expect(html(<RunFeed runs={[]} workflowNames={{}} agentNames={{}} empty={<p>Nothing here</p>} />)).toContain('Nothing here');
    expect(html(<RunFeed runs={[feed()]} workflowNames={{}} agentNames={{}} empty={null} hasMore onLoadOlder={noop} />)).toContain('Load older runs');
    const failed = html(<RunFeed runs={[feed()]} workflowNames={{}} agentNames={{}} empty={null} hasMore olderError="The run list changed" onLoadOlder={noop} />);
    expect(failed).toContain('role="alert"');
    expect(failed).not.toContain('Load older runs');
  });

  it('has a labelled skeleton for loading', () => {
    expect(html(<RunFeedSkeleton />)).toContain('role="status" aria-label="Loading runs"');
  });
});
