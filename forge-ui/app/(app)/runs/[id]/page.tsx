'use client';

import { useParams, useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';

import { Badge, Breadcrumbs, Button, Card, ErrorState, LoadingState, formatDate } from '@/components/ui';
import { useCatalog } from '@/features/catalog/components';
import { projectsApi } from '@/features/projects/api';
import { runsApi } from '@/features/runs/api';
import { useRunEvents } from '@/features/runs/useRunEvents';
import {
  ApprovalHistory,
  ApprovalPanel,
  EventLog,
  RetryHistoryNote,
  RetryRunButton,
  RunStatusAnnouncer,
  RunStatusBadge,
  RunTimeline,
  RunTitle,
  SimulatedBadge,
} from '@/features/runs/components';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { actionErrorMessage } from '@/lib/api';
import { canActOnRuns, canCancel, formatDuration, isTerminal, runPollInterval } from '@/lib/runs';

export default function RunPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const run = useApiData(async (signal) => {
    const r = await runsApi.get(id, signal);
    const project = await projectsApi.get(r.project_id, signal);
    return { run: r, project };
  }, [id]);
  const events = useRunEvents(id);
  const catalog = useCatalog();
  const [actionError, setActionError] = useState<string>();
  const { pending, run: mutate } = useMutation();
  const titleRef = useRef<HTMLHeadingElement>(null);

  const status = run.status === 'ready' ? run.data.run.status : undefined;
  // Null once the run is finished or the load failed (a 401 also hands off to the login redirect).
  const pollMs = runPollInterval(run.status === 'ready' ? run.data.run : undefined);
  const polling = pollMs !== null;
  useInterval(
    () => {
      run.reload();
      void events.fetchNew();
    },
    pollMs ?? 0,
    polling,
  );
  // Pick up the events written by a status change (e.g. "Run completed") even after polling stops.
  const { fetchNew } = events;
  useEffect(() => {
    if (status) void fetchNew();
  }, [status, fetchNew]);

  if (run.status === 'loading') return <LoadingState />;
  if (run.status === 'error') {
    return (
      <div className="flex flex-col gap-4">
        <Breadcrumbs items={[{ label: 'Dashboard', href: '/dashboard' }, { label: 'Run' }]} />
        <ErrorState message={run.error.status === 404 ? 'Run not found.' : run.error.message} onRetry={run.error.status === 404 ? undefined : run.reload} />
      </div>
    );
  }

  const { run: r, project } = run.data;
  const canAct = canActOnRuns(r.role);
  const archived = project.status === 'archived';
  const agentNames = Object.fromEntries((catalog.data?.agents ?? []).map((a) => [a.key, a.name]));
  const workflowName = catalog.data?.workflows.find((w) => w.key === r.workflow_key)?.name ?? r.workflow_key;
  const refresh = () => {
    run.reload();
    void events.fetchNew();
  };
  /** After a successful action the button that was used usually disappears: move focus to the heading. */
  const afterAction = () => {
    refresh();
    titleRef.current?.focus();
  };

  async function cancel() {
    if (!window.confirm('Cancel this run? A step already in progress will finish, then the run stops.')) return;
    setActionError(undefined);
    const result = await mutate(() => runsApi.cancel(r.id));
    if (result.ok) afterAction();
    else setActionError(actionErrorMessage(result.error));
  }

  async function runAgain() {
    setActionError(undefined);
    const result = await mutate(() => runsApi.start(r.project_id, { workflow_key: r.workflow_key, task: r.task }));
    if (result.ok) router.push(`/runs/${result.data.id}`);
    else setActionError(actionErrorMessage(result.error));
  }

  return (
    <div className="flex flex-col gap-6">
      <div>
        <Breadcrumbs
          items={[
            { label: 'Dashboard', href: '/dashboard' },
            { label: project.name, href: `/projects/${project.id}` },
            { label: `Run ${r.id.slice(0, 8)}` },
          ]}
        />
        <div className="flex flex-wrap items-center gap-3">
          <RunTitle ref={titleRef}>{workflowName}</RunTitle>
          <RunStatusBadge status={r.status} />
          <RunStatusAnnouncer status={r.status} />
          <SimulatedBadge simulated={r.provider_simulated} />
          {polling && <span className="text-xs text-zinc-500">Live · refreshing</span>}
        </div>
        <p className="mt-2 max-w-3xl whitespace-pre-wrap text-sm">{r.task}</p>
        <p className="mt-2 text-xs text-zinc-500">
          Started {formatDate(r.created_at)} · Duration {formatDuration(r.started_at, r.finished_at)} · Provider <code>{r.provider}</code>
        </p>
        <RetryHistoryNote run={r} />
      </div>

      {r.error && <ErrorState message={r.error} />}
      {actionError && <ErrorState message={actionError} />}
      {run.refreshError && (
        <p role="status" className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:bg-amber-950 dark:text-amber-200">
          Live update failed ({run.refreshError.message}). Showing the last loaded state; retrying.
        </p>
      )}
      {r.cancel_requested && !isTerminal(r.status) && (
        <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:bg-amber-950 dark:text-amber-200">
          Cancellation requested — the run stops after the current step.
        </p>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="flex flex-col gap-6 lg:col-span-2">
          {/* Keyed by the awaiting step so a comment typed for one approval never carries over to the next. */}
          <ApprovalPanel key={r.steps.find((s) => s.status === 'awaiting_approval')?.id ?? 'none'} run={r} onDecided={afterAction} projectArchived={archived} />
          <Card title="Execution timeline">
            <RunTimeline run={r} agentNames={agentNames} />
          </Card>
          <EventLog
            events={events.events}
            loading={events.loading}
            error={events.error}
            truncated={events.truncated}
            onRetry={() => void events.fetchNew()}
          />
        </div>
        <div className="flex flex-col gap-6">
          {canAct && (
            <Card title="Actions">
              <div className="flex flex-col gap-2">
                {canCancel(r) && (
                  <Button variant="secondary" pending={pending} onClick={cancel}>
                    Cancel run
                  </Button>
                )}
                <RetryRunButton run={r} onRetried={afterAction} projectArchived={archived} />
                {isTerminal(r.status) && !archived && (
                  <Button variant={r.status === 'failed' ? 'secondary' : undefined} pending={pending} onClick={runAgain}>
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
              <dl className="grid grid-cols-2 gap-2 text-sm">
                <dt className="text-zinc-500">Type</dt>
                <dd>{r.decision.task_type}</dd>
                <dt className="text-zinc-500">Complexity</dt>
                <dd>{r.decision.complexity}</dd>
                <dt className="text-zinc-500">Risk</dt>
                <dd>
                  <Badge tone={r.decision.risk === 'high' ? 'red' : r.decision.risk === 'medium' ? 'amber' : 'green'}>{r.decision.risk}</Badge>
                </dd>
                <dt className="text-zinc-500">Engine</dt>
                <dd>
                  <code>{r.decision.source}</code>
                </dd>
              </dl>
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
