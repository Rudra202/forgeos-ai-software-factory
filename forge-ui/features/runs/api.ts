import { apiRequest, type RunDetail, type RunEvent, type RunSummary } from '@/lib/api';

const run = (id: string) => `/runs/${encodeURIComponent(id)}`;

export const runsApi = {
  list: (projectId: string, signal?: AbortSignal) =>
    apiRequest<RunSummary[]>(`/projects/${encodeURIComponent(projectId)}/runs`, { signal }),
  start: (projectId: string, body: { workflow_key: string; task: string }) =>
    apiRequest<RunDetail>(`/projects/${encodeURIComponent(projectId)}/runs`, { method: 'POST', body }),
  get: (id: string, signal?: AbortSignal) => apiRequest<RunDetail>(run(id), { signal }),
  events: (id: string, signal?: AbortSignal) => apiRequest<RunEvent[]>(`${run(id)}/events`, { query: { limit: '500' }, signal }),
  approve: (id: string, body: { step_key: string; comment: string }) =>
    apiRequest<RunDetail>(`${run(id)}/approve`, { method: 'POST', body }),
  reject: (id: string, body: { step_key: string; comment: string }) =>
    apiRequest<RunDetail>(`${run(id)}/reject`, { method: 'POST', body }),
  cancel: (id: string) => apiRequest<RunDetail>(`${run(id)}/cancel`, { method: 'POST' }),
};
