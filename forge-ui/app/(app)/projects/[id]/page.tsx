'use client';

import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';

import { Breadcrumbs, Button, Card, ErrorState, LoadingState, RoleBadge, formatDate } from '@/components/ui';
import { useCatalog } from '@/features/catalog/components';
import { ProjectRepositoryCard } from '@/features/github/components';
import { EngineeringTasksCard } from '@/features/engineering/components';
import { ProjectIntelligenceCard } from '@/features/intelligence/components';
import { projectsApi } from '@/features/projects/api';
import { DeleteProjectPanel, ProjectSettingsForm, StatusBadge } from '@/features/projects/components';
import { runsApi } from '@/features/runs/api';
import { RunList, StartRunForm } from '@/features/runs/components';
import { useOlderRuns } from '@/features/runs/useOlderRuns';
import { workspacesApi } from '@/features/workspaces/api';
import { useApiData } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { runListPollInterval } from '@/lib/runs';

export default function ProjectPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const project = useApiData(async (signal) => {
    const p = await projectsApi.get(id, signal);
    const ws = await workspacesApi.get(p.workspace_id, signal);
    return { project: p, workspace: ws };
  }, [id]);
  const runs = useApiData((signal) => runsApi.list(id, signal), [id]);
  const catalog = useCatalog();
  // Keep the history fresh while any run can still change; stops when all are finished or the load
  // fails (a 401 also hands off to the login redirect).
  const runsPollMs = runListPollInterval(runs.status === 'ready' ? runs.data : undefined);
  useInterval(runs.reload, runsPollMs ?? 0, runsPollMs !== null);
  const history = useOlderRuns(id, runs.status === 'ready' ? runs.data : undefined);

  if (project.status === 'loading') return <LoadingState />;
  if (project.status === 'error') {
    return (
      <div className="flex flex-col gap-4">
        <Breadcrumbs items={[{ label: 'Dashboard', href: '/dashboard' }, { label: 'Project' }]} />
        <ErrorState message={project.error.status === 404 ? 'Project not found.' : project.error.message} onRetry={project.error.status === 404 ? undefined : project.reload} />
      </div>
    );
  }

  const { project: p, workspace: ws } = project.data;
  const canEdit = p.role === 'owner' || p.role === 'editor';

  return (
    <div className="flex flex-col gap-6">
      <div>
        <Breadcrumbs items={[{ label: 'Dashboard', href: '/dashboard' }, { label: ws.name, href: `/workspaces/${ws.id}` }, { label: p.name }]} />
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">{p.name}</h1>
          <StatusBadge status={p.status} />
          <RoleBadge role={p.role} />
        </div>
        {p.description && <p className="mt-1 max-w-3xl whitespace-pre-line text-sm text-zinc-500">{p.description}</p>}
        <p className="mt-2 text-xs text-zinc-500">
          Created {formatDate(p.created_at)} · Updated {formatDate(p.updated_at)}
        </p>
        <Link href={`/builder/${p.id}`} className="mt-2 inline-block text-sm text-indigo-600 hover:underline">
          Open in App builder
        </Link>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="flex flex-col gap-6 lg:col-span-2">
          <ProjectRepositoryCard projectId={p.id} workspaceId={ws.id} role={p.role} projectStatus={p.status} />
          <ProjectIntelligenceCard projectId={p.id} role={p.role} projectStatus={p.status} />
          <EngineeringTasksCard projectId={p.id} role={p.role} projectStatus={p.status} />
          {canEdit && p.status === 'active' && (
            <Card title="Start a workflow" actions={<Link href="/agents" className="text-xs text-indigo-600 hover:underline">View workflows</Link>}>
              {catalog.status === 'loading' && <LoadingState />}
              {catalog.status === 'error' && <ErrorState message={catalog.error.message} onRetry={catalog.reload} />}
              {catalog.status === 'ready' && (
                <StartRunForm projectId={p.id} workflows={catalog.data.workflows} onStarted={(r) => router.push(`/runs/${r.id}`)} />
              )}
            </Card>
          )}
          <Card title="Run history" actions={<Button variant="ghost" onClick={runs.reload}>Refresh</Button>}>
            {runs.status === 'loading' && <LoadingState />}
            {runs.status === 'error' && <ErrorState message={runs.error.message} onRetry={runs.reload} />}
            {runs.status === 'ready' && runs.refreshError && (
              <p role="status" className="mb-2 text-xs text-amber-700 dark:text-amber-300">
                Refresh failed ({runs.refreshError.message}); showing the last loaded list.
              </p>
            )}
            {history.runs && (
              <RunList
                runs={history.runs}
                hasMore={history.hasMore}
                loadingOlder={history.pending}
                olderError={history.error}
                onLoadOlder={() => void history.loadOlder()}
              />
            )}
          </Card>
          {canEdit && <ProjectSettingsForm project={p} onSaved={project.reload} />}
        </div>
        <div className="flex flex-col gap-6">
          {p.role === 'owner' && <DeleteProjectPanel project={p} onDeleted={() => router.replace(`/workspaces/${ws.id}`)} />}
          {!canEdit && (
            <Card title="Read-only">
              <p className="text-sm text-zinc-500">You have viewer access to this project.</p>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
