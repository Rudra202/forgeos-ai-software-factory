'use client';

import { useRouter } from 'next/navigation';

import { Card, ErrorState, LoadingState } from '@/components/ui';
import { useAuth } from '@/features/auth/AuthProvider';
import { PlatformStatus } from '@/features/catalog/components';
import { workspacesApi } from '@/features/workspaces/api';
import { CreateWorkspaceForm, WorkspaceList } from '@/features/workspaces/components';
import { useApiData } from '@/hooks/useApiData';

export default function DashboardPage() {
  const { user } = useAuth();
  const router = useRouter();
  const workspaces = useApiData((signal) => workspacesApi.list(signal), []);

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Welcome, {user?.display_name}</h1>
        <p className="mt-1 text-sm text-zinc-500">Your workspaces and projects. Only members can see a workspace.</p>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="flex flex-col gap-6 lg:col-span-2">
          <Card title="Workspaces">
            {workspaces.status === 'loading' && <LoadingState />}
            {workspaces.status === 'error' && <ErrorState message={workspaces.error.message} onRetry={workspaces.reload} />}
            {workspaces.status === 'ready' && <WorkspaceList workspaces={workspaces.data} />}
          </Card>
        </div>
        <div className="flex flex-col gap-6">
          <Card title="New workspace">
            <CreateWorkspaceForm onCreated={(ws) => router.push(`/workspaces/${ws.id}`)} />
          </Card>
          <PlatformStatus />
        </div>
      </div>
    </div>
  );
}
