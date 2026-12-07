'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';

import { Breadcrumbs, Card, EmptyState, ErrorState, LoadingState, RoleBadge, formatDate } from '@/components/ui';
import { appBuilderApi } from '@/features/appbuilder/api';
import { CreateAppForm, ModeBanner, VersionStatus } from '@/features/appbuilder/components';
import { workspacesApi } from '@/features/workspaces/api';
import { useApiData } from '@/hooks/useApiData';

export default function BuilderPage() {
  const router = useRouter();
  const status = useApiData((signal) => appBuilderApi.status(signal), []);
  const workspaces = useApiData((signal) => workspacesApi.list(signal), []);
  const apps = useApiData((signal) => appBuilderApi.list(signal), []);

  return (
    <div className="flex flex-col gap-6">
      <div>
        <Breadcrumbs items={[{ label: 'Dashboard', href: '/dashboard' }, { label: 'App builder' }]} />
        <h1 className="text-2xl font-semibold tracking-tight">App builder</h1>
        <p className="mt-1 text-sm text-zinc-500">
          Describe an application; ForgeOS generates a Next.js + React + TypeScript project you can inspect, refine in
          conversation and download.
        </p>
      </div>
      {status.status === 'ready' && <ModeBanner status={status.data} />}
      {status.status === 'error' && <ErrorState message={status.error.message} onRetry={status.reload} />}

      <div className="grid gap-6 lg:grid-cols-5">
        <Card title="New app" className="lg:col-span-3">
          {workspaces.status === 'loading' && <LoadingState />}
          {workspaces.status === 'error' && <ErrorState message={workspaces.error.message} onRetry={workspaces.reload} />}
          {workspaces.status === 'ready' && (
            <CreateAppForm workspaces={workspaces.data} onCreated={(p) => router.push(`/builder/${p.id}`)} />
          )}
        </Card>
        <Card title="Your apps" className="lg:col-span-2">
          {apps.status === 'loading' && <LoadingState />}
          {apps.status === 'error' && <ErrorState message={apps.error.message} onRetry={apps.reload} />}
          {apps.status === 'ready' && apps.data.length === 0 && <EmptyState title="No apps yet">Describe one to get started.</EmptyState>}
          {apps.status === 'ready' && apps.data.length > 0 && (
            <ul className="flex flex-col divide-y divide-zinc-100 dark:divide-zinc-800">
              {apps.data.map(({ project, latest }) => (
                <li key={project.id} className="flex flex-col gap-1 py-2">
                  <span className="flex items-center justify-between gap-2">
                    <Link href={`/builder/${project.id}`} className="font-medium text-indigo-600 hover:underline">
                      {project.name}
                    </Link>
                    <RoleBadge role={project.role} />
                  </span>
                  <span className="flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                    v{latest.version} <VersionStatus v={latest} /> {formatDate(latest.created_at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
