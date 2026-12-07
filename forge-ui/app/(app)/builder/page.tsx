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
      <section className="relative overflow-hidden rounded-3xl border border-zinc-200/80 bg-white px-5 py-10 shadow-sm sm:px-10 sm:py-14 dark:border-zinc-800 dark:bg-zinc-900/60">
        <div aria-hidden className="pointer-events-none absolute -top-24 left-1/2 h-64 w-[36rem] -translate-x-1/2 rounded-full bg-gradient-to-r from-indigo-400/20 via-violet-400/20 to-sky-400/20 blur-3xl dark:from-indigo-500/15 dark:via-violet-500/15 dark:to-sky-500/10" />
        <div className="relative mx-auto flex max-w-3xl flex-col gap-6">
          <div className="flex flex-col items-center gap-3 text-center">
            {status.status === 'ready' ? <ModeBadge status={status.data} /> : status.status === 'loading' ? <Skeleton className="h-5 w-24 rounded-full" /> : null}
            <h1 className="text-3xl font-semibold tracking-tight text-balance sm:text-4xl">What do you want to build?</h1>
            <p className="max-w-xl text-sm text-balance text-zinc-500 sm:text-base dark:text-zinc-400">
              Describe an application. The ForgeOS agent plans it, writes a Next.js + React + TypeScript project, inspects
              and reviews the code, and lets you refine it in conversation.
            </p>
          </div>
          {status.status === 'ready' && <ModeBanner status={status.data} compact />}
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
          {apps.status === 'ready' && apps.data.length > 0 && <span className="text-xs text-zinc-500">{apps.data.length} total</span>}
        </div>
        {apps.status === 'loading' && <AppCardSkeletons />}
        {apps.status === 'error' && <InlineError message={apps.error.message} onRetry={apps.reload} />}
        {apps.status === 'ready' && apps.data.length === 0 && (
          <div className="rounded-xl border border-dashed border-zinc-300 dark:border-zinc-700">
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
