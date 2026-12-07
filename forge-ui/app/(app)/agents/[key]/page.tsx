'use client';

import { useParams } from 'next/navigation';

import { ProviderPicker } from '@/features/ai/components';
import { agentsApi } from '@/features/agents/api';
import { AgentDetailSkeleton, AgentDetailView, AgentNotFound, LoadProblem } from '@/features/agents/components';
import { useCatalog } from '@/features/catalog/components';
import { useApiData } from '@/hooks/useApiData';
import { runsWithText } from '@/lib/agents';
import { useAiSelection } from '@/lib/aiSelection';

/** A malformed escape (e.g. `/agents/%E0`) must show "Agent not found", not crash the page. */
function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

/** One agent: registry details, the workflows that use it, and its workflow-run activity. */
export default function AgentPage() {
  const params = useParams<{ key: string }>();
  const key = safeDecode(params?.key ?? '');
  const catalog = useCatalog();
  const activity = useApiData((signal) => agentsApi.activity(signal), []);
  const { selection, setSelection, providers, status: aiStatus } = useAiSelection();

  if (catalog.status === 'loading') return <AgentDetailSkeleton />;
  if (catalog.status === 'error') {
    return <LoadProblem error={catalog.error} onRetry={catalog.reload} what="Agent registry" />;
  }
  const agent = catalog.data.agents.find((a) => a.key === key);
  if (!agent) return <AgentNotFound agentKey={key} />;
  return (
    <AgentDetailView
      agent={agent}
      workflows={catalog.data.workflows}
      runsWith={runsWithText(agent, selection, providers)}
      picker={<ProviderPicker value={selection} onChange={setSelection} providers={providers} providersStatus={aiStatus} compact idPrefix="agent-ai" />}
      activity={
        activity.status === 'ready'
          ? { status: 'ready', data: activity.data }
          : activity.status === 'error'
            ? { status: 'error', error: activity.error, reload: activity.reload }
            : { status: 'loading' }
      }
    />
  );
}
