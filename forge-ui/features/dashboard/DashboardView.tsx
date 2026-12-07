'use client';

import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';

import { Icon } from '@/components/icons';
import { PageHeader } from '@/components/ui';
import { useAuth } from '@/features/auth/AuthProvider';
import { dashboardApi } from '@/features/dashboard/api';
import {
  ActiveRunList,
  AgentActivitySummary,
  AttentionStrip,
  ListSkeleton,
  LoadError,
  MetricStrip,
  Panel,
  PlatformSummary,
  QuickActions,
  RecentRunList,
  WorkspaceSummary,
} from '@/features/dashboard/components';
import { workspacesApi } from '@/features/workspaces/api';
import { CreateWorkspaceForm } from '@/features/workspaces/components';
import { useApiData } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { ACTIVE_RUN_STATUSES, attentionItems, dashboardPollInterval, greeting, summarizeActivity } from '@/lib/dashboard';

export function DashboardView() {
  const { user } = useAuth();
  const router = useRouter();
  const active = useApiData((signal) => dashboardApi.runs(ACTIVE_RUN_STATUSES, 50, signal), []);
  const failed = useApiData((signal) => dashboardApi.runs(['failed'], 5, signal), []);
  const recent = useApiData((signal) => dashboardApi.runs(null, 10, signal), []);
  const activity = useApiData((signal) => dashboardApi.agentActivity(signal), []);
  const workspaces = useApiData((signal) => workspacesApi.list(signal), []);
  const platform = useApiData((signal) => dashboardApi.platform(signal), []);
  const [creating, setCreating] = useState(false);
  const createRef = useRef<HTMLDivElement>(null);
  const [now, setNow] = useState(() => Date.now());

  // Follow in-flight runs; stop polling when nothing is active.
  const pollMs = dashboardPollInterval(active.status === 'ready' ? active.data : undefined);
  useInterval(
    () => {
      active.reload();
      recent.reload();
      failed.reload();
      activity.reload();
      setNow(Date.now());
    },
    pollMs ?? 0,
    pollMs !== null,
  );
  useInterval(() => setNow(Date.now()), 60_000, true);

  // Esc closes the new-workspace panel.
  useEffect(() => {
    if (!creating) return;
    createRef.current?.querySelector<HTMLInputElement>('input')?.focus();
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setCreating(false);
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [creating]);

  const refreshAll = () => {
    for (const d of [active, failed, recent, activity, workspaces, platform]) d.reload();
    setNow(Date.now());
  };

  const attention = active.status === 'ready' && failed.status === 'ready' ? attentionItems(active.data, failed.data) : [];

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title={
          // Long display names truncate (full text on hover) instead of breaking mid-word.
          <span className="block truncate" title={greeting(user?.display_name)}>
            {greeting(user?.display_name)}
          </span>
        }
        description="Runs, approvals and agent activity across your workspaces."
        actions={
          <>
            <QuickActions creating={creating} onNewWorkspace={() => setCreating((c) => !c)} />
            <button
              type="button"
              onClick={refreshAll}
              aria-label="Refresh dashboard"
              title="Refresh dashboard"
              className="inline-flex h-9 w-9 items-center justify-center rounded-md text-fg-subtle transition-colors duration-150 hover:bg-surface-muted hover:text-fg focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-offset-1 focus-visible:ring-offset-surface focus-visible:outline-none"
            >
              <Icon.Refresh />
            </button>
          </>
        }
      />

      {creating && (
        <div
          id="new-workspace"
          ref={createRef}
          className="rounded-lg border border-line bg-surface p-4 shadow-sm motion-safe:animate-fb-fade-in"
        >
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold">New workspace</h2>
            <button
              type="button"
              aria-label="Close new workspace form"
              onClick={() => setCreating(false)}
              className="inline-flex h-7 w-7 items-center justify-center rounded-md text-fg-subtle hover:bg-surface-muted focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-offset-1 focus-visible:ring-offset-surface focus-visible:outline-none"
            >
              <Icon.Close />
            </button>
          </div>
          <CreateWorkspaceForm onCreated={(ws) => router.push(`/workspaces/${ws.id}`)} />
        </div>
      )}

      <MetricStrip
        metrics={[
          { label: 'Active runs', value: active.status === 'ready' ? active.data.length : null, href: '#active-runs', hint: 'Workflow runs in progress' },
          { label: 'Recent failures', value: failed.status === 'ready' ? failed.data.length : null, cap: 5, hint: 'Latest failed runs' },
          { label: 'Workspaces', value: workspaces.status === 'ready' ? workspaces.data.length : null, href: '#workspaces', hint: 'You are a member of' },
        ]}
      />

      <AttentionStrip items={attention} now={now} />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <div className="flex min-w-0 flex-col gap-6">
          <Panel id="active-runs" title="Active runs" count={active.status === 'ready' ? active.data.length : undefined}>
            {active.status === 'loading' && <ListSkeleton label="Loading active runs" />}
            {active.status === 'error' && <LoadError what="Run feed" error={active.error} onRetry={active.reload} />}
            {active.status === 'ready' && <ActiveRunList runs={active.data} now={now} />}
          </Panel>
          <Panel id="recent-runs" title="Recent activity">
            {recent.status === 'loading' && <ListSkeleton rows={5} label="Loading recent runs" />}
            {recent.status === 'error' && <LoadError what="Run feed" error={recent.error} onRetry={recent.reload} />}
            {recent.status === 'ready' && <RecentRunList runs={recent.data} now={now} />}
          </Panel>
        </div>
        <div className="flex min-w-0 flex-col gap-6">
          <Panel id="agent-activity" title="Agent activity">
            {activity.status === 'loading' && <ListSkeleton rows={2} label="Loading agent activity" />}
            {activity.status === 'error' && <LoadError what="Agent activity" error={activity.error} onRetry={activity.reload} />}
            {activity.status === 'ready' && <AgentActivitySummary summary={summarizeActivity(activity.data)} now={now} />}
          </Panel>
          <Panel id="workspaces" title="Workspaces" count={workspaces.status === 'ready' ? workspaces.data.length : undefined}>
            {workspaces.status === 'loading' && <ListSkeleton rows={2} label="Loading workspaces" />}
            {workspaces.status === 'error' && <LoadError what="Workspaces" error={workspaces.error} onRetry={workspaces.reload} />}
            {workspaces.status === 'ready' && <WorkspaceSummary workspaces={workspaces.data} />}
          </Panel>
          <Panel id="platform" title="Platform mode">
            {platform.status === 'loading' && <ListSkeleton rows={3} label="Loading platform mode" />}
            {platform.status === 'error' && <LoadError what="Platform status" error={platform.error} onRetry={platform.reload} />}
            {platform.status === 'ready' && <PlatformSummary p={platform.data} />}
          </Panel>
        </div>
      </div>
    </div>
  );
}
