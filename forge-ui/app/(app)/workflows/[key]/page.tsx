'use client';

import { useParams } from 'next/navigation';

import { Breadcrumbs, Card, EmptyState, ErrorState, Identifier, KeyValue, LoadingState, PageHeader, SectionHeader } from '@/components/ui';
import { useCatalog } from '@/features/catalog/components';
import { RunFeed, RunFeedSkeleton, WorkflowPipeline } from '@/features/workflows/components';
import { useRunFeed } from '@/features/workflows/useRunFeed';
import { WORKFLOW_FEED_PAGE_SIZE, crumbLabel, findWorkflow, runsOfWorkflow, statusCounts, workflowStats } from '@/lib/workflows';
import { runStatusMeta } from '@/lib/runs';

/** Route params may arrive encoded; a malformed escape falls back to the raw value (then "not found"). */
function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

export default function WorkflowPage() {
  const { key } = useParams<{ key: string }>();
  const workflowKey = safeDecode(key);
  const catalog = useCatalog();
  // GET /runs has no workflow filter: load the newest runs and filter here (said so on the page).
  const feed = useRunFeed(null, WORKFLOW_FEED_PAGE_SIZE);

  const crumbs = [{ label: 'Workflows', href: '/workflows' }];
  if (catalog.status === 'loading') return <LoadingState />;
  if (catalog.status === 'error') {
    return (
      <div className="flex flex-col gap-4">
        <Breadcrumbs items={[...crumbs, { label: 'Workflow' }]} />
        <ErrorState message={catalog.error.message} onRetry={catalog.reload} />
      </div>
    );
  }
  const workflow = findWorkflow(catalog.data.workflows, workflowKey);
  if (!workflow) {
    return (
      <div className="flex min-w-0 flex-col gap-4">
        <Breadcrumbs items={[...crumbs, { label: 'Not found' }]} />
        <EmptyState title="Workflow not found">
          No workflow is registered with the key <code className="break-all">{workflowKey}</code>.
        </EmptyState>
      </div>
    );
  }

  const stats = workflowStats(workflow);
  const agentNames = Object.fromEntries(catalog.data.agents.map((a) => [a.key, a.name]));
  const runs = feed.runs ? runsOfWorkflow(feed.runs, workflow.key) : undefined;
  const counts = runs ? statusCounts(runs) : {};
  const scanned = feed.runs?.length ?? 0;

  return (
    <div className="flex min-w-0 flex-col gap-8">
      <div className="flex min-w-0 flex-col gap-2">
        <Breadcrumbs items={[...crumbs, { label: crumbLabel(workflow.name) }]} />
        <PageHeader title={workflow.name} description={workflow.description} />
        <Identifier value={workflow.key} wrap />
      </div>

      <div className="grid min-w-0 gap-6 lg:grid-cols-3">
        <section aria-labelledby="pipeline" className="flex min-w-0 flex-col gap-3 lg:col-span-2">
          <SectionHeader id="pipeline" title="Pipeline" count={stats.steps} />
          <p className="text-xs break-words text-fg-muted">
            Steps run strictly in this order: each starts when the previous one has finished. ForgeOS workflows have no parallel
            branches.
          </p>
          <WorkflowPipeline workflow={workflow} agentNames={agentNames} />
        </section>

        <div className="flex min-w-0 flex-col gap-6">
          <Card title="Definition">
            <KeyValue
              items={[
                { label: 'Version', value: workflow.version },
                { label: 'Steps', value: stats.steps },
                { label: 'Approval gates', value: stats.gates || 'None' },
                { label: 'Steps with retries', value: stats.retrying || 'None' },
                { label: 'Continue on error', value: stats.continueOnError || 'None (a failed step stops the run)' },
                { label: 'Agents', value: stats.agents.length },
              ]}
            />
          </Card>
        </div>
      </div>

      <section aria-labelledby="workflow-runs" className="flex min-w-0 flex-col gap-3">
        <SectionHeader id="workflow-runs" title="Runs of this workflow" count={runs?.length} />
        {runs && (
          <p className="text-xs break-words text-fg-muted">
            Among the {scanned} most recent {scanned === 1 ? 'run' : 'runs'} in your workspaces
            {Object.keys(counts).length > 0 &&
              `: ${Object.entries(counts)
                .map(([s, n]) => `${n} ${runStatusMeta(s as keyof typeof counts).label.toLowerCase()}`)
                .join(', ')}`}
            . {feed.hasMore && 'Load older runs to search further back.'}
          </p>
        )}
        {feed.first.status === 'loading' && <RunFeedSkeleton />}
        {feed.first.status === 'error' && <ErrorState message={feed.first.error.message} onRetry={feed.first.reload} />}
        {runs && (
          <RunFeed
            runs={runs}
            workflowNames={{ [workflow.key]: workflow.name }}
            agentNames={agentNames}
            hasMore={feed.hasMore}
            loadingOlder={feed.loadingOlder}
            olderError={feed.olderError}
            onLoadOlder={feed.loadOlder}
            empty={
              <EmptyState title="No runs found">
                {feed.hasMore
                  ? 'None of the most recent runs used this workflow. Load older runs to look further back.'
                  : 'This workflow has not been run in your workspaces. Start it from a project page.'}
              </EmptyState>
            }
          />
        )}
      </section>
    </div>
  );
}
