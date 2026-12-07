/**
 * Thin typed client for forge-api. All requests go to the same origin (`/api/...`), which
 * Next.js proxies to forge-api server-side. Authentication is the httpOnly session cookie;
 * the UI never holds API keys, tokens or database credentials.
 */

export const API_BASE = '/api/v1';

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly fieldErrors: Record<string, string> = {},
    /** Seconds from the response's Retry-After header (e.g. 429 rate limits), when present. */
    readonly retryAfterSeconds?: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

type FetchLike = typeof fetch;

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  query?: Record<string, string>;
  signal?: AbortSignal;
  fetchImpl?: FetchLike;
}

interface ValidationIssue {
  loc?: unknown[];
  msg?: string;
}

/** Turn FastAPI's 422 payload into a readable message plus per-field messages. */
export function parseErrorDetail(detail: unknown, fallback: string): { message: string; fields: Record<string, string> } {
  if (typeof detail === 'string') return { message: detail, fields: {} };
  if (Array.isArray(detail)) {
    const fields: Record<string, string> = {};
    for (const issue of detail as ValidationIssue[]) {
      const field = issue.loc?.[issue.loc.length - 1];
      if (typeof field === 'string' && issue.msg && !fields[field]) {
        fields[field] = issue.msg.replace(/^Value error, /, '');
      }
    }
    const first = Object.entries(fields)[0];
    return { message: first ? `${first[0]}: ${first[1]}` : fallback, fields };
  }
  return { message: fallback, fields: {} };
}

/** Parse a Retry-After header: delay-seconds or an HTTP date. Returns whole seconds (≥ 0), or undefined. */
export function parseRetryAfter(value: string | null, now: number = Date.now()): number | undefined {
  if (!value) return undefined;
  const trimmed = value.trim();
  if (/^\d+$/.test(trimmed)) return Number(trimmed);
  // HTTP dates name the day/month ("Sat, 05 Dec 2026 10:00:45 GMT"); without this check Date.parse
  // would accept junk such as "-5" as a year.
  if (!/[a-z]/i.test(trimmed)) return undefined;
  const date = Date.parse(trimmed);
  return Number.isNaN(date) ? undefined : Math.max(0, Math.ceil((date - now) / 1000));
}

/** Message for a failed action: the API's detail, plus when to retry if the API said so (429 / Retry-After). */
export function actionErrorMessage(err: ApiError): string {
  if (err.status === 429 && err.retryAfterSeconds !== undefined) {
    return `${err.message} Try again in ${err.retryAfterSeconds} s.`;
  }
  return err.message;
}

export async function apiRequest<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  if (!path.startsWith('/') || path.startsWith('//') || path.includes('://')) {
    throw new ApiError('Invalid API path', 0);
  }
  const doFetch = opts.fetchImpl ?? fetch;
  const method = opts.method ?? 'GET';
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (method !== 'GET') {
    // Required by forge-api on every state-changing request (CSRF defence).
    headers['X-Forge-Request'] = '1';
  }
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
  const qs = opts.query ? `?${new URLSearchParams(opts.query).toString()}` : '';

  let res: Response;
  try {
    res = await doFetch(`${API_BASE}${path}${qs}`, {
      method,
      headers,
      credentials: 'same-origin',
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      signal: opts.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err;
    throw new ApiError('Cannot reach the ForgeOS API', 0);
  }

  if (!res.ok) {
    const fallback = res.statusText || `HTTP ${res.status}`;
    let parsed = { message: fallback, fields: {} as Record<string, string> };
    try {
      parsed = parseErrorDetail(((await res.json()) as { detail?: unknown }).detail, fallback);
    } catch {
      /* non-JSON error body (e.g. proxy error) */
    }
    throw new ApiError(parsed.message, res.status, parsed.fields, parseRetryAfter(res.headers.get('Retry-After')));
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// ---- Types mirroring forge-api schemas -------------------------------------------------------

export type Role = 'owner' | 'editor' | 'viewer';

export interface HealthResponse {
  status: 'ok';
  api_version: string;
  control_version: string;
  database: 'ok' | 'unavailable' | 'not_configured';
}

export interface User {
  id: string;
  email: string;
  display_name: string;
  created_at: string;
}

export interface Workspace {
  id: string;
  name: string;
  description: string;
  owner_id: string;
  role: Role;
  project_count: number | null;
  created_at: string;
  updated_at: string;
}

export interface Member {
  user_id: string;
  email: string;
  display_name: string;
  role: Role;
}

export interface Project {
  id: string;
  workspace_id: string;
  name: string;
  description: string;
  status: 'active' | 'archived';
  role: Role;
  created_at: string;
  updated_at: string;
}

export interface AuditEntry {
  id: number;
  action: string;
  actor_id: string | null;
  target_type: string | null;
  target_id: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface Agent {
  key: string;
  name: string;
  description: string;
  capabilities: string[];
  required_tools: string[];
  version: string;
  /** How the agent uses the model gateway (absent on older APIs). */
  ai_mode?: 'model' | 'model_reasoning' | 'runner';
}

export interface WorkflowStep {
  key: string;
  title: string;
  agent_key: string;
  requires_approval: boolean;
  on_error: string;
  max_retries: number;
}

export type RunStatus = 'queued' | 'running' | 'waiting_for_approval' | 'completed' | 'failed' | 'cancelled' | 'rejected';
export type StepStatus =
  | 'pending'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'skipped'
  | 'awaiting_approval'
  | 'approved'
  | 'rejected'
  | 'cancelled'
  | 'interrupted';

export interface RunSummary {
  id: string;
  project_id: string;
  workflow_key: string;
  task: string;
  status: RunStatus;
  provider: string;
  provider_simulated: boolean;
  error: string | null;
  created_by: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  /** Times POST /runs/{id}/retry resumed this run (migration 0003). */
  retry_count: number;
  last_retried_at: string | null;
}

/** Snapshot of what the engine handed the agent (migration 0003); earlier outputs are referenced, not copied. */
export interface StepInput {
  params: Record<string, unknown>;
  previous_steps: { step_key: string; status: string }[];
}

export interface RunStep {
  id: string;
  position: number;
  step_key: string;
  agent_key: string;
  title: string;
  requires_approval: boolean;
  status: StepStatus;
  attempts: number;
  summary: string | null;
  /** Null for steps not started yet and for steps of runs created before migration 0003. */
  input: StepInput | null;
  output: Record<string, unknown> | null;
  error: string | null;
  simulated: boolean;
  started_at: string | null;
  finished_at: string | null;
}

export interface ApprovalRecord {
  step_key: string;
  decision: 'approved' | 'rejected';
  comment: string;
  user_id: string;
  user_display_name: string;
  created_at: string;
}

export interface RunDecision {
  task_type: string;
  complexity: string;
  risk: string;
  suggested_agents: string[];
  rationale: string;
  source: string;
  confidence: number;
  simulated: boolean;
}

export interface RunDetail extends RunSummary {
  workflow_version: string;
  current_step_index: number;
  decision: RunDecision | null;
  cancel_requested: boolean;
  /** Total retries the API allows for one run (compare with `retry_count`). */
  retry_limit: number;
  role: Role;
  steps: RunStep[];
  approvals: ApprovalRecord[];
}

export interface RunEvent {
  id: number;
  step_key: string | null;
  level: 'debug' | 'info' | 'warning' | 'error';
  message: string;
  created_at: string;
}

export interface Workflow {
  key: string;
  name: string;
  description: string;
  version: string;
  steps: WorkflowStep[];
}

export interface Platform {
  llm_provider: string;
  llm_simulated: boolean;
  llm_fallback_reason: string | null;
  /** Provider asked for in configuration, model in use (null on mock), and whether patch generation calls the model. */
  llm_requested?: string;
  llm_model?: string | null;
  ai_patch_generation?: boolean;
  decision_engine: string;
  decision_simulated: boolean;
  decision_fallback_reason: string | null;
  execution_mode: string;
  executes_code: boolean;
  execution_note: string;
}

/** `GET /runs`: a run in any project of the caller's workspaces (membership-scoped, newest first). */
export interface RunFeedItem extends RunSummary {
  project_name: string;
  workspace_id: string;
  workspace_name: string;
  /** The step at `current_step_index` while queued/running/waiting_for_approval; null for finished runs. */
  current_step: { step_key: string; title: string; agent_key: string; status: StepStatus } | null;
}

/** One live step of an agent (from workflow runs only). */
export interface AgentActiveStep {
  run_id: string;
  project_id: string;
  project_name: string;
  workflow_key: string;
  step_key: string;
  step_title: string;
  status: 'running' | 'awaiting_approval';
  since: string | null;
}

/**
 * `GET /agents/activity`. Derived ONLY from workflow-run steps (`source: "workflow_runs"`). Agents that work inside
 * repository-analysis or engineering jobs are not tracked per agent: no activity here means "not recorded", not "idle".
 */
export interface AgentActivity {
  window_days: number;
  source: 'workflow_runs';
  generated_at: string;
  agents: {
    agent_key: string;
    active: AgentActiveStep[];
    /** Finished step runs in the window, by step status. */
    counts: Partial<Record<StepStatus, number>>;
    last_activity_at: string | null;
  }[];
}

export function getHealth(opts: Pick<RequestOptions, 'signal' | 'fetchImpl'> = {}): Promise<HealthResponse> {
  return apiRequest<HealthResponse>('/health', opts);
}
