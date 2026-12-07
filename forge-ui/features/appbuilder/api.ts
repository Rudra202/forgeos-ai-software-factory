import { apiRequest } from '@/lib/api';
import type { AppListItem, AppState, BuilderStatus, VersionDetail, VersionSummary } from '@/lib/appbuilder';
import type { Project } from '@/lib/api';

const app = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/app`;

export const appBuilderApi = {
  status: (signal?: AbortSignal) => apiRequest<BuilderStatus>('/app-builder/status', { signal }),
  list: (signal?: AbortSignal) => apiRequest<AppListItem[]>('/app-builder/apps', { signal }),
  create: (body: { workspace_id: string; name: string; prompt: string }) =>
    apiRequest<{ project: Project; version: VersionSummary }>('/app-builder/apps', { method: 'POST', body }),
  get: (projectId: string, signal?: AbortSignal) => apiRequest<AppState>(app(projectId), { signal }),
  version: (projectId: string, version: number, signal?: AbortSignal) =>
    apiRequest<VersionDetail>(`${app(projectId)}/versions/${version}`, { signal }),
  requestChange: (projectId: string, body: { prompt: string; base_version: number | null }) =>
    apiRequest<VersionSummary>(`${app(projectId)}/versions`, { method: 'POST', body }),
  restore: (projectId: string, version: number, baseVersion: number) =>
    apiRequest<VersionSummary>(`${app(projectId)}/versions/${version}/restore`, {
      method: 'POST',
      body: { base_version: baseVersion },
    }),
};
