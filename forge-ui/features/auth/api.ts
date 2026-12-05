import { apiRequest, type User } from '@/lib/api';

export const authApi = {
  me: (signal?: AbortSignal) => apiRequest<User>('/auth/me', { signal }),
  register: (body: { email: string; password: string; display_name: string }) =>
    apiRequest<User>('/auth/register', { method: 'POST', body }),
  login: (body: { email: string; password: string }) => apiRequest<User>('/auth/login', { method: 'POST', body }),
  logout: () => apiRequest<void>('/auth/logout', { method: 'POST' }),
  logoutAll: () => apiRequest<void>('/auth/logout-all', { method: 'POST' }),
};
