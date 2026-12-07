'use client';

import { AgentDirectory, AgentGridSkeleton, AgentsHeader, LoadProblem } from '@/features/agents/components';
import { useCatalog } from '@/features/catalog/components';

/** Directory of every registered agent. Workflow definitions live on /workflows (linked from the header). */
export default function AgentsPage() {
  const catalog = useCatalog();

  return (
    <div className="flex min-w-0 flex-col gap-6">
      <AgentsHeader />
      {catalog.status === 'loading' && <AgentGridSkeleton />}
      {catalog.status === 'error' && <LoadProblem error={catalog.error} onRetry={catalog.reload} what="Agent registry" />}
      {catalog.status === 'ready' && <AgentDirectory agents={catalog.data.agents} />}
    </div>
  );
}
