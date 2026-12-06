'use client';

import { Badge, Card, ErrorState, LoadingState } from '@/components/ui';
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

export function AgentGrid({ agents }: { agents: Agent[] }) {
  return (
    <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {agents.map((a) => (
        <li key={a.key} className="rounded-lg border border-zinc-200 p-4 dark:border-zinc-800">
          <div className="flex items-start justify-between gap-2">
            <h3 className="font-medium">{a.name}</h3>
            <code className="text-xs text-zinc-500">{a.key}</code>
          </div>
          <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">{a.description}</p>
          <div className="mt-3 flex flex-wrap gap-1">
            {a.capabilities.map((c) => (
              <Badge key={c} tone="indigo">
                {c}
              </Badge>
            ))}
          </div>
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
        <Card key={wf.key} title={wf.name} actions={<code className="text-xs text-zinc-500">{wf.key}</code>}>
          <p className="mb-4 text-sm text-zinc-600 dark:text-zinc-400">{wf.description}</p>
          <ol className="flex flex-col gap-2">
            {wf.steps.map((s, i) => (
              <li key={s.key} className="flex flex-wrap items-center gap-3 text-sm">
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-zinc-100 text-xs font-medium dark:bg-zinc-800">{i + 1}</span>
                <span className="font-medium">{s.title}</span>
                <span className="text-zinc-500">→ {agentName(s.agent_key)}</span>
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
