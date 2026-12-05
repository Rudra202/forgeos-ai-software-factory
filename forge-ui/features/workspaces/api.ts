import { apiRequest, type AuditEntry, type Member, type Project, type Workspace } from '@/lib/api';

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
};
