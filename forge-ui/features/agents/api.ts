import { apiRequest, type AgentActivity } from '@/lib/api';

export const ACTIVITY_WINDOW_DAYS = 7;

export const agentsApi = {
  /** GET /agents/activity: per-agent activity derived from workflow-run steps only. */
  activity: (signal?: AbortSignal, days: number = ACTIVITY_WINDOW_DAYS) =>
    apiRequest<AgentActivity>('/agents/activity', { query: { days: String(days) }, signal }),
};
