'use client';

/** Dashboard sections. Presentational: data comes in as props from real API responses. */

import Link from 'next/link';
import type { ReactNode } from 'react';

import { Icon } from '@/components/icons';
import { Button, ErrorState, Identifier, KeyValue, RoleBadge, SectionHeader, Skeleton, StatusPill, Unavailable } from '@/components/ui';
import type { ApiError, Platform, RunFeedItem, StepStatus, Workspace } from '@/lib/api';
import { runHref, timeAgo, workspaceTotals, type ActivitySummary, type AttentionItem } from '@/lib/dashboard';
import { runStatusMeta, stepStatusMeta } from '@/lib/runs';

const FOCUS = 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-offset-1 focus-visible:ring-offset-surface';
const ROW_LINK = `group flex min-w-0 items-start gap-3 px-4 py-3 transition-colors duration-150 hover:bg-surface-muted ${FOCUS}`;

/** A bordered section with a header row and a body without padding (lists use dividers). */
export function Panel({ title, count, actions, children, id }: { title: string; count?: number; actions?: ReactNode; children: ReactNode; id: string }) {
  return (
    <section aria-labelledby={id} className="min-w-0 overflow-hidden rounded-lg border border-line bg-surface shadow-sm">
      <div className="border-b border-line px-4 py-3">
        <SectionHeader id={id} title={title} count={count} actions={actions} />
      </div>
      {children}
    </section>
  );
}

export function ListSkeleton({ rows = 3, label }: { rows?: number; label: string }) {
  return (
    <ul role="status" aria-label={label} className="divide-y divide-line">
      {Array.from({ length: rows }, (_, i) => (
        <li key={i} className="flex items-center gap-3 px-4 py-3">
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <Skeleton className="h-3.5 w-2/3" />
            <Skeleton className="h-3 w-1/3" />
          </div>
          <Skeleton className="h-5 w-16 rounded-full" />
        </li>
      ))}
    </ul>
  );
}

/** Error body: a 404 from a new endpoint means this server does not offer it (say so); others can be retried. */
export function LoadError({ error, onRetry, what }: { error: Pick<ApiError, 'message' | 'status'>; onRetry: () => void; what: string }) {
  if (error.status === 404) {
    return (
      <div className="p-4">
        <Unavailable title={`${what} unavailable`}>This server does not provide it yet.</Unavailable>
      </div>
    );
  }
  return (
    <div className="p-4">
      <ErrorState message={error.message} onRetry={onRetry} />
    </div>
  );
}

function EmptyRow({ children }: { children: ReactNode }) {
  return <p className="px-4 py-6 text-center text-sm break-words text-fg-subtle">{children}</p>;
}

// ---- Attention -------------------------------------------------------------------------------------

export interface Metric {
  label: string;
  /** null while loading or unavailable: shown as "—", never as 0. */
  value: number | null;
  /** The source is a bounded page: a full page is shown as "N+" rather than an exact total. */
  cap?: number;
  href?: string;
  hint?: string;
}

/** A row of headline numbers from data the page already loaded. No invented values. */
export function MetricStrip({ metrics }: { metrics: Metric[] }) {
  return (
    <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
      {metrics.map((m) => {
        const shown = m.value === null ? '—' : m.cap !== undefined && m.value >= m.cap ? `${m.cap}+` : String(m.value);
        const body = (
          <>
            <dt className="text-xs font-medium text-fg-subtle">{m.label}</dt>
            <dd className="mt-1 text-2xl font-semibold tracking-tight text-fg tabular-nums">{shown}</dd>
            {m.hint && <dd className="mt-0.5 text-xs text-fg-subtle">{m.hint}</dd>}
          </>
        );
        const box = 'block rounded-card border border-line bg-surface px-4 py-3 shadow-card';
        return m.href ? (
          <div key={m.label} className="flex min-w-0">
            <Link href={m.href} className={`${box} ${FOCUS} w-full transition-colors hover:border-line-strong`}>
              {body}
            </Link>
          </div>
        ) : (
          <div key={m.label} className={`${box} min-w-0`}>
            {body}
          </div>
        );
      })}
    </dl>
  );
}

export function AttentionStrip({ items, now }: { items: AttentionItem[]; now: number }) {
  if (items.length === 0) return null;
  return (
    <section aria-labelledby="attention" className="min-w-0 overflow-hidden rounded-lg border border-warning/30 bg-warning-soft">
      <h2 id="attention" className="flex items-center gap-2 border-b border-warning/30 px-4 py-2.5 text-sm font-semibold text-warning">
        <Icon.Alert className="h-4 w-4" />
        Needs your attention <span className="font-normal">{items.length}</span>
      </h2>
      <ul className="divide-y divide-warning/20">
        {items.map(({ kind, run }) => (
          <li key={`${kind}:${run.id}`}>
            <Link href={runHref(run)} className={`group flex min-w-0 items-center gap-3 px-4 py-2.5 transition-colors duration-150 hover:bg-warning-soft ${FOCUS}`}>
              {kind === 'approval' ? (
                <StatusPill tone="warning">Approval needed</StatusPill>
              ) : (
                <StatusPill tone="danger">Failed</StatusPill>
              )}
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-fg" title={run.task}>
                  {run.task}
                </span>
                <span className="block truncate text-xs text-fg-muted">
                  {run.project_name}
                  {kind === 'approval' && run.current_step ? ` · ${run.current_step.title}` : ''}
                  {kind === 'failed' && run.error ? ` · ${run.error}` : ''}
                </span>
              </span>
              <span className="hidden shrink-0 text-xs text-fg-subtle sm:inline">{timeAgo(kind === 'failed' ? (run.finished_at ?? run.created_at) : run.created_at, now)}</span>
              <Icon.ChevronRight className="h-4 w-4 text-fg-subtle transition-transform duration-150 motion-safe:group-hover:translate-x-0.5" />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

// ---- Runs ------------------------------------------------------------------------------------------

export function ActiveRunList({ runs, now }: { runs: RunFeedItem[]; now: number }) {
  if (runs.length === 0) return <EmptyRow>No runs in progress. Start one from a project page.</EmptyRow>;
  return (
    <ul className="divide-y divide-line">
      {runs.map((run) => {
        const meta = runStatusMeta(run.status);
        const step = run.current_step;
        return (
          <li key={run.id}>
            <Link href={runHref(run)} className={ROW_LINK}>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium" title={run.task}>
                  {run.task}
                </span>
                <span className="mt-0.5 flex min-w-0 items-center gap-1.5 text-xs text-fg-subtle">
                  <span className="min-w-0 truncate">{run.project_name}</span>
                  <span aria-hidden>·</span>
                  <Identifier value={run.workflow_key} className="max-w-[12rem]" />
                </span>
                {step ? (
                  <span className="mt-1.5 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                    <span className="text-fg-subtle">{run.status === 'queued' ? 'Next step' : 'Step'}</span>
                    <span className="min-w-0 font-medium break-words text-fg-muted">{step.title}</span>
                    <span className="flex min-w-0 items-center gap-1 text-fg-subtle">
                      <Icon.Agent className="h-3.5 w-3.5" />
                      <Identifier value={step.agent_key} className="max-w-[12rem]" />
                    </span>
                    <StatusPill tone={stepStatusMeta(step.status).tone}>{stepStatusMeta(step.status).label}</StatusPill>
                  </span>
                ) : (
                  <span className="mt-1.5 block text-xs text-fg-subtle">No current step reported.</span>
                )}
              </span>
              <span className="flex shrink-0 flex-col items-end gap-1">
                <StatusPill tone={meta.tone}>{meta.label}</StatusPill>
                <span className="text-xs text-fg-subtle">
                  {run.started_at ? `started ${timeAgo(run.started_at, now)}` : `queued ${timeAgo(run.created_at, now)}`}
                </span>
              </span>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

export function RecentRunList({ runs, now }: { runs: RunFeedItem[]; now: number }) {
  if (runs.length === 0) return <EmptyRow>No runs yet. Runs started in any of your projects will appear here.</EmptyRow>;
  return (
    <ul className="divide-y divide-line">
      {runs.map((run) => {
        const meta = runStatusMeta(run.status);
        return (
          <li key={run.id}>
            <Link href={runHref(run)} className={`${ROW_LINK} items-center`}>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm" title={run.task}>
                  {run.task}
                </span>
                <span className="mt-0.5 block truncate text-xs text-fg-subtle">
                  {run.workspace_name} / {run.project_name}
                  {run.provider_simulated ? ' · simulated provider' : ''}
                </span>
              </span>
              <StatusPill tone={meta.tone}>{meta.label}</StatusPill>
              <time dateTime={run.created_at} title={new Date(run.created_at).toLocaleString()} className="hidden w-20 shrink-0 text-right text-xs text-fg-subtle sm:block">
                {timeAgo(run.created_at, now)}
              </time>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

// ---- Agents ----------------------------------------------------------------------------------------

export function AgentActivitySummary({ summary, now }: { summary: ActivitySummary; now: number }) {
  return (
    <div className="flex flex-col gap-4 p-4">
      <dl className="grid grid-cols-3 gap-2 text-center">
        {[
          ['Active steps', summary.active.length],
          [`Finished (${summary.windowDays} days)`, summary.finishedSteps],
          ['Agents with activity', `${summary.agentsWithActivity}/${summary.totalAgents}`],
        ].map(([label, value]) => (
          <div key={label as string} className="min-w-0 rounded-md bg-surface-muted px-2 py-2">
            <dd className="text-lg font-semibold tabular-nums">{value}</dd>
            <dt className="text-[11px] leading-tight break-words text-fg-subtle">{label}</dt>
          </div>
        ))}
      </dl>

      {summary.active.length > 0 ? (
        <ul aria-label="Agents working now" className="flex flex-col gap-2">
          {summary.active.map((s) => {
            const meta = stepStatusMeta(s.status);
            return (
              <li key={`${s.run_id}:${s.step_key}`}>
                <Link href={`/runs/${encodeURIComponent(s.run_id)}`} className={`flex min-w-0 items-start gap-2 rounded-md px-2 py-1.5 transition-colors duration-150 hover:bg-surface-muted ${FOCUS}`}>
                  <Icon.Agent className="mt-0.5 h-4 w-4 text-fg-subtle" />
                  <span className="min-w-0 flex-1">
                    <Identifier value={s.agent_key} className="text-fg" />
                    {/* Line 1: step title and time (time never truncates). Line 2: the project, truncated alone. */}
                    <span className="flex min-w-0 items-center gap-1 text-xs text-fg-muted">
                      <span className="min-w-0 truncate" title={s.step_title}>
                        {s.step_title}
                      </span>
                      {s.since && <span className="shrink-0 whitespace-nowrap text-fg-subtle">· {timeAgo(s.since, now)}</span>}
                    </span>
                    <span className="block truncate text-xs text-fg-subtle" title={s.project_name}>
                      {s.project_name}
                    </span>
                  </span>
                  <StatusPill tone={meta.tone}>{meta.label}</StatusPill>
                </Link>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="text-sm text-fg-subtle">No agent is working on a workflow step right now.</p>
      )}

      {summary.totals.length > 0 && (
        <div>
          <p className="mb-1.5 text-xs font-medium text-fg-subtle">Finished steps, last {summary.windowDays} days</p>
          <ul className="flex flex-wrap gap-1.5">
            {summary.totals.map((t) => (
              <li key={t.status}>
                <StatusPill tone={stepStatusMeta(t.status as StepStatus).tone}>
                  {stepStatusMeta(t.status as StepStatus).label} {t.count}
                </StatusPill>
              </li>
            ))}
          </ul>
        </div>
      )}

      <p className="text-xs break-words text-fg-subtle">
        From workflow runs only. Agents that work inside repository-analysis or engineering jobs are not tracked per agent
        {summary.agentsWithoutActivity > 0 ? `; ${summary.agentsWithoutActivity} agents have no workflow-run activity recorded in this window` : ''}.
      </p>
      <Link href="/agents" className={`inline-flex items-center gap-1 self-start rounded text-sm text-accent hover:underline ${FOCUS}`}>
        All agents <Icon.ArrowRight className="h-3.5 w-3.5" />
      </Link>
    </div>
  );
}

// ---- Workspaces ------------------------------------------------------------------------------------

export function WorkspaceSummary({ workspaces }: { workspaces: Workspace[] }) {
  const totals = workspaceTotals(workspaces);
  if (workspaces.length === 0) return <EmptyRow>No workspaces yet. Create one to start organizing projects.</EmptyRow>;
  return (
    <>
      <p className="border-b border-line px-4 py-2 text-xs text-fg-subtle">
        {totals.workspaces} workspace{totals.workspaces === 1 ? '' : 's'} · {totals.projects} project{totals.projects === 1 ? '' : 's'}
        {totals.unknownCounts > 0 ? ` (+ ${totals.unknownCounts} workspace${totals.unknownCounts === 1 ? '' : 's'} without a count)` : ''}
      </p>
      <ul className="divide-y divide-line">
        {workspaces.map((ws) => (
          <li key={ws.id}>
            <Link href={`/workspaces/${ws.id}`} className={`${ROW_LINK} items-center`}>
              <Icon.Folder className="h-4 w-4 text-fg-subtle" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium" title={ws.name}>
                  {ws.name}
                </span>
                {ws.description && <span className="block truncate text-xs text-fg-subtle">{ws.description}</span>}
              </span>
              <span className="shrink-0 text-xs text-fg-subtle tabular-nums">
                {ws.project_count === null ? '—' : `${ws.project_count} project${ws.project_count === 1 ? '' : 's'}`}
              </span>
              <RoleBadge role={ws.role} />
            </Link>
          </li>
        ))}
      </ul>
    </>
  );
}

// ---- Platform --------------------------------------------------------------------------------------

export function PlatformSummary({ p }: { p: Platform }) {
  return (
    <div className="flex flex-col gap-3 p-4">
      <KeyValue
        items={[
          {
            label: 'AI provider',
            value: (
              <span className="flex flex-wrap items-center gap-1.5">
                <Identifier value={p.llm_provider} wrap />
                {p.llm_simulated ? <StatusPill tone="warning">Simulated, no real AI</StatusPill> : <StatusPill tone="success">Live</StatusPill>}
              </span>
            ),
          },
          ...(p.llm_model ? [{ label: 'Model', value: <Identifier value={p.llm_model} wrap /> }] : []),
          {
            label: 'Decisions',
            value: (
              <span className="flex flex-wrap items-center gap-1.5">
                <Identifier value={p.decision_engine} wrap />
                {p.decision_simulated ? <StatusPill tone="warning">Mock</StatusPill> : <StatusPill tone="neutral">Rules</StatusPill>}
              </span>
            ),
          },
          {
            label: 'Code execution',
            value: p.executes_code ? <StatusPill tone="danger">Executes code</StatusPill> : <StatusPill tone="neutral">No code executed</StatusPill>,
          },
        ]}
      />
      {p.llm_fallback_reason && <p className="text-xs break-words text-warning">Mock in use: {p.llm_fallback_reason}</p>}
      <p className="text-xs break-words text-fg-subtle">{p.execution_note}</p>
    </div>
  );
}

// ---- Quick actions ---------------------------------------------------------------------------------

export function QuickActions({ onNewWorkspace, creating }: { onNewWorkspace: () => void; creating: boolean }) {
  const link = `inline-flex h-9 items-center gap-1.5 rounded-md border border-line-strong bg-surface px-3 text-sm font-medium text-fg transition-colors duration-150 hover:bg-surface-muted motion-safe:active:scale-[0.98] ${FOCUS}`;
  return (
    <>
      <Button variant="secondary" aria-expanded={creating} aria-controls="new-workspace" onClick={onNewWorkspace}>
        <Icon.Plus className="h-4 w-4" /> New workspace
      </Button>
      <Link href="/builder" className={link}>
        <Icon.Builder className="h-4 w-4" /> New app
      </Link>
      <Link href="/workflows" className={link}>
        <Icon.Workflow className="h-4 w-4" /> Browse workflows
      </Link>
    </>
  );
}
