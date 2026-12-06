import { apiRequest } from '@/lib/api';
import type { Analysis, FindingPage, SectionKey } from '@/lib/intelligence';

const enc = encodeURIComponent;

export const intelligenceApi = {
  start: (snapshotId: string) => apiRequest<Analysis>(`/snapshots/${enc(snapshotId)}/analyses`, { method: 'POST' }),
  list: (projectId: string, signal?: AbortSignal, before?: string) =>
    apiRequest<Analysis[]>(`/projects/${enc(projectId)}/analyses`, { query: before ? { before } : undefined, signal }),
  get: (id: string, signal?: AbortSignal) => apiRequest<Analysis>(`/analyses/${enc(id)}`, { signal }),
  retry: (id: string) => apiRequest<Analysis>(`/analyses/${enc(id)}/retry`, { method: 'POST' }),
  findings: (id: string, opts: { section?: SectionKey; after?: number | null; limit?: number } = {}, signal?: AbortSignal) =>
    apiRequest<FindingPage>(`/analyses/${enc(id)}/findings`, {
      query: {
        ...(opts.section ? { section: opts.section } : {}),
        ...(opts.after != null ? { after: String(opts.after) } : {}),
        limit: String(opts.limit ?? 100),
      },
      signal,
    }),
};
