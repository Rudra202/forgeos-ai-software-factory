import { apiRequest, type AgentActivity, type Platform, type RunFeedItem, type RunStatus } from '@/lib/api';
import { ACTIVITY_DAYS, runsQuery } from '@/lib/dashboard';

export const dashboardApi = {
  /** GET /runs: runs in your workspaces' projects, newest first. */
  runs: (statuses: RunStatus[] | null, limit: number, signal?: AbortSignal) =>
    apiRequest<RunFeedItem[]>('/runs', { query: runsQuery(statuses, limit), signal }),
  /** GET /agents/activity: workflow-run step activity per agent. */
  agentActivity: (signal?: AbortSignal, days: number = ACTIVITY_DAYS) =>
    apiRequest<AgentActivity>('/agents/activity', { query: { days: String(days) }, signal }),
  platform: (signal?: AbortSignal) => apiRequest<Platform>('/platform', { signal }),
};
