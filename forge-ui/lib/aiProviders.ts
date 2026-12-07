/**
 * AI provider selection (Phase 2, Contract C/D): GET /ai/providers, POST /ai/providers/{key}/test.
 * Shared by engineering tasks and App Builder. Keys are never part of any request or response.
 */
import { apiRequest } from '@/lib/api';

export type FreeTier = 'verified' | 'attested' | 'unverified';

export interface ProviderInfo {
  key: string;
  label: string;
  configured: boolean;
  models: string[];
  default_model: string;
  free_tier: FreeTier;
  note: string | null;
}

export interface ServerDefault {
  mode: 'real' | 'mock';
  provider: string;
  model: string | null;
}

export interface ProvidersResponse {
  providers: ProviderInfo[];
  default: ServerDefault;
  /** False when the server has no provider pool: per-request selection is refused (409). */
  selection_available: boolean;
}

export type ConnectionKind =
  | 'ok' | 'auth' | 'permission' | 'not_found' | 'rate_limit' | 'timeout' | 'unavailable' | 'paid_blocked'
  | 'not_configured' | 'error';

export interface ConnectionTest {
  provider: string;
  ok: boolean;
  kind: ConnectionKind | string;
  message: string;
  latency_ms: number;
  model: string;
  free_tier: FreeTier;
}

/** A per-job choice; `null` means "server default". */
export interface ProviderSelection {
  provider: string;
  model: string | null;
}

const enc = encodeURIComponent;

export const aiProvidersApi = {
  list: (signal?: AbortSignal) => apiRequest<ProvidersResponse>('/ai/providers', { signal }),
  test: (key: string, model: string | null) =>
    apiRequest<ConnectionTest>(`/ai/providers/${enc(key)}/test`, { method: 'POST', body: model ? { model } : {} }),
};

/** Request-body fields for plan/patch/review/retry: empty for the server default. */
export function selectionBody(selection: ProviderSelection | null): { provider?: string; model?: string } {
  if (!selection) return {};
  return selection.model ? { provider: selection.provider, model: selection.model } : { provider: selection.provider };
}

export const FREE_TIER_LABELS: Record<FreeTier, string> = {
  verified: 'Free tier verified',
  attested: 'Free tier attested',
  unverified: 'Free tier unverified',
};

export function freeTierTone(tier: FreeTier): 'green' | 'amber' | 'red' {
  return tier === 'verified' ? 'green' : tier === 'attested' ? 'amber' : 'red';
}

const CONNECTION_LABELS: Record<string, string> = {
  ok: 'Connected',
  auth: 'Invalid or missing API key',
  permission: 'Key lacks permission',
  not_found: 'Model not available',
  rate_limit: 'Rate limited, try later',
  timeout: 'Timed out',
  unavailable: 'Provider unavailable',
  paid_blocked: 'Blocked: not a free model',
  not_configured: 'Not configured on the server',
  error: 'Connection failed',
  // Model-call failure kinds that can pause a job (ProviderError kinds).
  invalid_output: 'Invalid model output',
  truncated: 'Model output truncated',
  too_large: 'Request too large for the model',
  server: 'Provider server error',
  invalid_request: 'Request rejected by the provider',
  refusal: 'Model refused',
};

export function connectionLabel(kind: string): string {
  return CONNECTION_LABELS[kind] ?? 'Connection failed';
}

/** Transient, retryable failures: worth trying again later, so a warning, not an error. */
const RETRYABLE_KINDS = new Set(['rate_limit', 'timeout', 'unavailable', 'server']);

/** ok → green; retryable (rate limit, timeout, unavailable, server) → amber; auth/permission/paid/config/other → red. */
export function connectionTone(result: Pick<ConnectionTest, 'ok' | 'kind'>): 'green' | 'amber' | 'red' {
  if (result.ok) return 'green';
  return RETRYABLE_KINDS.has(result.kind) ? 'amber' : 'red';
}

export function defaultLabel(d: ServerDefault): string {
  const model = d.model ? `/${d.model}` : '';
  return d.mode === 'mock' ? `Server default: ${d.provider}${model} (SIMULATED, no real model)` : `Server default: ${d.provider}${model}`;
}

/** Short form for dense places (the header menu): provider display name, model without its vendor prefix, "(default)".
 *  e.g. "Groq · gpt-oss-120b (default)". Simulated defaults stay explicit. The full `defaultLabel` is the tooltip. */
export function compactDefaultLabel(d: ServerDefault, providers: readonly Pick<ProviderInfo, 'key' | 'label'>[] = []): string {
  if (d.mode === 'mock') return 'Simulated (no real model)';
  const name = providers.find((p) => p.key === d.provider)?.label ?? d.provider;
  const model = d.model ? ` · ${d.model.split('/').pop()}` : '';
  return `${name}${model} (default)`;
}

/** Keep a selection only while its provider is still offered and configured; a stale model falls back to the default. */
export function normalizeSelection(selection: ProviderSelection | null, data: ProvidersResponse | null): ProviderSelection | null {
  if (!selection || !data || !data.selection_available) return null;
  const info = data.providers.find((p) => p.key === selection.provider);
  if (!info || !info.configured) return null;
  return { provider: info.key, model: selection.model && info.models.includes(selection.model) ? selection.model : info.default_model };
}

/** A job that paused on a model failure and can resume (completed steps are not re-run). */
export interface JobCheckpoint {
  failed_step?: string | null;
  error_kind?: string | null;
  resumable?: boolean | null;
  provider?: string | null;
  model?: string | null;
}

export function isPausedJob(job: { status: string; checkpoint?: JobCheckpoint | null }): boolean {
  return job.status === 'failed' && job.checkpoint?.resumable === true;
}

export function pausedMessage(checkpoint: JobCheckpoint, stepTitle?: string): string {
  const step = stepTitle ?? checkpoint.failed_step ?? 'a step';
  const by = checkpoint.provider ? ` on ${checkpoint.provider}${checkpoint.model ? `/${checkpoint.model}` : ''}` : '';
  const why = checkpoint.error_kind ? ` (${connectionLabel(checkpoint.error_kind).toLowerCase()})` : '';
  return `Paused: the model call for "${step}" failed${by}${why}. Choose a provider and resume. Completed steps are kept and do not run again.`;
}

/** Where the shared selection applies. Registry workflow runs take no selection: they use the server default. */
export const SELECTION_SCOPE_NOTE =
  'Your selection applies to new engineering jobs and App Builder builds. Workflow runs use the server default.';

export function workflowRunsProviderText(providers: ProvidersResponse | null): string {
  if (!providers) return 'Workflow runs use the server default provider.';
  return `Workflow runs use the server default: ${defaultLabel(providers.default).replace(/^Server default: /, '')}.`;
}
