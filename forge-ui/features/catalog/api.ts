import { apiRequest, type Agent, type Platform, type Workflow } from '@/lib/api';

export const catalogApi = {
  agents: (signal?: AbortSignal) => apiRequest<Agent[]>('/agents', { signal }),
  workflows: (signal?: AbortSignal) => apiRequest<Workflow[]>('/workflows', { signal }),
  platform: (signal?: AbortSignal) => apiRequest<Platform>('/platform', { signal }),
};
