import { apiRequest, type RunDetail, type RunEvent, type RunFeedItem, type RunStatus, type RunSummary } from '@/lib/api';
import { EVENT_PAGE_SIZE } from '@/lib/runs';
import { feedQuery } from '@/lib/workflows';

const run = (id: string) => `/runs/${encodeURIComponent(id)}`;

export const runsApi = {
  /** GET /runs: runs in every project of your workspaces, newest first. `before` = id of the last run shown. */
  feed: (statuses: RunStatus[] | null, limit: number, signal?: AbortSignal, before?: string) =>
    apiRequest<RunFeedItem[]>('/runs', { query: feedQuery(statuses, limit, before), signal }),
  /** Newest first. Pass `before` (id of the last run shown) for the next, older page; 404 if it is not a run of this project. */
  list: (projectId: string, signal?: AbortSignal, page?: { before?: string; limit?: number }) =>
    apiRequest<RunSummary[]>(`/projects/${encodeURIComponent(projectId)}/runs`, {
      signal,
      query: page
        ? { ...(page.before ? { before: page.before } : {}), ...(page.limit ? { limit: String(page.limit) } : {}) }
        : undefined,
    }),
  start: (projectId: string, body: { workflow_key: string; task: string }) =>
    apiRequest<RunDetail>(`/projects/${encodeURIComponent(projectId)}/runs`, { method: 'POST', body }),
  get: (id: string, signal?: AbortSignal) => apiRequest<RunDetail>(run(id), { signal }),
  /** One page of events in ascending id order; `after` returns only events with a greater id. */
  events: (id: string, signal?: AbortSignal, page: { after?: number; limit?: number } = {}) =>
    apiRequest<RunEvent[]>(`${run(id)}/events`, {
      query: { limit: String(page.limit ?? EVENT_PAGE_SIZE), ...(page.after ? { after: String(page.after) } : {}) },
      signal,
    }),
  approve: (id: string, body: { step_key: string; comment: string }) =>
    apiRequest<RunDetail>(`${run(id)}/approve`, { method: 'POST', body }),
  reject: (id: string, body: { step_key: string; comment: string }) =>
    apiRequest<RunDetail>(`${run(id)}/reject`, { method: 'POST', body }),
  cancel: (id: string) => apiRequest<RunDetail>(`${run(id)}/cancel`, { method: 'POST' }),
  retry: (id: string) => apiRequest<RunDetail>(`${run(id)}/retry`, { method: 'POST' }),
};
