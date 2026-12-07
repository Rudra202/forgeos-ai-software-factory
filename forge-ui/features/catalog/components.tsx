'use client';

import Link from 'next/link';
import type { ReactNode } from 'react';

import { Badge, Card, ErrorState, Identifier, LoadingState, StatusPill } from '@/components/ui';
import { aiModeOf } from '@/lib/agents';
import { useApiData } from '@/hooks/useApiData';
import type { Agent, Platform, Workflow } from '@/lib/api';

import { catalogApi } from './api';

/** Shows exactly what is real and what is simulated. Driven by /platform, never hard-coded. */
export function PlatformStatus() {
  const platform = useApiData((signal) => catalogApi.platform(signal), []);
  return (
    <Card title="Platform mode">
      {platform.status === 'loading' && <LoadingState />}
      {platform.status === 'error' && <ErrorState message={platform.error.message} onRetry={platform.reload} />}
      {platform.status === 'ready' && <PlatformDetails p={platform.data} />}
    </Card>
  );
}

export function PlatformDetails({ p }: { p: Platform }) {
  return (
    <dl className="grid gap-3 text-sm">
      <div className="flex items-center justify-between gap-2">
        <dt className="text-zinc-500">AI provider</dt>
        <dd className="flex items-center gap-2">
          <code>{p.llm_provider}</code>
          {p.llm_simulated ? <Badge tone="amber">Simulated — no real AI</Badge> : <Badge tone="green">Live</Badge>}
        </dd>
      </div>
      {p.llm_fallback_reason && <p className="text-xs text-amber-700 dark:text-amber-300">Mock in use: {p.llm_fallback_reason}</p>}
      {p.llm_model && (
        <div className="flex items-center justify-between gap-2">
          <dt className="text-zinc-500">Model</dt>
          <dd><code>{p.llm_model}</code></dd>
        </div>
      )}
      {p.ai_patch_generation !== undefined && (
        <div className="flex items-center justify-between gap-2">
          <dt className="text-zinc-500">AI patch generation</dt>
          <dd>{p.ai_patch_generation && !p.llm_simulated ? <Badge tone="green">On</Badge>
            : p.ai_patch_generation ? <Badge tone="amber">On — mock provider, simulated</Badge>
              : <Badge>Off — patches are labelled placeholders</Badge>}</dd>
        </div>
      )}
      <div className="flex items-center justify-between gap-2">
        <dt className="text-zinc-500">Decision engine</dt>
        <dd className="flex items-center gap-2">
          <code>{p.decision_engine}</code>
          {p.decision_simulated ? <Badge tone="amber">Mock</Badge> : <Badge tone="green">Deterministic rules</Badge>}
        </dd>
      </div>
      {p.decision_fallback_reason && <p className="text-xs text-zinc-500">{p.decision_fallback_reason}</p>}
      <div className="flex items-center justify-between gap-2">
        <dt className="text-zinc-500">Code execution</dt>
        <dd className="flex items-center gap-2">
          <code>{p.execution_mode}</code>
          {p.executes_code ? <Badge tone="red">Executes code</Badge> : <Badge>No code executed</Badge>}
        </dd>
      </div>
      <p className="text-xs text-zinc-500">{p.execution_note}</p>
    </dl>
  );
}

/** Small label chip for capabilities and tools. Wraps instead of overflowing when a value is long. */
export function Chip({ children, tone = 'neutral' }: { children: ReactNode; tone?: 'neutral' | 'accent' }) {
  return (
    <span
      className={
        'inline-flex max-w-full min-w-0 items-center rounded-full px-2 py-0.5 text-xs font-medium break-all ' +
        (tone === 'accent'
          ? 'bg-indigo-50 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300'
          : 'bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300')
      }
    >
      {children}
    </span>
  );
}

/**
 * One agent card. Overflow fix (root cause): the old card put the unbreakable `agent_key` in a flex row with no
 * `min-w-0`, inside grid items whose default `min-width: auto` let the key widen the whole column. Here every
 * flex/grid child holding text has `min-w-0`, the key is an <Identifier> (truncated, full value in `title`), and
 * name/description wrap.
 */
export function AgentCard({ agent, href }: { agent: Agent; href?: string }) {
  return (
    <article className="flex h-full min-w-0 flex-col gap-2 rounded-card border border-line bg-surface p-4 shadow-card">
      <div className="flex min-w-0 items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-semibold break-words">
            {href ? (
              <Link
                href={href}
                className="rounded-sm hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
              >
                {agent.name}
              </Link>
            ) : (
              agent.name
            )}
          </h3>
          <Identifier value={agent.key} className="mt-0.5" />
        </div>
        <span className="shrink-0 text-xs text-fg-subtle">v{agent.version}</span>
      </div>
      <p className="text-sm break-words text-fg-muted">{agent.description}</p>
      {aiModeOf(agent) && (
        <div className="flex min-w-0" title={aiModeOf(agent)!.description}>
          <StatusPill tone={aiModeOf(agent)!.tone}>{aiModeOf(agent)!.label}</StatusPill>
        </div>
      )}
      {agent.capabilities.length > 0 && (
        <div className="flex min-w-0 flex-wrap gap-1" aria-label="Capabilities">
          {agent.capabilities.map((c) => (
            <Chip key={c} tone="accent">
              {c}
            </Chip>
          ))}
        </div>
      )}
      {agent.required_tools.length > 0 && (
        <p className="min-w-0 text-xs break-words text-fg-subtle">
          Tools: <span className="font-mono">{agent.required_tools.join(', ')}</span>
        </p>
      )}
    </article>
  );
}

export function AgentGrid({ agents, hrefFor }: { agents: Agent[]; hrefFor?: (key: string) => string }) {
  return (
    <ul className="grid grid-cols-[repeat(auto-fill,minmax(min(16rem,100%),1fr))] gap-3">
      {agents.map((a) => (
        <li key={a.key} className="min-w-0">
          <AgentCard agent={a} href={hrefFor?.(a.key)} />
        </li>
      ))}
    </ul>
  );
}

export function WorkflowListView({ workflows, agents }: { workflows: Workflow[]; agents: Agent[] }) {
  const agentName = (key: string) => agents.find((a) => a.key === key)?.name ?? key;
  return (
    <div className="flex flex-col gap-4">
      {workflows.map((wf) => (
        <Card key={wf.key} title={wf.name} actions={<Identifier value={wf.key} className="max-w-full" />}>
          <p className="mb-4 text-sm break-words text-zinc-600 dark:text-zinc-400">{wf.description}</p>
          <ol className="flex flex-col gap-2">
            {wf.steps.map((s, i) => (
              <li key={s.key} className="flex flex-wrap items-center gap-3 text-sm">
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-zinc-100 text-xs font-medium dark:bg-zinc-800">{i + 1}</span>
                <span className="min-w-0 font-medium break-words">{s.title}</span>
                <span className="min-w-0 break-words text-zinc-500">→ {agentName(s.agent_key)}</span>
                {s.requires_approval && <Badge tone="amber">Human approval</Badge>}
                {s.max_retries > 0 && <Badge>retries ×{s.max_retries}</Badge>}
              </li>
            ))}
          </ol>
        </Card>
      ))}
    </div>
  );
}

export function useCatalog() {
  return useApiData(async (signal) => {
    const [agents, workflows] = await Promise.all([catalogApi.agents(signal), catalogApi.workflows(signal)]);
    return { agents, workflows };
  }, []);
}
