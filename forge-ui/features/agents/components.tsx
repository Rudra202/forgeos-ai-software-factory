'use client';

import Link from 'next/link';
import { useMemo, useState, type ReactNode } from 'react';

import { Icon } from '@/components/icons';
import {
  Breadcrumbs,
  Button,
  ErrorState,
  Identifier,
  KeyValue,
  PageHeader,
  SectionHeader,
  Skeleton,
  StatusPill,
  Unavailable,
} from '@/components/ui';
import { AgentGrid, Chip } from '@/features/catalog/components';
import type { Agent, AgentActivity, ApiError, Workflow } from '@/lib/api';
import {
  ACTIVITY_SCOPE_NOTE,
  NO_ACTIVITY_TEXT,
  NO_TRACE_TEXT,
  aiModeOf,
  NO_FILTERS,
  agentActivityState,
  agentHref,
  facetCounts,
  filterAgents,
  groupAgents,
  isFiltered,
  orderedCounts,
  responsibilityOf,
  runHref,
  toggle,
  workflowHref,
  workflowsUsingAgent,
  type AgentFilters,
} from '@/lib/agents';
import { SELECTION_SCOPE_NOTE } from '@/lib/aiProviders';
import { timeAgo } from '@/lib/dashboard';
import { stepStatusMeta } from '@/lib/runs';

const FOCUS = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus';
const LINK = `rounded-sm text-accent hover:underline ${FOCUS}`;

type LoadErr = Pick<ApiError, 'message' | 'status'>;

/** Error, or "unavailable" when the endpoint does not exist on this server (404). */
export function LoadProblem({ error, onRetry, what }: { error: LoadErr; onRetry: () => void; what: string }) {
  if (error.status === 404) {
    return <Unavailable title={`${what} unavailable`}>This server does not provide it.</Unavailable>;
  }
  return <ErrorState message={error.message} onRetry={onRetry} />;
}

export function AgentsHeader() {
  return (
    <PageHeader
      title="Agents"
      description="Every agent registered in forge-control, grouped by responsibility. Agents have no runtime status of their own; activity comes from workflow runs."
      actions={
        <Link
          href="/workflows"
          className={`inline-flex items-center gap-1.5 rounded-control border border-line-strong px-3 py-1.5 text-sm font-medium hover:bg-surface-muted ${FOCUS}`}
        >
          <Icon.Workflow /> Browse workflows
        </Link>
      }
    />
  );
}

export function AgentGridSkeleton({ cards = 6 }: { cards?: number }) {
  return (
    <ul role="status" aria-label="Loading agents" className="grid grid-cols-[repeat(auto-fill,minmax(min(16rem,100%),1fr))] gap-3">
      {Array.from({ length: cards }, (_, i) => (
        <li key={i} className="flex min-w-0 flex-col gap-2 rounded-card border border-line p-4">
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-3 w-1/3" />
          <Skeleton className="h-3 w-full" />
          <Skeleton className="h-3 w-4/5" />
        </li>
      ))}
    </ul>
  );
}

/** Stateful directory: search and filter chips. Rendering lives in `AgentDirectoryView` (stateless, tested). */
export function AgentDirectory({ agents }: { agents: Agent[] }) {
  const [filters, setFilters] = useState<AgentFilters>(NO_FILTERS);
  return (
    <AgentDirectoryView
      agents={agents}
      filters={filters}
      onQuery={(query) => setFilters((f) => ({ ...f, query }))}
      onToggleCapability={(c) => setFilters((f) => ({ ...f, capabilities: toggle(f.capabilities, c) }))}
      onToggleTool={(t) => setFilters((f) => ({ ...f, tools: toggle(f.tools, t) }))}
      onClear={() => setFilters(NO_FILTERS)}
    />
  );
}

export function AgentDirectoryView({
  agents,
  filters,
  onQuery,
  onToggleCapability,
  onToggleTool,
  onClear,
}: {
  agents: Agent[];
  filters: AgentFilters;
  onQuery: (q: string) => void;
  onToggleCapability: (c: string) => void;
  onToggleTool: (t: string) => void;
  onClear: () => void;
}) {
  const capabilities = useMemo(() => facetCounts(agents, 'capabilities'), [agents]);
  const tools = useMemo(() => facetCounts(agents, 'required_tools'), [agents]);
  const visible = useMemo(() => filterAgents(agents, filters), [agents, filters]);
  const groups = useMemo(() => groupAgents(visible), [visible]);
  const filtered = isFiltered(filters);

  if (agents.length === 0) {
    return (
      <Unavailable title="No agents registered">
        forge-control reports no agents. Agents appear here as soon as they are registered.
      </Unavailable>
    );
  }

  return (
    <div className="flex min-w-0 flex-col gap-5">
      <section aria-label="Search and filters" className="flex min-w-0 flex-col gap-3">
        <label className="relative block min-w-0 sm:max-w-md">
          <span className="sr-only">Search agents</span>
          <span className="pointer-events-none absolute inset-y-0 left-2.5 flex items-center text-fg-subtle">
            <Icon.Search />
          </span>
          <input
            type="search"
            value={filters.query}
            onChange={(e) => onQuery(e.target.value)}
            placeholder="Search name, key, description, capability or tool"
            className={`w-full min-w-0 rounded-control border border-line-strong bg-surface py-1.5 pr-3 pl-8 text-sm ${FOCUS}`}
          />
        </label>
        <FacetChips label="Capability" values={capabilities} selected={filters.capabilities} onToggle={onToggleCapability} />
        <FacetChips label="Tool" values={tools} selected={filters.tools} onToggle={onToggleTool} />
        <div className="flex min-w-0 flex-wrap items-center gap-3 text-xs text-fg-muted">
          <p role="status" aria-live="polite">
            {filtered ? `${visible.length} of ${agents.length} agents match` : `${agents.length} agents`}
          </p>
          {filtered && (
            <Button variant="ghost" onClick={onClear}>
              Clear filters
            </Button>
          )}
        </div>
      </section>

      {groups.length === 0 ? (
        <div className="rounded-control border border-dashed border-line-strong px-4 py-8 text-center text-sm">
          <p className="font-medium">No agents match these filters.</p>
          <p className="mt-1 text-fg-muted">Try another search term or clear the filters.</p>
          <div className="mt-3">
            <Button variant="secondary" onClick={onClear}>
              Clear filters
            </Button>
          </div>
        </div>
      ) : (
        groups.map(({ group, agents: members }) => (
          <section key={group.key} aria-labelledby={`group-${group.key}`} className="flex min-w-0 flex-col gap-3">
            <div className="min-w-0">
              <SectionHeader id={`group-${group.key}`} title={group.label} count={members.length} />
              <p className="mt-0.5 text-xs break-words text-fg-muted">{group.description}</p>
            </div>
            <AgentGrid agents={members} hrefFor={agentHref} />
          </section>
        ))
      )}
    </div>
  );
}

function FacetChips({
  label,
  values,
  selected,
  onToggle,
}: {
  label: string;
  values: { value: string; count: number }[];
  selected: string[];
  onToggle: (v: string) => void;
}) {
  if (values.length === 0) return null;
  return (
    <fieldset className="flex min-w-0 flex-wrap items-center gap-1.5">
      <legend className="sr-only">Filter by {label.toLowerCase()} (any selected)</legend>
      <span aria-hidden className="mr-1 text-xs font-medium text-fg-muted">
        {label}
      </span>
      {values.map(({ value, count }) => {
        const on = selected.includes(value);
        return (
          <button
            key={value}
            type="button"
            aria-pressed={on}
            onClick={() => onToggle(value)}
            className={
              `inline-flex max-w-full min-w-0 items-center gap-1 rounded-full border px-2 py-0.5 text-xs break-all motion-safe:transition-colors motion-safe:duration-150 ${FOCUS} ` +
              (on
                ? 'border-accent bg-accent text-white'
                : 'border-line-strong text-fg hover:bg-surface-muted')
            }
          >
            <span className="min-w-0">{value}</span>
            <span className={on ? 'opacity-80' : 'text-fg-subtle'}>{count}</span>
          </button>
        );
      })}
    </fieldset>
  );
}

// ---- detail --------------------------------------------------------------------------------------------------

export function AgentNotFound({ agentKey }: { agentKey: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <Breadcrumbs items={[{ label: 'Agents', href: '/agents' }, { label: 'Not found' }]} />
      <div className="rounded-control border border-dashed border-line-strong px-4 py-8 text-center">
        <h1 className="text-xl font-semibold tracking-tight">Agent not found</h1>
        <p className="mx-auto mt-1 max-w-md text-sm break-all text-fg-muted">No registered agent has the key “{agentKey}”.</p>
        <Link href="/agents" className={`mt-3 inline-block text-sm ${LINK}`}>
          Back to all agents
        </Link>
      </div>
    </div>
  );
}

export function AgentDetailSkeleton() {
  return (
    <div role="status" aria-label="Loading agent" className="flex flex-col gap-4">
      <Skeleton className="h-4 w-32" />
      <Skeleton className="h-6 w-1/2" />
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-24 w-full" />
    </div>
  );
}

function Panel({ title, id, count, children }: { title: string; id: string; count?: number; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex min-w-0 flex-col gap-3 rounded-card border border-line bg-surface p-4 shadow-card">
      <SectionHeader id={id} title={title} count={count} />
      {children}
    </section>
  );
}

export function AgentDetailView({
  agent,
  workflows,
  activity,
  runsWith = null,
  picker,
}: {
  agent: Agent;
  workflows: Workflow[];
  activity: { status: 'loading' } | { status: 'error'; error: LoadErr; reload: () => void } | { status: 'ready'; data: AgentActivity };
  /** "Runs with: …" from the current AI selection (see `runsWithText`); null hides it. */
  runsWith?: string | null;
  picker?: ReactNode;
}) {
  const used = workflowsUsingAgent(workflows, agent.key);
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <Breadcrumbs items={[{ label: 'Agents', href: '/agents' }, { label: agent.name }]} />
      <PageHeader title={agent.name} description={agent.description} />
      <div className="grid min-w-0 gap-5 lg:grid-cols-3">
        <div className="flex min-w-0 flex-col gap-5 lg:col-span-2">
          <Panel title="Activity" id="agent-activity">
            <AgentActivityPanel agentKey={agent.key} activity={activity} />
          </Panel>
          <Panel title="Workflows using this agent" id="agent-workflows" count={used.length}>
            {used.length === 0 ? (
              <Unavailable title="No registered workflow uses this agent">
                It may still run inside repository-analysis or engineering jobs.{' '}
                <Link href="/workflows" className={LINK}>
                  Browse workflows
                </Link>
              </Unavailable>
            ) : (
              <ul className="divide-y divide-line">
                {used.map(({ workflow, steps }) => (
                  <li key={workflow.key} className="flex min-w-0 flex-col gap-1 py-2.5 first:pt-0 last:pb-0">
                    <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
                      <Link href={workflowHref(workflow.key)} className={`min-w-0 text-sm font-medium break-words ${LINK}`}>
                        {workflow.name}
                      </Link>
                      <Identifier value={workflow.key} className="max-w-full" />
                    </div>
                    <ul className="flex min-w-0 flex-col gap-1">
                      {steps.map((s) => (
                        <li key={s.key} className="flex min-w-0 flex-wrap items-center gap-2 text-xs text-fg-muted">
                          <span className="min-w-0 break-words">
                            Step {s.position} of {workflow.steps.length}: {s.title}
                          </span>
                          {s.requires_approval && <StatusPill tone="warning">Approval gate</StatusPill>}
                          {s.max_retries > 0 && <StatusPill tone="neutral">Retries ×{s.max_retries}</StatusPill>}
                          {s.on_error === 'continue' && <StatusPill tone="neutral">Continues on error</StatusPill>}
                        </li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>
        <div className="flex min-w-0 flex-col gap-5">
          <Panel title="AI" id="agent-ai">
            <AgentAiSummary agent={agent} activity={activity} runsWith={runsWith} picker={picker} />
          </Panel>
          <Panel title="Details" id="agent-details">
            <KeyValue
              items={[
                { label: 'Key', value: <Identifier value={agent.key} wrap /> },
                { label: 'Version', value: agent.version },
                { label: 'Group', value: <ResponsibilityLabel agent={agent} /> },
              ]}
            />
          </Panel>
          <Panel title="Capabilities" id="agent-capabilities" count={agent.capabilities.length}>
            {agent.capabilities.length === 0 ? (
              <p className="text-sm text-fg-muted">None declared.</p>
            ) : (
              <div className="flex min-w-0 flex-wrap gap-1">
                {agent.capabilities.map((c) => (
                  <Chip key={c} tone="accent">
                    {c}
                  </Chip>
                ))}
              </div>
            )}
          </Panel>
          <Panel title="Required tools" id="agent-tools" count={agent.required_tools.length}>
            {agent.required_tools.length === 0 ? (
              <p className="text-sm text-fg-muted">None. This agent needs no tools.</p>
            ) : (
              <ul className="flex min-w-0 flex-col gap-1">
                {agent.required_tools.map((t) => (
                  <li key={t} className="min-w-0">
                    <Identifier value={t} wrap />
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>
      </div>
    </div>
  );
}

/**
 * How the agent uses the model, which provider new jobs would use (the current selection, labelled as such) and
 * where its reasoning can be read. Run traces live on run steps; nothing here is inferred.
 */
export function AgentAiSummary({
  agent,
  activity,
  runsWith,
  picker,
}: {
  agent: Agent;
  activity: { status: 'loading' } | { status: 'error' } | { status: 'ready'; data: AgentActivity };
  runsWith: string | null;
  /** The shared ProviderPicker (compact), to change the selection right here. */
  picker?: ReactNode;
}) {
  const mode = aiModeOf(agent);
  if (!mode) return <p className="text-sm text-fg-muted">This API does not report how the agent uses AI.</p>;
  const recorded = activity.status === 'ready' && agentActivityState(activity.data, agent.key).kind === 'recorded';
  return (
    <div className="flex min-w-0 flex-col gap-2 text-sm">
      <div>
        <StatusPill tone={mode.tone}>{mode.label}</StatusPill>
      </div>
      <p className="break-words text-fg-muted">{mode.description}</p>
      {runsWith && <p className="break-words text-fg">{runsWith}</p>}
      {agent.ai_mode !== 'runner' && picker && (
        <div className="flex min-w-0 flex-col gap-1">
          {picker}
          <p className="text-xs text-fg-subtle">{SELECTION_SCOPE_NOTE}</p>
        </div>
      )}
      {agent.ai_mode !== 'runner' && (
        <p className="break-words text-xs text-fg-subtle">
          {recorded
            ? 'Reasoning traces (provider, model, validated output) are shown on each run step. Open a run from Activity.'
            : `${NO_TRACE_TEXT}.`}
        </p>
      )}
    </div>
  );
}

function ResponsibilityLabel({ agent }: { agent: Agent }) {
  return <span>{responsibilityOf(agent).label}</span>;
}

export function AgentActivityPanel({
  agentKey,
  activity,
  now = Date.now(),
}: {
  agentKey: string;
  activity: { status: 'loading' } | { status: 'error'; error: LoadErr; reload: () => void } | { status: 'ready'; data: AgentActivity };
  now?: number;
}) {
  if (activity.status === 'loading') {
    return (
      <div role="status" aria-label="Loading activity" className="flex flex-col gap-2">
        <Skeleton className="h-4 w-2/3" />
        <Skeleton className="h-4 w-1/2" />
      </div>
    );
  }
  if (activity.status === 'error') {
    return <LoadProblem error={activity.error} onRetry={activity.reload} what="Agent activity" />;
  }
  const { data } = activity;
  const state = agentActivityState(data, agentKey);
  const windowText = `last ${data.window_days} day${data.window_days === 1 ? '' : 's'}`;
  if (state.kind === 'none') {
    return (
      <Unavailable title={NO_ACTIVITY_TEXT}>
        Nothing in the {windowText}. {ACTIVITY_SCOPE_NOTE}
      </Unavailable>
    );
  }
  const { entry, finished } = state;
  const counts = orderedCounts(entry.counts);
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className="min-w-0">
        <h3 className="text-xs font-medium text-fg-muted">Active steps</h3>
        {entry.active.length === 0 ? (
          <p className="mt-1 text-sm text-fg-muted">No step of this agent is running or awaiting approval.</p>
        ) : (
          <ul className="mt-1 divide-y divide-line">
            {entry.active.map((a) => {
              const meta = stepStatusMeta(a.status);
              return (
                <li key={`${a.run_id}:${a.step_key}`} className="flex min-w-0 flex-wrap items-center justify-between gap-2 py-2">
                  <div className="min-w-0 flex-1">
                    <Link href={runHref(a.run_id)} className={`text-sm font-medium break-words ${LINK}`}>
                      {a.step_title}
                    </Link>
                    <p className="min-w-0 text-xs break-words text-fg-muted">
                      {a.project_name} · <span className="font-mono">{a.workflow_key}</span>
                      {a.since && <> · since {timeAgo(a.since, now)}</>}
                    </p>
                  </div>
                  <StatusPill tone={meta.tone}>{meta.label}</StatusPill>
                </li>
              );
            })}
          </ul>
        )}
      </div>
      <div className="min-w-0">
        <h3 className="text-xs font-medium text-fg-muted">
          Finished steps, {windowText} <span className="font-normal">({finished})</span>
        </h3>
        {counts.length === 0 ? (
          <p className="mt-1 text-sm text-fg-muted">None in this window.</p>
        ) : (
          <ul className="mt-1.5 flex min-w-0 flex-wrap gap-1.5">
            {counts.map(({ status, count }) => {
              const meta = stepStatusMeta(status);
              return (
                <li key={status}>
                  <StatusPill tone={meta.tone}>
                    {meta.label}: {count}
                  </StatusPill>
                </li>
              );
            })}
          </ul>
        )}
      </div>
      <p className="text-xs break-words text-fg-muted">
        {entry.last_activity_at ? `Last activity ${timeAgo(entry.last_activity_at, now)}. ` : ''}
        {ACTIVITY_SCOPE_NOTE}
      </p>
    </div>
  );
}
