'use client';

import Link from 'next/link';
import type { ReactNode } from 'react';

import { Icon, type IconName } from '@/components/icons';
import { Button, ErrorState, Identifier, Skeleton, StatusPill, formatDate } from '@/components/ui';
import type { RunFeedItem, Workflow, WorkflowStep } from '@/lib/api';
import { formatDuration, runStatusMeta, stepStatusMeta } from '@/lib/runs';
import { FEED_FILTERS, type FeedFilter, stepMarkers, workflowStats, workflowSummary, type StepMarker } from '@/lib/workflows';

const MARKER_ICON: Record<StepMarker['key'], IconName> = { gate: 'Pause', retry: 'Refresh', continue: 'ArrowRight', fail: 'XCircle' };
const MARKER_CLASS: Record<StepMarker['key'], string> = {
  gate: 'text-amber-800 bg-amber-50 ring-amber-200 dark:text-amber-300 dark:bg-amber-950 dark:ring-amber-900',
  retry: 'text-zinc-700 bg-zinc-100 ring-zinc-200 dark:text-zinc-300 dark:bg-zinc-800 dark:ring-zinc-700',
  continue: 'text-zinc-700 bg-zinc-100 ring-zinc-200 dark:text-zinc-300 dark:bg-zinc-800 dark:ring-zinc-700',
  fail: 'text-zinc-500 bg-white ring-zinc-200 dark:text-zinc-400 dark:bg-zinc-900 dark:ring-zinc-800',
};

function IconFor({ name, className = 'h-3.5 w-3.5' }: { name: IconName; className?: string }) {
  const C = Icon[name];
  return <C className={className} />;
}

export function MarkerChip({ marker }: { marker: StepMarker }) {
  return (
    <span
      title={marker.description}
      className={`inline-flex max-w-full items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${MARKER_CLASS[marker.key]}`}
    >
      <IconFor name={MARKER_ICON[marker.key]} className="h-3 w-3 shrink-0" />
      <span className="min-w-0 truncate">{marker.label}</span>
      <span className="sr-only">: {marker.description}</span>
    </span>
  );
}

// ---- overview ------------------------------------------------------------------------------------

/** A workflow definition card: what it does and its steps in order, with gates marked. */
export function WorkflowCard({ workflow }: { workflow: Workflow }) {
  const stats = workflowStats(workflow);
  return (
    <li className="flex min-w-0 flex-col rounded-lg border border-zinc-200 bg-white p-4 shadow-sm motion-safe:transition-colors motion-safe:duration-150 hover:border-zinc-300 dark:border-zinc-800 dark:bg-zinc-900 dark:hover:border-zinc-700">
      <div className="flex min-w-0 items-start gap-2">
        <IconFor name="Workflow" className="mt-0.5 h-4 w-4 shrink-0 text-zinc-400" />
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-semibold break-words">
            <Link
              href={`/workflows/${encodeURIComponent(workflow.key)}`}
              className="rounded hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
            >
              {workflow.name}
            </Link>
          </h3>
          <Identifier value={workflow.key} />
        </div>
        <span className="shrink-0 text-xs text-zinc-500">v{workflow.version}</span>
      </div>
      <p className="mt-2 text-sm break-words text-zinc-600 dark:text-zinc-400">{workflow.description}</p>
      <ol aria-label={`${workflow.name} steps, in order`} className="mt-3 flex min-w-0 flex-wrap items-center gap-x-1 gap-y-1 text-xs">
        {workflow.steps.map((s, i) => (
          <li key={s.key} className="flex min-w-0 max-w-full items-center gap-1">
            {i > 0 && <IconFor name="ChevronRight" className="h-3 w-3 shrink-0 text-zinc-400" />}
            <span className="min-w-0 truncate text-zinc-700 dark:text-zinc-300" title={s.title}>
              {s.title}
            </span>
            {s.requires_approval && (
              <span title="Approval gate" className="shrink-0 text-amber-600 dark:text-amber-400">
                <IconFor name="Pause" className="h-3 w-3" />
                <span className="sr-only"> (approval gate)</span>
              </span>
            )}
          </li>
        ))}
      </ol>
      <p className="mt-auto pt-3 text-xs text-zinc-500">
        {workflowSummary(workflow)}
        {stats.retrying > 0 && ` · ${stats.retrying} with retries`}
        {stats.continueOnError > 0 && ` · ${stats.continueOnError} continue on error`}
      </p>
    </li>
  );
}

export function WorkflowGrid({ workflows }: { workflows: Workflow[] }) {
  return (
    <ul className="grid grid-cols-[repeat(auto-fill,minmax(16rem,1fr))] gap-3">
      {workflows.map((w) => (
        <WorkflowCard key={w.key} workflow={w} />
      ))}
    </ul>
  );
}

export function WorkflowGridSkeleton() {
  return (
    <div role="status" aria-label="Loading workflows" className="grid grid-cols-[repeat(auto-fill,minmax(16rem,1fr))] gap-3">
      {[0, 1, 2].map((i) => (
        <div key={i} className="flex flex-col gap-2 rounded-lg border border-zinc-200 p-4 dark:border-zinc-800">
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-3 w-1/3" />
          <Skeleton className="h-3 w-full" />
          <Skeleton className="h-3 w-4/5" />
        </div>
      ))}
    </div>
  );
}

// ---- pipeline (definition detail) -----------------------------------------------------------------

/**
 * The definition as what it is: a sequence. Each step starts after the previous one finishes; there are no
 * parallel branches or dependency edges in ForgeOS workflows, so none are drawn.
 */
export function WorkflowPipeline({ workflow, agentNames }: { workflow: Workflow; agentNames: Record<string, string> }) {
  return (
    <ol aria-label="Steps, in execution order" className="flex flex-col">
      {workflow.steps.map((step, i) => (
        <PipelineStep key={step.key} step={step} index={i} last={i === workflow.steps.length - 1} agentName={agentNames[step.agent_key]} />
      ))}
    </ol>
  );
}

function PipelineStep({ step, index, last, agentName }: { step: WorkflowStep; index: number; last: boolean; agentName?: string }) {
  const markers = stepMarkers(step);
  return (
    <li className="relative flex min-w-0 gap-3 pb-4 last:pb-0">
      {!last && <span aria-hidden className="absolute top-7 bottom-0 left-3 w-px bg-zinc-200 dark:bg-zinc-800" />}
      <span
        aria-hidden
        className="relative z-10 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-zinc-300 bg-white text-xs font-semibold text-zinc-600 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-300"
      >
        {index + 1}
      </span>
      <div className="min-w-0 flex-1 rounded-lg border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
        <div className="flex min-w-0 flex-wrap items-start justify-between gap-x-3 gap-y-1">
          <div className="min-w-0">
            <h3 className="text-sm font-semibold break-words">
              <span className="sr-only">Step {index + 1}: </span>
              {step.title}
            </h3>
            <Identifier value={step.key} />
          </div>
        </div>
        <p className="mt-2 flex min-w-0 flex-wrap items-center gap-x-1.5 text-xs text-zinc-600 dark:text-zinc-400">
          <IconFor name="Agent" className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
          <span>Agent</span>
          <Link
            href={`/agents/${encodeURIComponent(step.agent_key)}`}
            className="min-w-0 max-w-full truncate font-medium text-zinc-800 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:text-zinc-200"
            title={step.agent_key}
          >
            {agentName ?? step.agent_key}
          </Link>
          {agentName && <Identifier value={step.agent_key} className="inline-block max-w-full" />}
        </p>
        <ul className="mt-2 flex min-w-0 flex-wrap gap-1.5" aria-label="Step behaviour">
          {markers.map((m) => (
            <li key={m.key} className="min-w-0 max-w-full">
              <MarkerChip marker={m} />
            </li>
          ))}
        </ul>
      </div>
    </li>
  );
}

// ---- run feed --------------------------------------------------------------------------------------

export function FeedFilterBar({ value, onChange }: { value: FeedFilter; onChange: (f: FeedFilter) => void }) {
  return (
    <div role="group" aria-label="Filter runs by status" className="flex min-w-0 flex-wrap gap-1.5">
      {FEED_FILTERS.map((f) => {
        const active = f.key === value;
        return (
          <button
            key={f.key}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(f.key)}
            className={`rounded-full px-2.5 py-1 text-xs font-medium ring-1 ring-inset motion-safe:transition-colors motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 ${
              active
                ? 'bg-indigo-600 text-white ring-indigo-600 dark:bg-indigo-500 dark:ring-indigo-500'
                : 'bg-white text-zinc-700 ring-zinc-200 hover:bg-zinc-50 dark:bg-zinc-900 dark:text-zinc-300 dark:ring-zinc-700 dark:hover:bg-zinc-800'
            }`}
          >
            {f.label}
          </button>
        );
      })}
    </div>
  );
}

/** One run in the cross-project feed: task, where it runs, the live step and agent (from the API), status. */
export function FeedRow({ run, workflowName, agentNames }: { run: RunFeedItem; workflowName?: string; agentNames: Record<string, string> }) {
  const status = runStatusMeta(run.status);
  const step = run.current_step;
  return (
    <li>
      <Link
        href={`/runs/${encodeURIComponent(run.id)}`}
        className="flex min-w-0 items-start gap-3 px-3 py-3 motion-safe:transition-colors motion-safe:duration-150 hover:bg-zinc-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-indigo-500 dark:hover:bg-zinc-800/50"
      >
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium" title={run.task}>
            {run.task}
          </p>
          <p className="mt-0.5 truncate text-xs text-zinc-500" title={`${workflowName ?? run.workflow_key} · ${run.workspace_name} / ${run.project_name}`}>
            {workflowName ?? run.workflow_key} · {run.workspace_name} / {run.project_name}
          </p>
          {step && (
            <p className="mt-1 flex min-w-0 items-center gap-1 text-xs text-zinc-600 dark:text-zinc-400">
              <IconFor name="Agent" className="h-3 w-3 shrink-0 text-zinc-400" />
              <span className="min-w-0 truncate" title={`${step.title} — ${step.agent_key}`}>
                {step.title} · {agentNames[step.agent_key] ?? step.agent_key}
              </span>
              <span className="shrink-0 text-zinc-400">({stepStatusMeta(step.status).label.toLowerCase()})</span>
            </p>
          )}
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          <StatusPill tone={status.tone}>{status.label}</StatusPill>
          <span className="text-xs whitespace-nowrap text-zinc-500">
            <time dateTime={run.created_at}>{formatDate(run.created_at)}</time>
          </span>
          {run.finished_at && <span className="text-xs text-zinc-400">{formatDuration(run.started_at, run.finished_at)}</span>}
        </div>
      </Link>
    </li>
  );
}

export function RunFeed({
  runs,
  workflowNames,
  agentNames,
  empty,
  hasMore = false,
  loadingOlder = false,
  olderError,
  onLoadOlder,
}: {
  runs: RunFeedItem[];
  workflowNames: Record<string, string>;
  agentNames: Record<string, string>;
  empty: ReactNode;
  hasMore?: boolean;
  loadingOlder?: boolean;
  olderError?: string;
  onLoadOlder?: () => void;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-3">
      {runs.length === 0 ? (
        empty
      ) : (
        <ul className="divide-y divide-zinc-200 overflow-hidden rounded-lg border border-zinc-200 bg-white dark:divide-zinc-800 dark:border-zinc-800 dark:bg-zinc-900">
          {runs.map((r) => (
            <FeedRow key={r.id} run={r} workflowName={workflowNames[r.workflow_key]} agentNames={agentNames} />
          ))}
        </ul>
      )}
      {olderError && <ErrorState message={olderError} onRetry={onLoadOlder} />}
      {hasMore && onLoadOlder && !olderError && (
        <div>
          <Button variant="secondary" pending={loadingOlder} onClick={onLoadOlder}>
            Load older runs
          </Button>
        </div>
      )}
    </div>
  );
}

export function RunFeedSkeleton() {
  return (
    <div role="status" aria-label="Loading runs" className="divide-y divide-zinc-200 rounded-lg border border-zinc-200 dark:divide-zinc-800 dark:border-zinc-800">
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="flex items-center gap-3 px-3 py-3">
          <div className="flex flex-1 flex-col gap-1.5">
            <Skeleton className="h-3.5 w-2/3" />
            <Skeleton className="h-3 w-1/3" />
          </div>
          <Skeleton className="h-5 w-20 rounded-full" />
        </div>
      ))}
    </div>
  );
}
