/**
 * Thin typed client for forge-api. All requests go to the same origin (`/api/...`), which
 * Next.js proxies to forge-api; credentials are the httpOnly session cookie (Phase 2).
 * The UI never holds API keys or GitHub tokens.
 */

export const API_BASE = '/api/v1';

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

export interface HealthResponse {
  status: 'ok';
  api_version: string;
  control_version: string;
}

type FetchLike = typeof fetch;

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'DELETE';
  body?: unknown;
  signal?: AbortSignal;
  fetchImpl?: FetchLike;
}

export async function apiRequest<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  if (!path.startsWith('/') || path.includes('://')) {
    throw new ApiError('Invalid API path', 0);
  }
  const doFetch = opts.fetchImpl ?? fetch;
  const method = opts.method ?? 'GET';
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (method !== 'GET') {
    // Custom header required by forge-api on state-changing requests (CSRF defence, Phase 2).
    headers['X-Forge-Request'] = '1';
  }
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json';

  const res = await doFetch(`${API_BASE}${path}`, {
    method,
    headers,
    credentials: 'same-origin',
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
    signal: opts.signal,
  });

  if (!res.ok) {
    let detail = res.statusText || `HTTP ${res.status}`;
    try {
      const data = (await res.json()) as { detail?: unknown };
      if (typeof data.detail === 'string') detail = data.detail;
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(detail, res.status);
  }
  return (await res.json()) as T;
}

export function getHealth(opts: Omit<RequestOptions, 'method' | 'body'> = {}): Promise<HealthResponse> {
  return apiRequest<HealthResponse>('/health', opts);
}
