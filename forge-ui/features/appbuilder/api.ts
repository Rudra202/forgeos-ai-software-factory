import { API_BASE, ApiError, apiRequest, parseErrorDetail, type Project } from '@/lib/api';
import {
  filenameFromDisposition,
  type AppListItem,
  type Approval,
  type AppState,
  type BuilderStatus,
  type EventsPage,
  type PreviewOut,
  type VersionDetail,
  type VersionSummary,
} from '@/lib/appbuilder';

const app = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/app`;

export const appBuilderApi = {
  status: (signal?: AbortSignal) => apiRequest<BuilderStatus>('/app-builder/status', { signal }),
  list: (signal?: AbortSignal) => apiRequest<AppListItem[]>('/app-builder/apps', { signal }),
  create: (body: { workspace_id: string; name: string; prompt: string; provider?: string; model?: string }) =>
    apiRequest<{ project: Project; version: VersionSummary }>('/app-builder/apps', { method: 'POST', body }),
  get: (projectId: string, signal?: AbortSignal) => apiRequest<AppState>(app(projectId), { signal }),
  version: (projectId: string, version: number, signal?: AbortSignal) =>
    apiRequest<VersionDetail>(`${app(projectId)}/versions/${version}`, { signal }),
  /** `from_version` builds on an earlier succeeded version; `base_version` must be the current version. */
  requestChange: (projectId: string, body: { prompt: string; base_version: number | null; from_version?: number; provider?: string; model?: string }) =>
    apiRequest<VersionSummary>(`${app(projectId)}/versions`, { method: 'POST', body }),
  restore: (projectId: string, version: number, baseVersion: number) =>
    apiRequest<VersionSummary>(`${app(projectId)}/versions/${version}/restore`, {
      method: 'POST',
      body: { base_version: baseVersion },
    }),
  events: (projectId: string, version: number, after: number, signal?: AbortSignal) =>
    apiRequest<EventsPage>(`${app(projectId)}/versions/${version}/events`, {
      query: { after: String(after), limit: '200' },
      signal,
    }),
  /** Re-run a failed/cancelled latest build as a NEW version, optionally with another provider/model. */
  rebuild: (projectId: string, version: number, body: { provider?: string; model?: string }) =>
    apiRequest<VersionSummary>(`${app(projectId)}/versions/${version}/rebuild`, { method: 'POST', body }),
  /** Sign-off only: records the decision, never runs, previews or deploys the generated code. */
  decide: (projectId: string, version: number, body: { decision: 'approved' | 'changes_requested'; note?: string; expected?: Approval['decision'] }) =>
    apiRequest<Approval>(`${app(projectId)}/versions/${version}/approval`, { method: 'POST', body }),
  cancel: (projectId: string, version: number) =>
    apiRequest<VersionSummary>(`${app(projectId)}/versions/${version}/cancel`, { method: 'POST' }),
  preview: (projectId: string, signal?: AbortSignal) => apiRequest<PreviewOut | null>(`${app(projectId)}/preview`, { signal }),
  startPreview: (projectId: string, version: number) =>
    apiRequest<PreviewOut>(`${app(projectId)}/versions/${version}/preview`, { method: 'POST' }),
  stopPreview: (projectId: string) => apiRequest<PreviewOut>(`${app(projectId)}/preview`, { method: 'DELETE' }),

  /** Fetch a version's ZIP (session cookie) so failures can be reported instead of a broken download. */
  async downloadZip(projectId: string, version: number, fetchImpl: typeof fetch = fetch): Promise<{ blob: Blob; filename: string }> {
    let res: Response;
    try {
      res = await fetchImpl(`${API_BASE}${app(projectId)}/versions/${version}/download`, {
        credentials: 'same-origin',
        headers: { Accept: 'application/zip' },
      });
    } catch {
      throw new ApiError('Cannot reach the ForgeOS API', 0);
    }
    if (!res.ok) {
      let message = res.statusText || `HTTP ${res.status}`;
      try {
        message = parseErrorDetail(((await res.json()) as { detail?: unknown }).detail, message).message;
      } catch {
        /* non-JSON body */
      }
      throw new ApiError(message, res.status);
    }
    const blob = await res.blob();
    return { blob, filename: filenameFromDisposition(res.headers.get('Content-Disposition'), `app-v${version}.zip`) };
  },
};
