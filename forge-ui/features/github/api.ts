import { apiRequest } from '@/lib/api';
import type {
  GitHubConnection,
  GitHubStatus,
  ProjectRepository,
  RepositoryPage,
  Snapshot,
  SnapshotFileContent,
  SnapshotFileMeta,
  SnapshotTree,
} from '@/lib/github';

const enc = encodeURIComponent;
const ws = (id: string) => `/workspaces/${enc(id)}/github`;
const snap = (id: string) => `/snapshots/${enc(id)}`;

export const githubApi = {
  status: (signal?: AbortSignal) => apiRequest<GitHubStatus>('/github/status', { signal }),
  connections: (workspaceId: string, signal?: AbortSignal) =>
    apiRequest<GitHubConnection[]>(`${ws(workspaceId)}/connections`, { signal }),
  startConnect: (workspaceId: string) =>
    apiRequest<{ authorize_url: string; expires_at: string }>(`${ws(workspaceId)}/connect`, { method: 'POST' }),
  disconnect: (workspaceId: string, connectionId: string) =>
    apiRequest<GitHubConnection>(`${ws(workspaceId)}/connections/${enc(connectionId)}`, { method: 'DELETE' }),
  repositories: (workspaceId: string, connectionId: string, page = 1, perPage = 30, signal?: AbortSignal) =>
    apiRequest<RepositoryPage>(`${ws(workspaceId)}/connections/${enc(connectionId)}/repositories`, {
      query: { page: String(page), per_page: String(perPage) },
      signal,
    }),
  projectRepository: (projectId: string, signal?: AbortSignal) =>
    apiRequest<ProjectRepository | null>(`/projects/${enc(projectId)}/repository`, { signal }),
  linkRepository: (projectId: string, body: { connection_id: string; repository_id: number; replace?: boolean; auto_ingest?: boolean }) =>
    apiRequest<ProjectRepository>(`/projects/${enc(projectId)}/repository`, { method: 'PUT', body }),
  updateRepository: (projectId: string, body: { auto_ingest: boolean }) =>
    apiRequest<ProjectRepository>(`/projects/${enc(projectId)}/repository`, { method: 'PATCH', body }),
  unlinkRepository: (projectId: string) =>
    apiRequest<void>(`/projects/${enc(projectId)}/repository`, { method: 'DELETE' }),
  snapshots: (projectId: string, signal?: AbortSignal) =>
    apiRequest<Snapshot[]>(`/projects/${enc(projectId)}/repository/snapshots`, { signal }),
  requestSnapshot: (projectId: string, branch?: string) =>
    apiRequest<Snapshot>(`/projects/${enc(projectId)}/repository/snapshots`, {
      method: 'POST',
      body: branch ? { branch } : {},
    }),
  snapshot: (id: string, signal?: AbortSignal) => apiRequest<Snapshot>(snap(id), { signal }),
  retrySnapshot: (id: string) => apiRequest<Snapshot>(`${snap(id)}/retry`, { method: 'POST' }),
  tree: (id: string, path = '', signal?: AbortSignal, page: { after?: string | null; limit?: number } = {}) => {
    const query: Record<string, string> = {
      ...(path ? { path } : {}),
      ...(page.after ? { after: page.after } : {}),
      ...(page.limit ? { limit: String(page.limit) } : {}),
    };
    return apiRequest<SnapshotTree>(`${snap(id)}/tree`, { query: Object.keys(query).length ? query : undefined, signal });
  },
  files: (id: string, opts: { prefix?: string; after?: string; limit?: number } = {}, signal?: AbortSignal) =>
    apiRequest<SnapshotFileMeta[]>(`${snap(id)}/files`, {
      query: {
        ...(opts.prefix ? { prefix: opts.prefix } : {}),
        ...(opts.after ? { after: opts.after } : {}),
        limit: String(opts.limit ?? 200),
      },
      signal,
    }),
  file: (id: string, path: string, signal?: AbortSignal) =>
    apiRequest<SnapshotFileContent>(`${snap(id)}/file`, { query: { path }, signal }),
};
