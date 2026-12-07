'use client';

import { useParams, useRouter } from 'next/navigation';

import { Breadcrumbs, Card, ErrorState, LoadingState, RoleBadge } from '@/components/ui';
import { useAuth } from '@/features/auth/AuthProvider';
import { GitHubConnectionsCard } from '@/features/github/components';
import { CreateProjectForm, ProjectList } from '@/features/projects/components';
import { ActivityPanel } from '@/features/workspaces/activity-panel';
import { workspacesApi } from '@/features/workspaces/api';
import { AuditPanel, MembersPanel, WorkspaceSettingsForm } from '@/features/workspaces/components';
import { useApiData } from '@/hooks/useApiData';

export default function WorkspacePage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { user } = useAuth();
  const workspace = useApiData((signal) => workspacesApi.get(id, signal), [id]);
  const projects = useApiData((signal) => workspacesApi.projects(id, signal), [id]);

  if (workspace.status === 'loading') return <LoadingState />;
  if (workspace.status === 'error') {
    return (
      <div className="flex flex-col gap-4">
        <Breadcrumbs items={[{ label: 'Dashboard', href: '/dashboard' }, { label: 'Workspace' }]} />
        <ErrorState message={workspace.error.status === 404 ? 'Workspace not found.' : workspace.error.message} onRetry={workspace.error.status === 404 ? undefined : workspace.reload} />
      </div>
    );
  }

  const ws = workspace.data;
  const canEdit = ws.role === 'owner' || ws.role === 'editor';

  return (
    <div className="flex flex-col gap-6">
      <div>
        <Breadcrumbs items={[{ label: 'Dashboard', href: '/dashboard' }, { label: ws.name }]} />
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">{ws.name}</h1>
          <RoleBadge role={ws.role} />
        </div>
        {ws.description && <p className="mt-1 text-sm text-fg-subtle">{ws.description}</p>}
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="flex flex-col gap-6 lg:col-span-2">
          <Card title="Projects">
            {projects.status === 'loading' && <LoadingState />}
            {projects.status === 'error' && <ErrorState message={projects.error.message} onRetry={projects.reload} />}
            {projects.status === 'ready' && <ProjectList projects={projects.data} />}
          </Card>
          {canEdit && (
            <Card title="New project">
              <CreateProjectForm workspaceId={ws.id} onCreated={(p) => router.push(`/projects/${p.id}`)} />
            </Card>
          )}
          <ActivityPanel workspaceId={ws.id} />
          {ws.role === 'owner' && <AuditPanel workspaceId={ws.id} />}
        </div>
        <div className="flex flex-col gap-6">
          {ws.role === 'owner' && (
            <Card title="Workspace settings">
              <WorkspaceSettingsForm workspace={ws} onSaved={workspace.reload} />
            </Card>
          )}
          <GitHubConnectionsCard workspaceId={ws.id} role={ws.role} />
          {user && <MembersPanel workspace={ws} currentUserId={user.id} />}
        </div>
      </div>
    </div>
  );
}
