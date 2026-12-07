'use client';

import { useState } from 'react';

import { EmptyState, ErrorState, PageHeader, SectionHeader } from '@/components/ui';
import { useCatalog } from '@/features/catalog/components';
import { FeedFilterBar, RunFeed, RunFeedSkeleton, WorkflowGrid, WorkflowGridSkeleton } from '@/features/workflows/components';
import { useRunFeed } from '@/features/workflows/useRunFeed';
import { workflowRunsProviderText } from '@/lib/aiProviders';
import { useAiSelection } from '@/lib/aiSelection';
import { FEED_PAGE_SIZE, feedFilter, type FeedFilter } from '@/lib/workflows';

export default function WorkflowsPage() {
  const catalog = useCatalog();
  const [filter, setFilter] = useState<FeedFilter>('all');
  const selected = feedFilter(filter);
  const feed = useRunFeed(selected.statuses, FEED_PAGE_SIZE);

  const workflows = catalog.status === 'ready' ? catalog.data.workflows : [];
  const workflowNames = Object.fromEntries(workflows.map((w) => [w.key, w.name]));
  const agentNames = Object.fromEntries((catalog.status === 'ready' ? catalog.data.agents : []).map((a) => [a.key, a.name]));
  const { providers } = useAiSelection();

  return (
    <div className="flex min-w-0 flex-col gap-8">
      <PageHeader
        title="Workflows"
        description="Registered multi-agent workflows. Each runs its steps in order, one after another; approval gates pause a run until a person decides."
      />
      <p className="-mt-4 text-xs text-fg-muted">{workflowRunsProviderText(providers)} Each run step shows the provider and model it actually used.</p>

      <section aria-labelledby="definitions" className="flex min-w-0 flex-col gap-3">
        <SectionHeader id="definitions" title="Definitions" count={catalog.status === 'ready' ? workflows.length : undefined} />
        {catalog.status === 'loading' && <WorkflowGridSkeleton />}
        {catalog.status === 'error' && <ErrorState message={catalog.error.message} onRetry={catalog.reload} />}
        {catalog.status === 'ready' &&
          (workflows.length === 0 ? (
            <EmptyState title="No workflows registered">Workflows registered in forge-control appear here automatically.</EmptyState>
          ) : (
            <WorkflowGrid workflows={workflows} />
          ))}
      </section>

      <section aria-labelledby="recent-runs" className="flex min-w-0 flex-col gap-3">
        <SectionHeader
          id="recent-runs"
          title="Recent runs"
          actions={feed.live ? <span className="text-xs text-fg-muted">Live · refreshing</span> : undefined}
        />
        <p className="text-xs text-fg-muted">Across every project in your workspaces, newest first.</p>
        <FeedFilterBar value={filter} onChange={setFilter} />
        {feed.first.status === 'loading' && <RunFeedSkeleton />}
        {feed.first.status === 'error' && <ErrorState message={feed.first.error.message} onRetry={feed.first.reload} />}
        {feed.runs && (
          <RunFeed
            runs={feed.runs}
            workflowNames={workflowNames}
            agentNames={agentNames}
            hasMore={feed.hasMore}
            loadingOlder={feed.loadingOlder}
            olderError={feed.olderError}
            onLoadOlder={feed.loadOlder}
            empty={
              <EmptyState title={filter === 'all' ? 'No runs yet' : `No ${selected.label.toLowerCase()} runs`}>
                {filter === 'all'
                  ? 'Start a workflow from a project page to see its progress here.'
                  : 'Choose another filter to see other runs.'}
              </EmptyState>
            }
          />
        )}
      </section>
    </div>
  );
}
