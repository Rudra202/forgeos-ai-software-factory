import { renderToStaticMarkup } from 'react-dom/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Agent, AgentActivity, Workflow } from '../lib/api';
import {
  NO_ACTIVITY_TEXT,
  NO_FILTERS,
  RESPONSIBILITY_GROUPS,
  agentActivityState,
  agentHref,
  facetCounts,
  filterAgents,
  groupAgents,
  isFiltered,
  matchesQuery,
  orderedCounts,
  responsibilityOf,
  toggle,
  workflowsUsingAgent,
} from '../lib/agents';

// The 20 agents registered by forge-control's build_default_registries() (capabilities and tools as served).
const REGISTRY: [string, string, string[], string[]][] = [
  ['architect', 'Architect', ['architecture', 'planning'], []],
  ['architecture_analyst', 'Architecture Analyst', ['architecture', 'repo:analyze'], ['repo_snapshot']],
  ['code_reviewer', 'Code Reviewer', ['review', 'security'], ['proposal_reader', 'repo_snapshot']],
  ['code_understanding', 'Code Understanding', ['code', 'repo:analyze'], ['repo_snapshot']],
  ['context_retrieval', 'Repository Context', ['context'], ['repo_snapshot']],
  ['dependency_analyst', 'Dependency Analyst', ['dependencies', 'repo:analyze'], ['repo_snapshot']],
  ['developer', 'Developer', ['code'], []],
  ['documentation_analyst', 'Documentation Analyst', ['docs', 'repo:analyze'], ['repo_snapshot']],
  ['implementation_planner', 'Implementation Planner', ['architecture', 'planning'], ['repo_snapshot']],
  ['patch_generator', 'Patch Generator', ['code'], ['proposal_store', 'repo_snapshot']],
  ['plan_reviewer', 'Plan Reviewer', ['review'], ['repo_snapshot']],
  ['project_manager', 'Project Manager', ['planning', 'requirements'], []],
  ['repository_explorer', 'Repository Explorer', ['repo:analyze', 'structure'], ['repo_snapshot']],
  ['requirement_decomposition', 'Requirement Decomposition', ['planning'], ['repo_snapshot']],
  ['reviewer', 'Reviewer', ['review'], []],
  ['security_auditor', 'Security Auditor', ['review', 'security'], []],
  ['task_understanding', 'Task Understanding', ['requirements'], ['repo_snapshot']],
  ['test_analyst', 'Test Analyst', ['repo:analyze', 'tests'], ['repo_snapshot']],
  ['tester', 'Tester', ['testing'], []],
  ['validation_planner', 'Validation', ['validation'], ['proposal_reader', 'repo_snapshot']],
];
const AGENTS: Agent[] = REGISTRY.map(([key, name, capabilities, required_tools]) => ({
  key, name, capabilities, required_tools, version: '1.0.0', description: `${name} does its job.`,
}));
const agent = (key: string) => AGENTS.find((a) => a.key === key)!;

const step = (key: string, agent_key: string, o: Partial<Workflow['steps'][number]> = {}) => ({
  key, title: `Step ${key}`, agent_key, requires_approval: false, on_error: 'fail', max_retries: 0, ...o,
});
const WORKFLOWS: Workflow[] = [
  { key: 'feature_development', name: 'Feature development', description: 'd', version: '1', steps: [
    step('requirements', 'project_manager'), step('architecture', 'architect', { requires_approval: true }),
    step('implementation', 'developer', { max_retries: 2 }), step('testing', 'tester'), step('review', 'reviewer', { on_error: 'continue' }),
  ] },
  { key: 'security_review', name: 'Security review', description: 'd', version: '1', steps: [
    step('audit', 'security_auditor'), step('review', 'reviewer'),
  ] },
];

const activity = (o: Partial<AgentActivity> = {}): AgentActivity => ({
  window_days: 7, source: 'workflow_runs', generated_at: '2026-12-07T12:00:00Z',
  agents: [
    { agent_key: 'reviewer', active: [{ run_id: 'run-1', project_id: 'p1', project_name: 'Billing', workflow_key: 'feature_development', step_key: 'review', step_title: 'Review the change', status: 'awaiting_approval', since: '2026-12-07T11:00:00Z' }], counts: { succeeded: 3, skipped: 1, failed: 1 }, last_activity_at: '2026-12-07T11:00:00Z' },
    { agent_key: 'tester', active: [], counts: { succeeded: 2 }, last_activity_at: '2026-12-06T12:00:00Z' },
    { agent_key: 'architecture_analyst', active: [], counts: {}, last_activity_at: null },
  ],
  ...o,
});

// ---- render harness: fixture-driven data hooks ---------------------------------------------------------------
type Fx<T> = T | 'loading' | (Error & { status?: number });
const fixtures: { catalog: Fx<{ agents: Agent[]; workflows: Workflow[] }>; activity: Fx<AgentActivity>; key: string } = {
  catalog: 'loading', activity: 'loading', key: 'reviewer',
};
const state = <T,>(v: Fx<T>) => {
  const reload = () => undefined;
  if (v === 'loading') return { status: 'loading' as const, reload };
  if (v instanceof Error) return { status: 'error' as const, error: { message: v.message, status: v.status ?? 500 }, reload };
  return { status: 'ready' as const, data: v, reload };
};

vi.mock('next/navigation', () => ({ useParams: () => ({ key: fixtures.key }), usePathname: () => '/agents', useRouter: () => ({ push: vi.fn() }) }));
vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));
vi.mock('@/hooks/useApiData', () => ({ useApiData: () => state(fixtures.activity), useMutation: () => ({ pending: false, run: vi.fn() }) }));
vi.mock('@/features/catalog/components', async (orig) => ({
  ...(await orig<typeof import('../features/catalog/components')>()),
  useCatalog: () => state(fixtures.catalog),
}));

const { default: AgentsPage } = await import('../app/(app)/agents/page');
const { default: AgentPage } = await import('../app/(app)/agents/[key]/page');
const { AgentDirectoryView, AgentActivityPanel } = await import('../features/agents/components');
const { AgentCard, AgentGrid } = await import('../features/catalog/components');

const html = (node: React.ReactElement) => renderToStaticMarkup(node);
const noop = () => undefined;
const dir = (filters = NO_FILTERS, agents = AGENTS) =>
  html(<AgentDirectoryView agents={agents} filters={filters} onQuery={noop} onToggleCapability={noop} onToggleTool={noop} onClear={noop} />);

beforeEach(() => {
  Object.assign(fixtures, { catalog: { agents: AGENTS, workflows: WORKFLOWS }, activity: activity(), key: 'reviewer' });
});

describe('responsibility grouping', () => {
  it('puts every registered agent in exactly one deterministic group', () => {
    const expected: Record<string, string[]> = {
      review: ['code_reviewer', 'plan_reviewer', 'reviewer', 'security_auditor'],
      testing: ['test_analyst', 'tester', 'validation_planner'],
      docs: ['documentation_analyst'],
      repository: ['architecture_analyst', 'code_understanding', 'dependency_analyst', 'context_retrieval', 'repository_explorer'],
      planning: ['architect', 'implementation_planner', 'project_manager', 'requirement_decomposition', 'task_understanding'],
      code: ['developer', 'patch_generator'],
    };
    const groups = groupAgents(AGENTS);
    expect(groups.map((g) => g.group.key)).toEqual(['review', 'testing', 'docs', 'repository', 'planning', 'code']);
    for (const g of groups) expect(g.agents.map((a) => a.key).sort()).toEqual([...expected[g.group.key]!].sort());
    expect(groups.reduce((n, g) => n + g.agents.length, 0)).toBe(20);
  });

  it('is independent of input and capability order, sorts by name, and falls back to Other', () => {
    const shuffled = [...AGENTS].reverse().map((a) => ({ ...a, capabilities: [...a.capabilities].reverse() }));
    expect(groupAgents(shuffled).map((g) => g.agents.map((a) => a.key))).toEqual(groupAgents(AGENTS).map((g) => g.agents.map((a) => a.key)));
    expect(groupAgents(AGENTS)[0]!.agents.map((a) => a.name)).toEqual(['Code Reviewer', 'Plan Reviewer', 'Reviewer', 'Security Auditor']);
    const odd = { ...agent('developer'), key: 'translator', name: 'Translator', capabilities: ['i18n'] };
    expect(responsibilityOf(odd).key).toBe('other');
    expect(groupAgents([odd, agent('developer')]).map((g) => g.group.label)).toEqual(['Code', 'Other']);
    expect(responsibilityOf({ capabilities: [] }).key).toBe('other');
    expect(new Set(RESPONSIBILITY_GROUPS.map((g) => g.key)).size).toBe(RESPONSIBILITY_GROUPS.length);
  });
});

describe('search and filters', () => {
  it('searches name, key, description, capability and tool; all terms must match', () => {
    expect(matchesQuery(agent('code_reviewer'), 'code reviewer')).toBe(true);
    expect(matchesQuery(agent('code_reviewer'), 'PROPOSAL_reader')).toBe(true);
    expect(matchesQuery(agent('security_auditor'), 'security')).toBe(true);
    expect(matchesQuery(agent('tester'), 'does its job')).toBe(true);
    expect(matchesQuery(agent('tester'), 'tester snapshot')).toBe(false);
    expect(matchesQuery(agent('tester'), '   ')).toBe(true);
    expect(filterAgents(AGENTS, { ...NO_FILTERS, query: 'repo:analyze' })).toHaveLength(6);
  });

  it('ORs chips within a facet and ANDs across facets', () => {
    const keys = (f: typeof NO_FILTERS) => filterAgents(AGENTS, f).map((a) => a.key).sort();
    expect(keys({ ...NO_FILTERS, capabilities: ['security', 'docs'] })).toEqual(['code_reviewer', 'documentation_analyst', 'security_auditor']);
    expect(keys({ ...NO_FILTERS, capabilities: ['review'], tools: ['proposal_reader'] })).toEqual(['code_reviewer']);
    expect(keys({ ...NO_FILTERS, capabilities: ['review'], tools: ['proposal_reader'], query: 'nothing-like-this' })).toEqual([]);
    expect(isFiltered(NO_FILTERS)).toBe(false);
    expect(isFiltered({ ...NO_FILTERS, query: ' x ' })).toBe(true);
    expect(toggle(toggle([], 'b'), 'a')).toEqual(['a', 'b']);
    expect(toggle(['a', 'b'], 'a')).toEqual(['b']);
  });

  it('counts facet values', () => {
    const tools = facetCounts(AGENTS, 'required_tools');
    expect(tools).toEqual([{ value: 'proposal_reader', count: 2 }, { value: 'proposal_store', count: 1 }, { value: 'repo_snapshot', count: 14 }]);
    expect(facetCounts(AGENTS, 'capabilities').find((c) => c.value === 'review')?.count).toBe(4);
  });
});

describe('workflows and activity helpers', () => {
  it('finds the workflow steps an agent runs, with positions', () => {
    const used = workflowsUsingAgent(WORKFLOWS, 'reviewer');
    expect(used.map((u) => [u.workflow.key, u.steps.map((s) => s.position)])).toEqual([['feature_development', [5]], ['security_review', [2]]]);
    expect(workflowsUsingAgent(WORKFLOWS, 'architecture_analyst')).toEqual([]);
  });

  it('never invents activity: missing or empty entries are "none", not idle', () => {
    expect(agentActivityState(activity(), 'reviewer')).toMatchObject({ kind: 'recorded', finished: 5 });
    expect(agentActivityState(activity(), 'architecture_analyst')).toEqual({ kind: 'none' });
    expect(agentActivityState(activity(), 'not_in_response')).toEqual({ kind: 'none' });
    expect(orderedCounts({ skipped: 1, failed: 1, succeeded: 3, pending: 0 })).toEqual([
      { status: 'succeeded', count: 3 }, { status: 'failed', count: 1 }, { status: 'skipped', count: 1 },
    ]);
  });
});

describe('agent card overflow fix', () => {
  const longKey = 'an_extremely_long_agent_key_without_any_break_opportunity_at_all_whatsoever';

  it('uses min-w-0 containers, an Identifier with the full key as title, and wrapping text', () => {
    const out = html(<AgentCard agent={{ ...agent('reviewer'), key: longKey, description: 'x'.repeat(300) }} href={agentHref(longKey)} />);
    expect(out).toContain(`title="${longKey}"`);
    expect(out).toMatch(/class="[^"]*\bmin-w-0\b[^"]*font-mono[^"]*truncate/);
    expect(out).toMatch(/<article class="[^"]*\bmin-w-0\b/);
    expect(out).toMatch(/<p class="[^"]*break-words/);
    expect(out).not.toMatch(/\bh-\d+\b[^"]*rounded-lg/); // no fixed card height
    expect(out).toContain(`href="/agents/${longKey}"`);
  });

  it('grid items are min-w-0 and columns can shrink below 16rem', () => {
    const out = html(<AgentGrid agents={AGENTS.slice(0, 2)} />);
    expect(out).toContain('grid-cols-[repeat(auto-fill,minmax(min(16rem,100%),1fr))]');
    expect(out.match(/<li class="min-w-0">/g)).toHaveLength(2);
  });
});

describe('/agents directory', () => {
  it('shows all agents grouped, searchable, with filters, and links to /workflows instead of listing them', () => {
    fixtures.catalog = { agents: AGENTS, workflows: WORKFLOWS };
    const out = html(<AgentsPage />);
    expect(out).toContain('<h1');
    expect(out).toContain('href="/workflows"');
    expect(out).not.toContain('Feature development'); // no workflow list here any more
    expect(out).toContain('20 agents');
    expect(out).toContain('Review &amp; security');
    expect(out).toContain('type="search"');
    expect(out).toContain('aria-pressed="false"');
    for (const a of AGENTS) expect(out).toContain(`href="/agents/${a.key}"`);
    expect(out).not.toMatch(/\bidle\b/i);
  });

  it('renders filtered results, active chips and a clear action', () => {
    const out = dir({ query: '', capabilities: ['security'], tools: [] });
    expect(out).toContain('2 of 20 agents match');
    expect(out).toContain('aria-pressed="true"');
    expect(out).toContain('Clear filters');
    expect(out).toContain('Security Auditor');
    expect(out).not.toContain('Developer');
  });

  it('has a purposeful no-match state and an explicit empty-registry state', () => {
    expect(dir({ ...NO_FILTERS, query: 'zzzz' })).toContain('No agents match these filters.');
    expect(dir(NO_FILTERS, [])).toContain('No agents registered');
  });

  it('handles loading, error and unavailable', () => {
    fixtures.catalog = 'loading';
    expect(html(<AgentsPage />)).toContain('aria-label="Loading agents"');
    fixtures.catalog = Object.assign(new Error('Server error'), { status: 500 });
    const err = html(<AgentsPage />);
    expect(err).toContain('role="alert"');
    expect(err).toContain('Retry');
    fixtures.catalog = Object.assign(new Error('Not found'), { status: 404 });
    expect(html(<AgentsPage />)).toContain('Agent registry unavailable');
  });
});

describe('/agents/[key] detail', () => {
  it('shows details, workflows using the agent and recorded activity', () => {
    const out = html(<AgentPage />);
    expect(out).toContain('Reviewer');
    expect(out).toContain('href="/workflows/feature_development"');
    expect(out).toContain('href="/workflows/security_review"');
    expect(out).toContain('Step 5 of 5');
    expect(out).toContain('Continues on error');
    expect(out).toContain('href="/runs/run-1"');
    expect(out).toContain('Awaiting approval');
    expect(out).toContain('Succeeded: 3');
    expect(out).toContain('Skipped: 1');
    expect(out).toContain('last 7 days');
    expect(out).toContain('Review &amp; security');
  });

  it('says "No workflow-run activity recorded", never idle, when there is none', () => {
    fixtures.key = 'architecture_analyst';
    const out = html(<AgentPage />);
    expect(out).toContain(NO_ACTIVITY_TEXT);
    expect(out).toContain('not tracked per agent');
    expect(out).toContain('No registered workflow uses this agent');
    expect(out).not.toMatch(/\bidle\b/i);
    expect(out).toContain('repo_snapshot');
  });

  it('renders not-found for unknown keys and the loading state', () => {
    fixtures.key = 'no_such_agent';
    expect(html(<AgentPage />)).toContain('Agent not found');
    fixtures.key = '%E0%A4%A';
    expect(html(<AgentPage />)).toContain('Agent not found');
    fixtures.catalog = 'loading';
    expect(html(<AgentPage />)).toContain('aria-label="Loading agent"');
  });

  it('activity panel: loading, error with retry, and unavailable endpoint', () => {
    expect(html(<AgentActivityPanel agentKey="reviewer" activity={{ status: 'loading' }} />)).toContain('aria-label="Loading activity"');
    const err = html(<AgentActivityPanel agentKey="reviewer" activity={{ status: 'error', error: { message: 'Boom', status: 503 }, reload: noop }} />);
    expect(err).toContain('Boom');
    expect(err).toContain('Retry');
    const missing = html(<AgentActivityPanel agentKey="reviewer" activity={{ status: 'error', error: { message: 'x', status: 404 }, reload: noop }} />);
    expect(missing).toContain('Agent activity unavailable');
  });

  it('renders API text as text (no HTML injection)', () => {
    fixtures.catalog = { agents: [{ ...agent('reviewer'), description: '<img src=x onerror=alert(1)>' }], workflows: [] };
    const out = html(<AgentPage />);
    expect(out).not.toContain('<img');
    expect(out).toContain('&lt;img');
  });
});
