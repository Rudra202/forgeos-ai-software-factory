/**
 * Pure helpers for the Agents workspace (no React; unit-tested).
 *
 * Agents come from the registry (`GET /agents`). The registry has NO runtime status: activity comes only from
 * `GET /agents/activity`, which is derived from workflow-run steps. Nothing here invents a state such as "idle".
 */

import { defaultLabel, type ProviderSelection, type ProvidersResponse } from './aiProviders';
import type { Agent, AgentActivity, StepStatus, Workflow } from './api';

export type ResponsibilityKey = 'review' | 'testing' | 'docs' | 'repository' | 'planning' | 'code' | 'other';

export interface ResponsibilityGroup {
  key: ResponsibilityKey;
  label: string;
  description: string;
  /** Capabilities that put an agent in this group. */
  capabilities: readonly string[];
}

/**
 * Responsibility groups in PRIORITY order: an agent joins the first group with any matching capability, so each
 * agent is in exactly one group and the result is deterministic (independent of capability order). Example:
 * `code_reviewer` (review, security) is "Review & security"; `test_analyst` (repo:analyze, tests) is "Testing &
 * validation"; `architecture_analyst` (architecture, repo:analyze) is "Repository analysis".
 */
export const RESPONSIBILITY_GROUPS: readonly ResponsibilityGroup[] = [
  { key: 'review', label: 'Review & security', description: 'Review plans and changes; audit security.', capabilities: ['review', 'security'] },
  { key: 'testing', label: 'Testing & validation', description: 'Plan and analyse tests and validation.', capabilities: ['testing', 'tests', 'validation'] },
  { key: 'docs', label: 'Documentation', description: 'Analyse and write documentation.', capabilities: ['docs', 'documentation'] },
  { key: 'repository', label: 'Repository analysis', description: 'Explore and understand a repository snapshot.', capabilities: ['repo:analyze', 'context', 'structure', 'dependencies'] },
  { key: 'planning', label: 'Planning & architecture', description: 'Requirements, architecture and implementation plans.', capabilities: ['planning', 'architecture', 'requirements'] },
  { key: 'code', label: 'Code', description: 'Write code and generate patches.', capabilities: ['code'] },
];

export const OTHER_GROUP: ResponsibilityGroup = {
  key: 'other', label: 'Other', description: 'Capabilities outside the groups above.', capabilities: [],
};

export function responsibilityOf(agent: Pick<Agent, 'capabilities'>): ResponsibilityGroup {
  const caps = new Set(agent.capabilities.map((c) => c.toLowerCase()));
  return RESPONSIBILITY_GROUPS.find((g) => g.capabilities.some((c) => caps.has(c))) ?? OTHER_GROUP;
}

/** Non-empty groups in priority order ("Other" last); agents inside a group sorted by name, then key. */
export function groupAgents<A extends Agent>(agents: A[]): { group: ResponsibilityGroup; agents: A[] }[] {
  const order = [...RESPONSIBILITY_GROUPS, OTHER_GROUP];
  const buckets = new Map<ResponsibilityKey, A[]>(order.map((g) => [g.key, []]));
  for (const a of agents) buckets.get(responsibilityOf(a).key)!.push(a);
  return order
    .map((group) => ({ group, agents: sortAgents(buckets.get(group.key)!) }))
    .filter((g) => g.agents.length > 0);
}

export function sortAgents<A extends Pick<Agent, 'name' | 'key'>>(agents: A[]): A[] {
  return [...agents].sort((a, b) => a.name.localeCompare(b.name, 'en') || a.key.localeCompare(b.key, 'en'));
}

/** Search over name, key, description, capabilities and tools. Every whitespace-separated term must match. */
export function matchesQuery(agent: Agent, query: string): boolean {
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (terms.length === 0) return true;
  const haystack = [agent.name, agent.key, agent.description, ...agent.capabilities, ...agent.required_tools]
    .join('\n')
    .toLowerCase();
  return terms.every((t) => haystack.includes(t));
}

export interface AgentFilters {
  query: string;
  capabilities: string[];
  tools: string[];
}

export const NO_FILTERS: AgentFilters = { query: '', capabilities: [], tools: [] };

/**
 * Within one facet, chips are alternatives (an agent with ANY selected capability matches). Across facets they
 * combine (capability AND tool AND search).
 */
export function filterAgents<A extends Agent>(agents: A[], f: AgentFilters): A[] {
  return agents.filter(
    (a) =>
      matchesQuery(a, f.query) &&
      (f.capabilities.length === 0 || f.capabilities.some((c) => a.capabilities.includes(c))) &&
      (f.tools.length === 0 || f.tools.some((t) => a.required_tools.includes(t))),
  );
}

export function isFiltered(f: AgentFilters): boolean {
  return f.query.trim() !== '' || f.capabilities.length > 0 || f.tools.length > 0;
}

/** Facet values with their agent counts, sorted by value. */
export function facetCounts(agents: Agent[], facet: 'capabilities' | 'required_tools'): { value: string; count: number }[] {
  const counts = new Map<string, number>();
  for (const a of agents) for (const v of new Set(a[facet])) counts.set(v, (counts.get(v) ?? 0) + 1);
  return [...counts].map(([value, count]) => ({ value, count })).sort((a, b) => a.value.localeCompare(b.value, 'en'));
}

export function toggle(list: string[], value: string): string[] {
  return list.includes(value) ? list.filter((v) => v !== value) : [...list, value].sort((a, b) => a.localeCompare(b, 'en'));
}

export function agentHref(key: string): string {
  return `/agents/${encodeURIComponent(key)}`;
}

export function workflowHref(key: string): string {
  return `/workflows/${encodeURIComponent(key)}`;
}

export function runHref(id: string): string {
  return `/runs/${encodeURIComponent(id)}`;
}

/** Workflows with at least one step run by `agentKey`, and those steps (in workflow order). */
export function workflowsUsingAgent(workflows: Workflow[], agentKey: string) {
  return workflows
    .map((wf) => ({
      workflow: wf,
      steps: wf.steps.map((s, i) => ({ ...s, position: i + 1 })).filter((s) => s.agent_key === agentKey),
    }))
    .filter((w) => w.steps.length > 0);
}

export type AgentActivityEntry = AgentActivity['agents'][number];

/**
 * What the activity endpoint says about one agent:
 * - `recorded`: active steps and/or finished-step counts in the window;
 * - `none`: no workflow-run activity recorded (the agent may still work inside analysis/engineering jobs, which
 *   are not tracked per agent). Never presented as "idle".
 */
export function agentActivityState(activity: AgentActivity, agentKey: string):
  | { kind: 'recorded'; entry: AgentActivityEntry; finished: number }
  | { kind: 'none' } {
  const entry = activity.agents.find((a) => a.agent_key === agentKey);
  if (!entry) return { kind: 'none' };
  const finished = Object.values(entry.counts).reduce<number>((sum, n) => sum + (n ?? 0), 0);
  if (entry.active.length === 0 && finished === 0 && !entry.last_activity_at) return { kind: 'none' };
  return { kind: 'recorded', entry, finished };
}

/** Display order for finished-step counts. Unknown statuses go last, alphabetically. */
const COUNT_ORDER: StepStatus[] = ['succeeded', 'approved', 'failed', 'rejected', 'interrupted', 'skipped', 'cancelled', 'awaiting_approval', 'running', 'pending'];

export function orderedCounts(counts: AgentActivityEntry['counts']): { status: StepStatus; count: number }[] {
  return (Object.entries(counts) as [StepStatus, number | undefined][])
    .filter(([, n]) => typeof n === 'number' && n > 0)
    .map(([status, n]) => ({ status, count: n as number }))
    .sort((a, b) => {
      const ia = COUNT_ORDER.indexOf(a.status);
      const ib = COUNT_ORDER.indexOf(b.status);
      return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib) || a.status.localeCompare(b.status, 'en');
    });
}

export const NO_ACTIVITY_TEXT = 'No workflow-run activity recorded';
export const ACTIVITY_SCOPE_NOTE =
  'Activity comes from workflow runs only. Agents that work inside repository-analysis or engineering jobs are not tracked per agent.';

// ---- AI mode (from the registry's `ai_mode`; never guessed from keys) -------------------------------------------

export type AiMode = NonNullable<Agent['ai_mode']>;

export interface AiModeDef {
  label: string;
  description: string;
  tone: 'accent' | 'neutral';
}

export const AI_MODES: Record<AiMode, AiModeDef> = {
  model: {
    label: 'Model-native',
    description: 'Its output is a model call through the shared provider gateway, validated against a schema.',
    tone: 'accent',
  },
  model_reasoning: {
    label: 'Evidence + model reasoning',
    description:
      'Computes an evidence-backed result from the repository snapshot. With AI enabled it adds validated model reasoning; a model failure fails the step instead of being hidden.',
    tone: 'accent',
  },
  runner: {
    label: 'No model',
    description: 'Never calls a model. It runs permitted checks through the execution runner.',
    tone: 'neutral',
  },
};

/** The agent's AI mode, or null when the API does not report one. */
export function aiModeOf(agent: Pick<Agent, 'ai_mode'>): AiModeDef | null {
  return agent.ai_mode && agent.ai_mode in AI_MODES ? AI_MODES[agent.ai_mode] : null;
}

/**
 * "Runs with: …" for one agent. This is the CURRENT SELECTION (or server default) that new jobs would use, not a
 * property of the agent; null for agents that never call a model or when the mode is unknown.
 */
export function runsWithText(
  agent: Pick<Agent, 'ai_mode'>,
  selection: ProviderSelection | null,
  providers: ProvidersResponse | null,
): string | null {
  if (!agent.ai_mode || agent.ai_mode === 'runner') return null;
  if (!providers) return 'Runs with: the current selection (loading…)';
  if (selection) {
    const info = providers.providers.find((p) => p.key === selection.provider);
    return `Runs with: ${info?.label ?? selection.provider} · ${selection.model ?? info?.default_model ?? 'default model'} (your current selection)`;
  }
  return `Runs with: ${defaultLabel(providers.default).replace(/^Server default: /, '')} (server default)`;
}

export const NO_TRACE_TEXT = 'No run trace recorded';
