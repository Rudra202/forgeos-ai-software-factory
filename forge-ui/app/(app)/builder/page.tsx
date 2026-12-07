'use client';

import { useRouter } from 'next/navigation';

import { appBuilderApi } from '@/features/appbuilder/api';
import { AppCard, AppCardSkeletons, CreateAppForm, ModeBanner } from '@/features/appbuilder/components';
import { Icon } from '@/features/appbuilder/icons';
import { EmptyHint, InlineError, ModeBadge, Skeleton } from '@/features/appbuilder/primitives';
import { workspacesApi } from '@/features/workspaces/api';
import { useApiData } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { isActive } from '@/lib/appbuilder';

export default function BuilderPage() {
  const router = useRouter();
  const status = useApiData((signal) => appBuilderApi.status(signal), []);
  const workspaces = useApiData((signal) => workspacesApi.list(signal), []);
  const apps = useApiData((signal) => appBuilderApi.list(signal), []);
  const anyActive = apps.status === 'ready' && apps.data.some((a) => isActive(a.latest.status));
  useInterval(apps.reload, 4000, anyActive);

  return (
    <div className="flex flex-col gap-10">
      <section className="rounded-card border border-line bg-surface px-5 py-8 shadow-card sm:px-10 sm:py-10">
        <div className="mx-auto flex max-w-3xl flex-col gap-5">
          <div className="flex flex-col items-center gap-3 text-center">
            {status.status === 'ready' ? <ModeBadge status={status.data} /> : status.status === 'loading' ? <Skeleton className="h-5 w-24 rounded-full" /> : null}
            <h1 className="text-3xl font-semibold tracking-tight text-balance sm:text-4xl">What do you want to build?</h1>
            <p className="max-w-xl text-sm text-balance text-fg-muted sm:text-base">
              Describe an application. The ForgeOS agent plans it, writes a Next.js + React + TypeScript project, inspects
              and reviews the code, and lets you refine it in conversation.
            </p>
          </div>
          {/* Only demo mode needs a banner (it is not AI); the AI case is stated by the badge and the model note. */}
          {status.status === 'ready' && status.data.mode === 'demo' && <ModeBanner status={status.data} compact />}
          {status.status === 'error' && <InlineError message={`Builder status unavailable: ${status.error.message}`} onRetry={status.reload} />}
          {workspaces.status === 'loading' && <Skeleton className="h-44 w-full rounded-2xl" />}
          {workspaces.status === 'error' && <InlineError message={workspaces.error.message} onRetry={workspaces.reload} />}
          {workspaces.status === 'ready' && (
            <CreateAppForm workspaces={workspaces.data} status={status.status === 'ready' ? status.data : null} onCreated={(p) => router.push(`/builder/${p.id}`)} />
          )}
        </div>
      </section>

      <section aria-labelledby="your-apps" className="flex flex-col gap-4">
        <div className="flex items-baseline justify-between">
          <h2 id="your-apps" className="text-lg font-semibold tracking-tight">
            Your apps
          </h2>
          {apps.status === 'ready' && apps.data.length > 0 && <span className="text-xs text-fg-subtle">{apps.data.length} total</span>}
        </div>
        {apps.status === 'loading' && <AppCardSkeletons />}
        {apps.status === 'error' && <InlineError message={apps.error.message} onRetry={apps.reload} />}
        {apps.status === 'ready' && apps.data.length === 0 && (
          <div className="rounded-card border border-dashed border-line-strong">
            <EmptyHint icon={<Icon.Layers className="h-5 w-5" />} title="No apps yet">
              Describe one above to get started.
            </EmptyHint>
          </div>
        )}
        {apps.status === 'ready' && apps.data.length > 0 && (
          <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {apps.data.map((item) => (
              <AppCard key={item.project.id} item={item} />
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
