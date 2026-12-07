import { apiRequest, type AuditEntry, type Member, type Project, type Workspace } from '@/lib/api';

import { activityQuery, type ActivityPage, type ActivitySource } from './activity';

const ws = (id: string) => `/workspaces/${encodeURIComponent(id)}`;

export const workspacesApi = {
  list: (signal?: AbortSignal) => apiRequest<Workspace[]>('/workspaces', { signal }),
  get: (id: string, signal?: AbortSignal) => apiRequest<Workspace>(ws(id), { signal }),
  create: (body: { name: string; description: string }) =>
    apiRequest<Workspace>('/workspaces', { method: 'POST', body }),
  update: (id: string, body: { name?: string; description?: string }) =>
    apiRequest<Workspace>(ws(id), { method: 'PATCH', body }),
  members: (id: string, signal?: AbortSignal) => apiRequest<Member[]>(`${ws(id)}/members`, { signal }),
  addMember: (id: string, body: { email: string; role: 'editor' | 'viewer' }) =>
    apiRequest<Member>(`${ws(id)}/members`, { method: 'POST', body }),
  removeMember: (id: string, userId: string) =>
    apiRequest<void>(`${ws(id)}/members/${encodeURIComponent(userId)}`, { method: 'DELETE' }),
  projects: (id: string, signal?: AbortSignal) => apiRequest<Project[]>(`${ws(id)}/projects`, { signal }),
  createProject: (id: string, body: { name: string; description: string }) =>
    apiRequest<Project>(`${ws(id)}/projects`, { method: 'POST', body }),
  audit: (id: string, signal?: AbortSignal) => apiRequest<AuditEntry[]>(`${ws(id)}/audit`, { signal }),
  /** Owner only; ownership is never granted here. */
  changeRole: (id: string, userId: string, role: 'editor' | 'viewer') =>
    apiRequest<Member>(`${ws(id)}/members/${encodeURIComponent(userId)}`, { method: 'PATCH', body: { role } }),
  /** Any member. `source` repeats, so the query string is built here rather than with `query`. */
  activity: (id: string, opts: { cursor?: string | null; limit?: number; sources?: readonly ActivitySource[] } = {}, signal?: AbortSignal) =>
    apiRequest<ActivityPage>(`${ws(id)}/activity${activityQuery(opts)}`, { signal }),
};
