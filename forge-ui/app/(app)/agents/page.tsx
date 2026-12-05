'use client';

import { Card, ErrorState, LoadingState } from '@/components/ui';
import { AgentGrid, PlatformStatus, WorkflowListView, useCatalog } from '@/features/catalog/components';

export default function AgentsPage() {
  const catalog = useCatalog();

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Agents & workflows</h1>
        <p className="mt-1 text-sm text-zinc-500">
          Registered in forge-control. New agents and workflows appear here once registered — no UI changes needed.
        </p>
      </div>
      {catalog.status === 'loading' && <LoadingState />}
      {catalog.status === 'error' && <ErrorState message={catalog.error.message} onRetry={catalog.reload} />}
      {catalog.status === 'ready' && (
        <div className="grid gap-6 lg:grid-cols-3">
          <div className="flex flex-col gap-6 lg:col-span-2">
            <Card title={`Agents (${catalog.data.agents.length})`}>
              <AgentGrid agents={catalog.data.agents} />
            </Card>
            <h2 className="text-lg font-semibold">Workflows ({catalog.data.workflows.length})</h2>
            <WorkflowListView workflows={catalog.data.workflows} agents={catalog.data.agents} />
          </div>
          <div>
            <PlatformStatus />
          </div>
        </div>
      )}
    </div>
  );
}
