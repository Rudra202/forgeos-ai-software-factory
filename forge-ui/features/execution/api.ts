import { apiRequest } from '@/lib/api';
import type { Application, ApplicationDetail, Capabilities, ExecutionJob, LogLine, Policy, WorkingCopy } from '@/lib/execution';

const enc = encodeURIComponent;
const t = (id: string) => `/engineering-tasks/${enc(id)}`;

export const executionApi = {
  capabilities: (signal?: AbortSignal) => apiRequest<Capabilities>('/execution/capabilities', { signal }),
  policy: (projectId: string, signal?: AbortSignal) => apiRequest<Policy>(`/projects/${enc(projectId)}/execution-policy`, { signal }),
  workingCopy: (taskId: string, signal?: AbortSignal) => apiRequest<WorkingCopy | null>(`${t(taskId)}/working-copy`, { signal }),
  createWorkingCopy: (taskId: string) => apiRequest<{ id: string }>(`${t(taskId)}/working-copy`, { method: 'POST' }),
  discardWorkingCopy: (taskId: string) => apiRequest<void>(`${t(taskId)}/working-copy/discard`, { method: 'POST' }),
  applications: (taskId: string, signal?: AbortSignal) => apiRequest<Application[]>(`${t(taskId)}/applications`, { signal }),
  application: (taskId: string, id: string, signal?: AbortSignal) =>
    apiRequest<ApplicationDetail>(`${t(taskId)}/applications/${enc(id)}`, { signal }),
  apply: (taskId: string, body: { patch_version: number; patch_digest: string; confirm: 'apply'; client_request_id: string }) =>
    apiRequest<{ application: Application; job: ExecutionJob | null }>(`${t(taskId)}/applications`, { method: 'POST', body }),
  rollback: (taskId: string, applicationId: string) =>
    apiRequest<{ job: ExecutionJob }>(`${t(taskId)}/applications/${enc(applicationId)}/rollback`, {
      method: 'POST',
      body: { confirm: 'rollback' },
    }),
  run: (taskId: string, body: { command: string; client_request_id: string }) =>
    apiRequest<ExecutionJob>(`${t(taskId)}/executions`, { method: 'POST', body }),
  jobs: (taskId: string, signal?: AbortSignal) => apiRequest<ExecutionJob[]>(`${t(taskId)}/executions`, { signal }),
  logs: (taskId: string, jobId: string, signal?: AbortSignal) =>
    apiRequest<{ logs: LogLine[]; next_after: number | null }>(`${t(taskId)}/executions/${enc(jobId)}/logs`, {
      query: { limit: '500' },
      signal,
    }),
  cancel: (taskId: string, jobId: string) => apiRequest<ExecutionJob>(`${t(taskId)}/executions/${enc(jobId)}/cancel`, { method: 'POST' }),
  retry: (taskId: string, jobId: string) => apiRequest<ExecutionJob>(`${t(taskId)}/executions/${enc(jobId)}/retry`, { method: 'POST' }),
};
