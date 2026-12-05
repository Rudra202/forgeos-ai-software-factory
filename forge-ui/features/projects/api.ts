import { apiRequest, type Project } from '@/lib/api';

const p = (id: string) => `/projects/${encodeURIComponent(id)}`;

export const projectsApi = {
  get: (id: string, signal?: AbortSignal) => apiRequest<Project>(p(id), { signal }),
  update: (id: string, body: { name?: string; description?: string; status?: 'active' | 'archived' }) =>
    apiRequest<Project>(p(id), { method: 'PATCH', body }),
  remove: (id: string, confirm: string) => apiRequest<void>(p(id), { method: 'DELETE', query: { confirm } }),
};
