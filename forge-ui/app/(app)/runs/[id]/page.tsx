'use client';

import { useParams, useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';

import { Breadcrumbs, ErrorState, LoadingState } from '@/components/ui';
import { useCatalog } from '@/features/catalog/components';
import { projectsApi } from '@/features/projects/api';
import { RunView } from '@/features/runs/RunView';
import { runsApi } from '@/features/runs/api';
import { useRunEvents } from '@/features/runs/useRunEvents';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { actionErrorMessage } from '@/lib/api';
import { runPollInterval } from '@/lib/runs';
import { findWorkflow } from '@/lib/workflows';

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
      <div className="flex min-w-0 flex-col gap-4">
        <Breadcrumbs items={[{ label: 'Workflows', href: '/workflows' }, { label: 'Run' }]} />
        <ErrorState message={run.error.status === 404 ? 'Run not found.' : run.error.message} onRetry={run.error.status === 404 ? undefined : run.reload} />
      </div>
    );
  }

  const { run: r, project } = run.data;
  const agentNames = Object.fromEntries((catalog.data?.agents ?? []).map((a) => [a.key, a.name]));
  const workflow = catalog.data ? findWorkflow(catalog.data.workflows, r.workflow_key) : undefined;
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
    <RunView
      run={r}
      project={project}
      workflow={workflow}
      agentNames={agentNames}
      polling={polling}
      refreshError={run.refreshError?.message}
      actionError={actionError}
      pending={pending}
      events={{ events: events.events, loading: events.loading, error: events.error, truncated: events.truncated, onRetry: () => void events.fetchNew() }}
      titleRef={titleRef}
      onCancel={cancel}
      onRunAgain={runAgain}
      afterAction={afterAction}
    />
  );
}
