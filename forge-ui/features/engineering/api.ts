import { apiRequest } from '@/lib/api';
import type {
  ApprovalRecord,
  FileDiff,
  FindingPage,
  History,
  Job,
  Patch,
  PatchSummary,
  Plan,
  PlanSummary,
  Task,
  TaskSummary,
  ValidationResult,
} from '@/lib/engineering';
import { selectionBody, type ProviderSelection } from '@/lib/aiProviders';

const enc = encodeURIComponent;
const t = (id: string) => `/engineering-tasks/${enc(id)}`;

export const engineeringApi = {
  list: (projectId: string, signal?: AbortSignal) =>
    apiRequest<TaskSummary[]>(`/projects/${enc(projectId)}/engineering-tasks`, { signal }),
  create: (projectId: string, body: { title: string; description: string; client_request_id: string }) =>
    apiRequest<Task>(`/projects/${enc(projectId)}/engineering-tasks`, { method: 'POST', body }),
  get: (id: string, signal?: AbortSignal) => apiRequest<Task>(t(id), { signal }),
  update: (id: string, body: { title?: string; description?: string; expected_version: number }) =>
    apiRequest<Task>(t(id), { method: 'PATCH', body }),
  requestPlan: (id: string, body: { expected_version: number; client_request_id: string }, selection: ProviderSelection | null = null) =>
    apiRequest<Job>(`${t(id)}/plans`, { method: 'POST', body: { ...body, ...selectionBody(selection) } }),
  plans: (id: string, signal?: AbortSignal) => apiRequest<PlanSummary[]>(`${t(id)}/plans`, { signal }),
  plan: (id: string, version: number, signal?: AbortSignal) => apiRequest<Plan>(`${t(id)}/plans/${version}`, { signal }),
  requestPatch: (id: string, body: { plan_version: number; client_request_id: string }, selection: ProviderSelection | null = null) =>
    apiRequest<Job>(`${t(id)}/patches`, { method: 'POST', body: { ...body, ...selectionBody(selection) } }),
  patches: (id: string, signal?: AbortSignal) => apiRequest<PatchSummary[]>(`${t(id)}/patches`, { signal }),
  patch: (id: string, version: number, signal?: AbortSignal) => apiRequest<Patch>(`${t(id)}/patches/${version}`, { signal }),
  diff: (id: string, version: number, path: string, signal?: AbortSignal) =>
    apiRequest<FileDiff>(`${t(id)}/patches/${version}/diff`, { query: { path }, signal }),
  revise: (id: string, version: number, files: { path: string; change_type: string; content: string | null }[]) =>
    apiRequest<{ patch_version: number; job: Job }>(`${t(id)}/patches/${version}/revisions`, { method: 'POST', body: { files } }),
  review: (id: string, version: number, after?: number | null, signal?: AbortSignal) =>
    apiRequest<FindingPage>(`${t(id)}/patches/${version}/review`, {
      query: { limit: '100', ...(after != null ? { after: String(after) } : {}) },
      signal,
    }),
  rerunReview: (id: string, version: number, selection: ProviderSelection | null = null) =>
    apiRequest<Job>(`${t(id)}/patches/${version}/review`, { method: 'POST', ...(selection ? { body: selectionBody(selection) } : {}) }),
  validation: (id: string, version: number, signal?: AbortSignal) =>
    apiRequest<ValidationResult[]>(`${t(id)}/patches/${version}/validation`, { signal }),
  approve: (id: string, body: { plan_version: number; patch_version: number; comment: string }) =>
    apiRequest<ApprovalRecord>(`${t(id)}/approve`, { method: 'POST', body }),
  reject: (id: string, body: { plan_version: number; patch_version: number; comment: string }) =>
    apiRequest<ApprovalRecord>(`${t(id)}/reject`, { method: 'POST', body }),
  cancel: (id: string) => apiRequest<Task>(`${t(id)}/cancel`, { method: 'POST' }),
  /** Retry a failed job; for a paused job (resumable checkpoint) this resumes it, optionally with another provider. */
  retryJob: (id: string, jobId: string, selection: ProviderSelection | null = null) =>
    apiRequest<Job>(`${t(id)}/jobs/${enc(jobId)}/retry`, { method: 'POST', ...(selection ? { body: selectionBody(selection) } : {}) }),
  history: (id: string, signal?: AbortSignal) => apiRequest<History>(`${t(id)}/history`, { signal }),
};
