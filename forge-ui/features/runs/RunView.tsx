'use client';

import Link from 'next/link';
import type { Ref } from 'react';

import { Badge, Breadcrumbs, Button, Card, ErrorState, Identifier, KeyValue, StatusPill, formatDate } from '@/components/ui';
import type { RunDetail, RunEvent, Workflow } from '@/lib/api';
import { canActOnRuns, canCancel, formatDuration, isTerminal, runStatusMeta, stepProgressText } from '@/lib/runs';
import { crumbLabel } from '@/lib/workflows';

import {
  ApprovalHistory,
  ApprovalPanel,
  EventLog,
  RetryHistoryNote,
  RetryRunButton,
  RunStatusAnnouncer,
  RunTimeline,
  RunTitle,
  SimulatedBadge,
} from './components';

export interface RunViewProps {
  run: RunDetail;
  project: { id: string; name: string; status: string };
  /** The workflow definition, when it is still registered (adds on_error and retry limits to the timeline). */
  workflow?: Workflow;
  agentNames: Record<string, string>;
  polling: boolean;
  refreshError?: string;
  actionError?: string;
  pending: boolean;
  events: { events?: RunEvent[]; loading: boolean; error?: string; truncated: boolean; onRetry: () => void };
  titleRef?: Ref<HTMLHeadingElement>;
  onCancel: () => void;
  onRunAgain: () => void;
  /** Called after approve/reject/retry succeeded (refresh and move focus). */
  afterAction: () => void;
}

/**
 * The run page body. Pure presentation: data loading, polling and mutations live in the route.
 *
 * Overflow rules (the 375 px bug): every grid/flex child that holds text is `min-w-0`, and long unbroken tokens
 * (ids, URLs, provider errors, event messages) wrap anywhere instead of widening the page.
 */
export function RunView({
  run: r,
  project,
  workflow,
  agentNames,
  polling,
  refreshError,
  actionError,
  pending,
  events,
  titleRef,
  onCancel,
  onRunAgain,
  afterAction,
}: RunViewProps) {
  const canAct = canActOnRuns(r.role);
  const archived = project.status === 'archived';
  const workflowName = workflow?.name ?? r.workflow_key;
  const status = runStatusMeta(r.status);

  return (
    <div className="flex min-w-0 flex-col gap-6 break-words">
      <div className="min-w-0">
        <Breadcrumbs
          items={[
            { label: 'Workflows', href: '/workflows' },
            { label: crumbLabel(workflowName), href: `/workflows/${encodeURIComponent(r.workflow_key)}` },
            { label: `Run ${r.id.slice(0, 8)}` },
          ]}
        />
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
          <RunTitle ref={titleRef}>{workflowName}</RunTitle>
          <StatusPill tone={status.tone}>{status.label}</StatusPill>
          <RunStatusAnnouncer status={r.status} />
          <SimulatedBadge simulated={r.provider_simulated} />
          {polling && <span className="text-xs text-zinc-500">Live · refreshing</span>}
        </div>
        <p className="mt-3 max-w-3xl text-sm whitespace-pre-wrap wrap-anywhere">{r.task}</p>
        <KeyValue
          className="mt-4 max-w-2xl text-xs sm:text-sm"
          items={[
            {
              label: 'Project',
              value: (
                <Link href={`/projects/${encodeURIComponent(project.id)}`} className="wrap-anywhere hover:underline" title={project.name}>
                  {project.name}
                </Link>
              ),
            },
            { label: 'Started', value: <time dateTime={r.created_at}>{formatDate(r.created_at)}</time> },
            { label: 'Duration', value: formatDuration(r.started_at, r.finished_at) },
            { label: 'Progress', value: stepProgressText(r.steps) },
            { label: 'Provider', value: <code className="wrap-anywhere">{r.provider}</code> },
            { label: 'Run ID', value: <Identifier value={r.id} wrap /> },
          ]}
        />
        <RetryHistoryNote run={r} />
      </div>

      <div className="flex min-w-0 flex-col gap-3 empty:hidden wrap-anywhere">
        {r.error && <ErrorState message={r.error} />}
        {actionError && <ErrorState message={actionError} />}
        {refreshError && (
          <p role="status" className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:bg-amber-950 dark:text-amber-200">
            Live update failed ({refreshError}). Showing the last loaded state; retrying.
          </p>
        )}
        {r.cancel_requested && !isTerminal(r.status) && (
          <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:bg-amber-950 dark:text-amber-200">
            Cancellation requested — the run stops after the current step.
          </p>
        )}
      </div>

      <div className="grid min-w-0 gap-6 lg:grid-cols-3">
        <div className="flex min-w-0 flex-col gap-6 lg:col-span-2">
          {/* Keyed by the awaiting step so a comment typed for one approval never carries over to the next. */}
          <ApprovalPanel key={r.steps.find((s) => s.status === 'awaiting_approval')?.id ?? 'none'} run={r} onDecided={afterAction} projectArchived={archived} />
          <Card title="Execution timeline" actions={<span className="text-xs text-zinc-500">{stepProgressText(r.steps)}</span>} className="min-w-0">
            {!workflow && (
              <p className="mb-3 text-xs text-zinc-500">
                The <code className="wrap-anywhere">{r.workflow_key}</code> definition is no longer registered, so retry limits and on-error
                settings are not shown.
              </p>
            )}
            <RunTimeline run={r} agentNames={agentNames} workflow={workflow} />
          </Card>
          <div className="min-w-0">
            <EventLog events={events.events} loading={events.loading} error={events.error} truncated={events.truncated} onRetry={events.onRetry} />
          </div>
        </div>
        <div className="flex min-w-0 flex-col gap-6">
          {canAct && (
            <Card title="Actions">
              <div className="flex flex-col gap-2">
                {canCancel(r) && (
                  <Button variant="secondary" pending={pending} onClick={onCancel}>
                    Cancel run
                  </Button>
                )}
                <RetryRunButton run={r} onRetried={afterAction} projectArchived={archived} />
                {isTerminal(r.status) && !archived && (
                  <Button variant={r.status === 'failed' ? 'secondary' : undefined} pending={pending} onClick={onRunAgain}>
                    Run again
                  </Button>
                )}
                {archived ? (
                  <p className="text-xs text-zinc-500">This project is archived: runs cannot be started, retried or resumed.</p>
                ) : (
                  <p className="text-xs text-zinc-500">“Run again” starts a new run with the same workflow and task.</p>
                )}
              </div>
            </Card>
          )}
          {r.decision && (
            <Card title="Task classification">
              <KeyValue
                items={[
                  { label: 'Type', value: r.decision.task_type },
                  { label: 'Complexity', value: r.decision.complexity },
                  {
                    label: 'Risk',
                    value: <Badge tone={r.decision.risk === 'high' ? 'red' : r.decision.risk === 'medium' ? 'amber' : 'green'}>{r.decision.risk}</Badge>,
                  },
                  { label: 'Engine', value: <code className="wrap-anywhere">{r.decision.source}</code> },
                ]}
              />
              <p className="mt-3 text-xs text-zinc-500">{r.decision.rationale}</p>
              <p className="mt-2 text-xs text-zinc-500">Advisory only — it never skips approval or security checks.</p>
            </Card>
          )}
          <ApprovalHistory run={r} />
        </div>
      </div>
    </div>
  );
}
