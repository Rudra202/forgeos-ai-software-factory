'use client';

import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';

import { Badge, Breadcrumbs, Card, ErrorState, LoadingState, RoleBadge, formatDate } from '@/components/ui';
import { projectsApi } from '@/features/projects/api';
import { DeleteProjectPanel, ProjectSettingsForm, StatusBadge } from '@/features/projects/components';
import { workspacesApi } from '@/features/workspaces/api';
import { useApiData } from '@/hooks/useApiData';

export default function ProjectPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const project = useApiData(async (signal) => {
    const p = await projectsApi.get(id, signal);
    const ws = await workspacesApi.get(p.workspace_id, signal);
    return { project: p, workspace: ws };
  }, [id]);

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
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="flex flex-col gap-6 lg:col-span-2">
          <Card title="Repository" actions={<Badge>Not connected</Badge>}>
            <p className="text-sm text-zinc-500">
              GitHub integration is not connected in this build. Repository connection, code inspection and approved
              patch application arrive in a later phase.
            </p>
          </Card>
          <Card title="Workflow runs" actions={<Badge>Coming next</Badge>}>
            <p className="text-sm text-zinc-500">
              Workflows are registered and visible on the{' '}
              <Link href="/agents" className="text-indigo-600 hover:underline">
                Agents & workflows
              </Link>{' '}
              page. Running them against this project is the next phase. No run has been executed.
            </p>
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
