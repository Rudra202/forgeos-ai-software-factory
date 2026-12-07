import { renderToStaticMarkup } from 'react-dom/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentActivity, Platform, RunFeedItem, Workspace } from '../lib/api';
import {
  attentionItems,
  dashboardPollInterval,
  greeting,
  runsQuery,
  summarizeActivity,
  timeAgo,
  workspaceTotals,
} from '../lib/dashboard';
import { runStatusMeta as runMeta, stepStatusMeta as stepMeta } from '../lib/runs';

// Fixture-driven API: each loader returns its fixture synchronously; 'loading' stays pending; Errors become error states.
type Fx<T> = T | 'loading' | (Error & { status?: number });
const fixtures: { active: Fx<RunFeedItem[]>; failed: Fx<RunFeedItem[]>; recent: Fx<RunFeedItem[]>; activity: Fx<AgentActivity>; workspaces: Fx<Workspace[]>; platform: Fx<Platform> } = {
  active: [], failed: [], recent: [], activity: 'loading', workspaces: [], platform: 'loading',
};
const resolve = <T,>(v: Fx<T>) => (v === 'loading' ? new Promise(() => undefined) : v instanceof Error ? { __error: v } : v);

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ user: { display_name: 'Ada' }, handleUnauthorized: vi.fn() }) }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => '/dashboard' }));
vi.mock('@/hooks/useApiData', () => ({
  useApiData: (loader: (s: AbortSignal) => unknown) => {
    const out = loader(new AbortController().signal);
    const reload = () => undefined;
    if (out instanceof Promise) return { status: 'loading', reload };
    if (out && typeof out === 'object' && '__error' in out) {
      const e = (out as { __error: Error & { status?: number } }).__error;
      return { status: 'error', error: { message: e.message, status: e.status ?? 500 }, reload };
    }
    return { status: 'ready', data: out, reload };
  },
  useMutation: () => ({ pending: false, run: vi.fn() }),
}));
vi.mock('@/features/dashboard/api', () => ({
  dashboardApi: {
    runs: (statuses: string[] | null) =>
      statuses === null ? resolve(fixtures.recent) : statuses.includes('failed') ? resolve(fixtures.failed) : resolve(fixtures.active),
    agentActivity: () => resolve(fixtures.activity),
    platform: () => resolve(fixtures.platform),
  },
}));
vi.mock('@/features/workspaces/api', () => ({ workspacesApi: { list: () => resolve(fixtures.workspaces) } }));

const { DashboardView } = await import('../features/dashboard/DashboardView');
const { default: DashboardPage } = await import('../app/(app)/dashboard/page');
const { ActiveRunList, AgentActivitySummary, AttentionStrip, LoadError, PlatformSummary, RecentRunList, WorkspaceSummary } = await import(
  '../features/dashboard/components'
);

const html = (node: React.ReactElement) => renderToStaticMarkup(node);
const NOW = Date.parse('2026-12-07T12:00:00Z');

const run = (o: Partial<RunFeedItem> = {}): RunFeedItem => ({
  id: 'r1', project_id: 'p1', workflow_key: 'feature_delivery_with_a_long_workflow_key', task: 'Add CSV export', status: 'running',
  provider: 'mock', provider_simulated: true, error: null, created_by: 'u', created_at: '2026-12-07T11:50:00Z',
  started_at: '2026-12-07T11:55:00Z', finished_at: null, retry_count: 0, last_retried_at: null,
  project_name: 'Billing', workspace_id: 'w1', workspace_name: 'Team',
  current_step: { step_key: 'plan', title: 'Plan the change', agent_key: 'architecture_analyst', status: 'running' },
  ...o,
});

const activity = (o: Partial<AgentActivity> = {}): AgentActivity => ({
  window_days: 7, source: 'workflow_runs', generated_at: '2026-12-07T12:00:00Z',
  agents: [
    { agent_key: 'architecture_analyst', active: [{ run_id: 'r1', project_id: 'p1', project_name: 'Billing', workflow_key: 'wf', step_key: 'plan', step_title: 'Plan the change', status: 'running', since: '2026-12-07T11:55:00Z' }], counts: { succeeded: 3, failed: 1 }, last_activity_at: '2026-12-07T11:55:00Z' },
    { agent_key: 'code_reviewer', active: [], counts: { succeeded: 2, skipped: 1 }, last_activity_at: '2026-12-06T10:00:00Z' },
    { agent_key: 'docs_writer', active: [], counts: {}, last_activity_at: null },
  ],
  ...o,
});

const ws = (o: Partial<Workspace> = {}): Workspace => ({ id: 'w1', name: 'Team', description: 'Core work', owner_id: 'u', role: 'owner', project_count: 2, created_at: '', updated_at: '', ...o });

const platform: Platform = {
  llm_provider: 'mock', llm_simulated: true, llm_fallback_reason: 'No API key configured', decision_engine: 'rules', decision_simulated: false,
  decision_fallback_reason: null, execution_mode: 'disabled', executes_code: false, execution_note: 'Generated code is never executed.',
};

beforeEach(() => {
  Object.assign(fixtures, { active: [], failed: [], recent: [], activity: activity(), workspaces: [ws()], platform });
});

describe('dashboard helpers', () => {
  it('uses the shared lib/runs status meta (skipped is never success)', () => {
    expect(runMeta('waiting_for_approval')).toEqual({ label: 'Waiting for approval', tone: 'warning' });
    expect(runMeta('running')).toEqual({ label: 'Running', tone: 'running' });
    expect(runMeta('queued').tone).toBe('neutral');
    expect(runMeta('completed').tone).toBe('success');
    expect(runMeta('rejected').tone).toBe('danger');
    expect(stepMeta('skipped')).toEqual({ label: 'Skipped', tone: 'neutral' });
    expect(stepMeta('succeeded').tone).toBe('success');
    expect(stepMeta('skipped').tone).not.toBe(stepMeta('succeeded').tone);
    expect(stepMeta('awaiting_approval')).toEqual({ label: 'Awaiting approval', tone: 'warning' });
  });

  it('greets by time of day', () => {
    expect(greeting('Ada', new Date(2026, 11, 7, 9))).toBe('Good morning, Ada');
    expect(greeting('Ada', new Date(2026, 11, 7, 14))).toBe('Good afternoon, Ada');
    expect(greeting(undefined, new Date(2026, 11, 7, 20))).toBe('Good evening');
  });

  it('orders attention items: oldest approvals first, then newest failures', () => {
    const a1 = run({ id: 'a1', status: 'waiting_for_approval', created_at: '2026-12-07T10:00:00Z' });
    const a2 = run({ id: 'a2', status: 'waiting_for_approval', created_at: '2026-12-07T09:00:00Z' });
    const f1 = run({ id: 'f1', status: 'failed', created_at: '2026-12-06T10:00:00Z' });
    const f2 = run({ id: 'f2', status: 'failed', created_at: '2026-12-07T10:00:00Z' });
    const items = attentionItems([run(), a1, a2], [f1, f2]);
    expect(items.map((i) => `${i.kind}:${i.run.id}`)).toEqual(['approval:a2', 'approval:a1', 'failed:f2', 'failed:f1']);
    expect(attentionItems([run()], [])).toEqual([]);
  });

  it('summarises agent activity without inventing idleness', () => {
    const s = summarizeActivity(activity());
    expect(s.active).toHaveLength(1);
    expect(s.active[0]!.agent_key).toBe('architecture_analyst');
    expect(s.finishedSteps).toBe(7);
    expect(s.totals).toEqual([{ status: 'succeeded', count: 5 }, { status: 'failed', count: 1 }, { status: 'skipped', count: 1 }]);
    expect(s.agentsWithActivity).toBe(2);
    expect(s.agentsWithoutActivity).toBe(1);
    expect(s.totalAgents).toBe(3);
  });

  it('totals workspaces and projects, flagging missing counts', () => {
    expect(workspaceTotals([ws(), ws({ id: 'w2', project_count: 3 }), ws({ id: 'w3', project_count: null })])).toEqual({ workspaces: 3, projects: 5, unknownCounts: 1 });
  });

  it('polls only while runs are active and builds the feed query', () => {
    expect(dashboardPollInterval(undefined)).toBeNull();
    expect(dashboardPollInterval([])).toBeNull();
    expect(dashboardPollInterval([run()])).toBe(5000);
    expect(runsQuery(['queued', 'running'], 20)).toEqual({ status: 'queued,running', limit: '20' });
    expect(runsQuery(null, 500)).toEqual({ limit: '100' });
    expect(timeAgo('2026-12-07T11:30:00Z', NOW)).toBe('30 min ago');
    expect(timeAgo(null, NOW)).toBe('');
  });
});

describe('dashboard sections', () => {
  it('attention strip links each item to its run and states why', () => {
    const out = html(<AttentionStrip now={NOW} items={[{ kind: 'approval', run: run({ status: 'waiting_for_approval' }) }, { kind: 'failed', run: run({ id: 'f', status: 'failed', error: 'Agent timed out' }) }]} />);
    expect(out).toContain('Needs your attention');
    expect(out).toContain('href="/runs/r1"');
    expect(out).toContain('href="/runs/f"');
    expect(out).toContain('Approval needed');
    expect(out).toContain('Agent timed out');
    expect(html(<AttentionStrip now={NOW} items={[]} />)).toBe('');
  });

  it('active runs show the current step and agent, with identifiers that truncate', () => {
    const out = html(<ActiveRunList now={NOW} runs={[run()]} />);
    expect(out).toContain('Plan the change');
    expect(out).toContain('title="architecture_analyst"');
    expect(out).toContain('title="feature_delivery_with_a_long_workflow_key"');
    expect(out).toContain('started 5 min ago');
    expect(out).toContain('min-w-0');
    expect(html(<ActiveRunList now={NOW} runs={[run({ current_step: null })]} />)).toContain('No current step reported.');
    expect(html(<ActiveRunList now={NOW} runs={[]} />)).toContain('No runs in progress');
    // For a queued run the API's current_step is the next step to run.
    expect(html(<ActiveRunList now={NOW} runs={[run({ status: 'queued', started_at: null })]} />)).toContain('Next step');
  });

  it('recent runs show status text, location and simulated provider', () => {
    const out = html(<RecentRunList now={NOW} runs={[run({ status: 'completed' })]} />);
    expect(out).toContain('Completed');
    expect(out).toContain('Team / Billing');
    expect(out).toContain('simulated provider');
    expect(out).toContain('<time dateTime="2026-12-07T11:50:00Z"');
    expect(html(<RecentRunList now={NOW} runs={[]} />)).toContain('No runs yet');
  });

  it('agent activity is honestly scoped to workflow runs', () => {
    const out = html(<AgentActivitySummary now={NOW} summary={summarizeActivity(activity())} />);
    expect(out).toContain('From workflow runs only');
    expect(out).toContain('1 agents have no workflow-run activity recorded');
    expect(out).toContain('href="/runs/r1"');
    expect(out).toContain('2/3');
    expect(out).toContain('Finished (7 days)');
    expect(out).toContain('title="Billing"');
    expect(out).toContain('class="min-w-0 truncate" title="Plan the change"');
    expect(out).toContain('<span class="block truncate text-xs text-fg-subtle" title="Billing">Billing</span>');
    expect(out).toContain('· 5 min ago');
    expect(out).not.toMatch(/·\s*·/);
    expect(out).not.toMatch(/\bIdle\b/);
    const quiet = html(<AgentActivitySummary now={NOW} summary={summarizeActivity(activity({ agents: [{ agent_key: 'x', active: [], counts: {}, last_activity_at: null }] }))} />);
    expect(quiet).toContain('No agent is working on a workflow step right now.');
    expect(quiet).not.toContain('Finished steps, last');
  });

  it('workspace summary lists workspaces with counts and an empty state', () => {
    const out = html(<WorkspaceSummary workspaces={[ws(), ws({ id: 'w2', name: 'Lab', project_count: null, role: 'viewer' })]} />);
    expect(out).toContain('2 workspaces · 2 projects');
    expect(out).toContain('without a count');
    expect(out).toContain('href="/workspaces/w2"');
    expect(html(<WorkspaceSummary workspaces={[]} />)).toContain('No workspaces yet');
  });

  it('platform mode says what is simulated', () => {
    const out = html(<PlatformSummary p={platform} />);
    expect(out).toContain('Simulated, no real AI');
    expect(out).toContain('No code executed');
    expect(out).toContain('Mock in use: No API key configured');
    expect(out).toContain('<dl');
  });

  it('a missing endpoint reads as unavailable; other errors can be retried', () => {
    expect(html(<LoadError what="Run feed" error={{ message: 'Not Found', status: 404 }} onRetry={() => undefined} />)).toContain('Run feed unavailable');
    const err = html(<LoadError what="Run feed" error={{ message: 'Cannot reach the ForgeOS API', status: 0 }} onRetry={() => undefined} />);
    expect(err).toContain('Cannot reach the ForgeOS API');
    expect(err).toContain('Retry');
  });
});

describe('dashboard page', () => {
  it('renders the greeting, quick actions and every section from API data', () => {
    fixtures.active = [run(), run({ id: 'a', status: 'waiting_for_approval' })];
    fixtures.failed = [run({ id: 'f', status: 'failed' })];
    fixtures.recent = [run({ status: 'completed' })];
    const out = html(<DashboardPage />);
    expect(out.match(/<h1/g)).toHaveLength(1);
    expect(out).toMatch(/<span class="block truncate" title="Good (morning|afternoon|evening), Ada">/);
    expect(out).toContain('New workspace');
    expect(out).toContain('href="/builder"');
    expect(out).toContain('href="/workflows"');
    expect(out).toContain('aria-label="Refresh dashboard"');
    expect(out).toContain('Needs your attention');
    for (const id of ['active-runs', 'recent-runs', 'agent-activity', 'workspaces', 'platform']) expect(out).toContain(`aria-labelledby="${id}"`);
    expect(out).toContain('lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]');
  });

  it('shows skeletons while loading, not spinners', () => {
    Object.assign(fixtures, { active: 'loading', failed: 'loading', recent: 'loading', activity: 'loading', workspaces: 'loading', platform: 'loading' });
    const out = html(<DashboardView />);
    for (const label of ['Loading active runs', 'Loading recent runs', 'Loading agent activity', 'Loading workspaces', 'Loading platform mode']) {
      expect(out).toContain(`aria-label="${label}"`);
    }
    expect(out).not.toContain('animate-spin');
    expect(out).not.toContain('Needs your attention');
  });

  it('shows unavailable and error states per section', () => {
    fixtures.active = Object.assign(new Error('Not Found'), { status: 404 });
    fixtures.activity = Object.assign(new Error('Not Found'), { status: 404 });
    fixtures.workspaces = new Error('Cannot reach the ForgeOS API');
    const out = html(<DashboardView />);
    expect(out).toContain('Run feed unavailable');
    expect(out).toContain('Agent activity unavailable');
    expect(out).toContain('Cannot reach the ForgeOS API');
  });
});

describe('metric strip (Phase 3)', () => {
  it('shows real counts, "—" while loading, and "N+" for a capped page', async () => {
    const { MetricStrip } = await import('../features/dashboard/components');
    const out = html(
      <MetricStrip
        metrics={[
          { label: 'Active runs', value: 3, href: '#active-runs' },
          { label: 'Recent failures', value: 5, cap: 5 },
          { label: 'Workspaces', value: null },
        ]}
      />,
    );
    expect(out).toContain('Active runs');
    expect(out).toMatch(/>3<\/dd>/);
    expect(out).toContain('5+');
    expect(out).toMatch(/>—<\/dd>/);
    expect(out).not.toMatch(/>0<\/dd>/);
    expect(out).toContain('href="#active-runs"');
  });
});
