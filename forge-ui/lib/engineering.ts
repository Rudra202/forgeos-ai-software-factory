import type { JobCheckpoint, ProviderSelection } from '@/lib/aiProviders';

/**
 * Types mirroring forge-api's engineering schemas, plus pure presentation helpers (unit-tested).
 * Proposals are never applied by ForgeOS; repository-derived text is always rendered as plain text.
 */

import type { Role } from './api';

export type TaskStatus =
  | 'draft'
  | 'planning'
  | 'awaiting_review'
  | 'changes_proposed'
  | 'awaiting_approval'
  | 'approved'
  | 'rejected'
  | 'cancelled';

export interface Job {
  id: string;
  kind: 'plan' | 'patch' | 'review' | string;
  workflow_key: string;
  status: 'queued' | 'running' | 'completed' | 'failed' | string;
  stage: string | null;
  progress: number;
  attempts: number;
  error: string | null;
  plan_version: number | null;
  patch_version: number | null;
  steps: Record<string, { title: string; status: string; summary?: string; error?: string | null; simulated?: boolean; reasoning?: StepReasoning }>;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  /** Provider/model chosen for this job; null = server default. */
  selection?: ProviderSelection | null;
  /** Set when the job paused on a model failure (status 'failed', stage 'awaiting_provider'). */
  checkpoint?: JobCheckpoint | null;
}

export interface ApprovalRecord {
  id: string;
  decision: 'approved' | 'rejected';
  plan_version: number;
  patch_version: number;
  patch_digest: string;
  comment: string;
  decided_by: string | null;
  decided_at: string;
  invalidated_at: string | null;
  invalidated_reason: string | null;
}

export interface TaskSummary {
  id: string;
  project_id: string;
  title: string;
  status: TaskStatus;
  version: number;
  current_plan_version: number | null;
  current_patch_version: number | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface Task extends TaskSummary {
  description: string;
  cancelled_at: string | null;
  role: Role;
  project_status: 'active' | 'archived';
  /** False when the project has no completed repository snapshot: planning is refused until one is ingested. */
  snapshot_available?: boolean;
  active_job: Job | null;
  latest_job: Job | null;
  decision: ApprovalRecord | null;
}

export interface Requirement {
  key: string;
  kind: string;
  origin: 'explicit' | 'inferred';
  text: string;
  source: Record<string, unknown>;
}

export interface EvidenceRef {
  path: string;
  line_start: number | null;
  line_end: number | null;
  analysis_type: string;
  explanation: string;
}

export interface PlanStep {
  key: string;
  position: number;
  title: string;
  layer: string;
  complexity: 'low' | 'medium' | 'high';
  requirement_keys: string[];
  depends_on: string[];
  files: string[];
  risks: string[];
  tests: { path: string | null; action: string; covers: string }[];
  completion_criteria: string[];
  dependency_evidence: EvidenceRef[];
}

export interface FileChange {
  path: string;
  change_type: 'add' | 'modify' | 'delete';
  reason: string;
  expected_change: string;
  requirement_keys: string[];
  unit_keys: string[];
  depends_on: string[];
  risks: string[];
  expected_tests: string[];
  evidence: EvidenceRef[];
  inspected: boolean;
}

export interface PlanReviewFinding {
  severity: Severity;
  status: 'confirmed' | 'potential';
  title: string;
  detail: string;
  ref: string | null;
}

export interface PlanSummary {
  version: number;
  snapshot_id: string | null;
  commit_sha: string;
  task_version: number;
  engine_version: string;
  created_at: string;
  current: boolean;
  file_changes: number;
  requirements: number;
}

export interface Plan extends PlanSummary {
  summary: string;
  requirements_list: Requirement[];
  steps: PlanStep[];
  relevant_files: { path: string; score: number; reasons: string[]; inspected: boolean; evidence: EvidenceRef[] }[];
  file_changes_list: FileChange[];
  rejected_paths: { path: string; reason: string }[];
  test_requirements: unknown[];
  plan_review: PlanReviewFinding[];
}

export interface PatchSummary {
  version: number;
  plan_version: number | null;
  parent_version: number | null;
  generator: 'ai' | 'placeholder' | 'manual';
  simulated: boolean;
  summary: string;
  digest: string;
  base_commit_sha: string;
  review_status: string;
  created_at: string;
  current: boolean;
  file_count: number;
  additions: number;
  deletions: number;
}

export interface PatchFile {
  path: string;
  change_type: 'add' | 'modify' | 'delete';
  base_sha256: string | null;
  new_sha256: string | null;
  line_ending: string;
  additions: number;
  deletions: number;
  reason: string;
  requirement_keys: string[];
  unit_keys: string[];
  diff: string;
  diff_truncated: boolean;
}

export type CheckStatus = 'passed' | 'failed' | 'warning' | 'skipped' | 'blocked';

export interface ValidationResult {
  kind: string;
  status: CheckStatus;
  summary: string;
  details: Record<string, unknown>;
  executed_code: boolean;
}

export interface Freshness {
  status: 'current' | 'compatible' | 'stale';
  reason: string;
  conflicts: { path: string; problem: string }[];
  latest_commit_sha?: string;
}

export interface Patch extends PatchSummary {
  notes: string[];
  rejected: { path: string; reason: string }[];
  files: PatchFile[];
  validation: ValidationResult[];
  review_counts: Partial<Record<Severity, number>>;
  freshness: Freshness;
}

export type Severity = 'critical' | 'high' | 'medium' | 'low' | 'info';

export interface ReviewFinding {
  position: number;
  category: string;
  severity: Severity;
  status: 'confirmed' | 'potential';
  title: string;
  detail: string;
  path: string | null;
  line_start: number | null;
  line_end: number | null;
  side: 'new' | 'old' | null;
  evidence: string;
}

export interface FindingPage {
  findings: ReviewFinding[];
  next_after: number | null;
}

export interface TaskEvent {
  id: number;
  kind: string;
  actor_id: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface History {
  events: TaskEvent[];
  next_before: number | null;
  jobs: Job[];
  approvals: ApprovalRecord[];
}

export interface FileDiff {
  path: string;
  change_type: 'add' | 'modify' | 'delete';
  diff: string;
  truncated: boolean;
  new_content: string | null;
}

// ---- status and permissions -----------------------------------------------------------------------------

export const STATUS_INFO: Record<TaskStatus, { label: string; tone: 'neutral' | 'indigo' | 'green' | 'amber' | 'red' }> = {
  draft: { label: 'Draft', tone: 'neutral' },
  planning: { label: 'Planning', tone: 'indigo' },
  awaiting_review: { label: 'Awaiting review', tone: 'amber' },
  changes_proposed: { label: 'Changes proposed', tone: 'indigo' },
  awaiting_approval: { label: 'Awaiting approval', tone: 'amber' },
  approved: { label: 'Approved', tone: 'green' },
  rejected: { label: 'Rejected', tone: 'red' },
  cancelled: { label: 'Cancelled', tone: 'neutral' },
};

export function statusInfo(status: string) {
  return STATUS_INFO[status as TaskStatus] ?? { label: status, tone: 'neutral' as const };
}

export interface TaskActions {
  edit: boolean;
  plan: boolean;
  patch: boolean;
  revise: boolean;
  decide: boolean;
  cancel: boolean;
}

export const NO_SNAPSHOT_REASON = 'No completed repository snapshot: link a repository and ingest a snapshot first';

/** Why planning can't start even though the caller may plan (null when it can). The API enforces the same rule. */
export function planBlockedReason(task: Pick<Task, 'snapshot_available'>): string | null {
  return task.snapshot_available === false ? NO_SNAPSHOT_REASON : null;
}

/** What the caller may do now. Mirrors the API's rules; the API still enforces them. */
export function taskActions(task: Pick<Task, 'status' | 'role' | 'project_status' | 'active_job' | 'current_plan_version' | 'current_patch_version'>): TaskActions {
  const editor = task.role === 'owner' || task.role === 'editor';
  const open = editor && task.project_status === 'active' && task.status !== 'cancelled';
  const idle = open && task.active_job === null;
  return {
    edit: idle,
    plan: idle,
    patch: idle && task.current_plan_version !== null,
    revise: idle && task.current_patch_version !== null,
    decide: idle && task.status === 'awaiting_approval',
    cancel: open,
  };
}

export const TASK_POLL_MS = 1500;

export function taskPollInterval(task: Pick<Task, 'active_job'> | undefined): number | null {
  return task?.active_job ? TASK_POLL_MS : null;
}

export function taskListPollInterval(tasks: Pick<TaskSummary, 'status'>[] | undefined): number | null {
  return tasks?.some((t) => t.status === 'planning' || t.status === 'changes_proposed') ? TASK_POLL_MS : null;
}

/** Idempotency key for create/plan/patch requests (RFC 4122 v4; also on non-HTTPS origins). */
export function newRequestId(): string {
  const c = globalThis.crypto;
  if (typeof c.randomUUID === 'function') return c.randomUUID();
  const b = c.getRandomValues(new Uint8Array(16));
  b[6] = (b[6]! & 0x0f) | 0x40;
  b[8] = (b[8]! & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

// ---- review and validation --------------------------------------------------------------------------------

export const SEVERITIES: Severity[] = ['critical', 'high', 'medium', 'low', 'info'];

export function severityTone(severity: string): 'red' | 'amber' | 'indigo' | 'neutral' {
  return severity === 'critical' || severity === 'high' ? 'red' : severity === 'medium' ? 'amber' : severity === 'low' ? 'indigo' : 'neutral';
}

export function checkTone(status: string): 'green' | 'red' | 'amber' | 'neutral' {
  return status === 'passed' ? 'green' : status === 'failed' ? 'red' : status === 'warning' || status === 'blocked' ? 'amber' : 'neutral';
}

/** "2 critical, 1 medium" (severity order); "none" when empty. */
export function severitySummary(counts: Partial<Record<string, number>>): string {
  const parts = SEVERITIES.filter((s) => (counts[s] ?? 0) > 0).map((s) => `${counts[s]} ${s}`);
  return parts.length ? parts.join(', ') : 'none';
}

const CHECK_LABELS: Record<string, string> = {
  patch_integrity: 'Patch integrity',
  path_policy: 'Path policy',
  syntax: 'Syntax (parse only)',
  test_discovery: 'Test discovery',
  test_plan: 'Test plan',
  sandbox: 'Sandbox',
  test_execution: 'Test execution',
  freshness: 'Freshness',
};

export function checkLabel(kind: string): string {
  return CHECK_LABELS[kind] ?? kind.replace(/_/g, ' ');
}

/** Approval needs a passing integrity and path check and a non-stale patch (the API enforces the same). */
export function approvalBlockers(patch: Pick<Patch, 'validation' | 'freshness'> | null): string[] {
  if (!patch) return ['No patch to approve'];
  const out: string[] = [];
  if (!patch.validation.length) out.push('Validation has not run');
  for (const kind of ['patch_integrity', 'path_policy']) {
    const check = patch.validation.find((v) => v.kind === kind);
    if (check && check.status !== 'passed') out.push(`${checkLabel(kind)} failed`);
  }
  if (patch.freshness.status === 'stale') out.push(`Stale: ${patch.freshness.reason}`);
  return out;
}

// ---- diffs ------------------------------------------------------------------------------------------------------

export interface DiffRow {
  kind: 'header' | 'hunk' | 'context' | 'add' | 'del' | 'note';
  oldNo: number | null;
  newNo: number | null;
  text: string;
}

const HUNK = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;

/** Parse a single-file unified diff for display (line numbers on both sides; CR stripped). */
export function parseUnifiedDiff(diff: string): DiffRow[] {
  const rows: DiffRow[] = [];
  let oldNo = 0;
  let newNo = 0;
  for (const raw of diff.split('\n')) {
    const line = raw.endsWith('\r') ? raw.slice(0, -1) : raw;
    if (line === '' && raw === '') continue;
    const hunk = HUNK.exec(line);
    if (line.startsWith('--- ') || line.startsWith('+++ ')) {
      rows.push({ kind: 'header', oldNo: null, newNo: null, text: line });
    } else if (hunk) {
      oldNo = Number(hunk[1]);
      newNo = Number(hunk[2]);
      rows.push({ kind: 'hunk', oldNo: null, newNo: null, text: line });
    } else if (line.startsWith('\\')) {
      rows.push({ kind: 'note', oldNo: null, newNo: null, text: line });
    } else if (line.startsWith('+')) {
      rows.push({ kind: 'add', oldNo: null, newNo: newNo++, text: line.slice(1) });
    } else if (line.startsWith('-')) {
      rows.push({ kind: 'del', oldNo: oldNo++, newNo: null, text: line.slice(1) });
    } else if (line.startsWith(' ')) {
      rows.push({ kind: 'context', oldNo: oldNo++, newNo: newNo++, text: line.slice(1) });
    }
  }
  return rows;
}

export function lineRef(f: Pick<ReviewFinding, 'path' | 'line_start' | 'line_end' | 'side'>): string | null {
  if (!f.path) return null;
  if (f.line_start == null) return f.path;
  const range = f.line_end && f.line_end !== f.line_start ? `${f.line_start}–${f.line_end}` : `${f.line_start}`;
  return `${f.path}:${range} (${f.side === 'old' ? 'removed' : 'proposed'})`;
}

const EVENT_LABELS: Record<string, string> = {
  task_created: 'Task created',
  task_updated: 'Description changed',
  plan_requested: 'Plan requested',
  plan_created: 'Plan created',
  patch_requested: 'Patch requested',
  patch_created: 'Patch proposed',
  patch_revised: 'Patch revised by a person',
  review_requested: 'Review requested',
  review_completed: 'Review completed',
  job_failed: 'Job failed',
  job_retried: 'Job retried',
  approved: 'Approved',
  rejected: 'Rejected',
  approval_invalidated: 'Approval invalidated',
  cancelled: 'Cancelled',
  working_copy_created: 'Working copy created',
  working_copy_discarded: 'Working copy discarded',
  application_requested: 'Application requested',
  patch_applied: 'Patch applied to working copy',
  application_refused: 'Application refused',
  rollback_requested: 'Rollback requested',
  patch_rolled_back: 'Patch rolled back',
  rollback_refused: 'Rollback refused',
  execution_requested: 'Test run requested',
  execution_blocked: 'Execution blocked (no validated sandbox)',
  execution_finished: 'Test run finished',
  execution_interrupted: 'Execution job interrupted',
  execution_timed_out: 'Execution job timed out',
  execution_cancel_requested: 'Cancellation requested',
  execution_retried: 'Execution job retried',
};

export function eventLabel(kind: string): string {
  return EVENT_LABELS[kind] ?? kind.replace(/_/g, ' ');
}

export const TASK_TABS = [
  { key: 'requirements', label: 'Requirements' },
  { key: 'plan', label: 'Plan' },
  { key: 'changes', label: 'Changes' },
  { key: 'review', label: 'Review' },
  { key: 'validation', label: 'Validation' },
  { key: 'execution', label: 'Execution' },
  { key: 'history', label: 'History' },
] as const;

export type TaskTab = (typeof TASK_TABS)[number]['key'];

export function isTaskTab(value: string | null): value is TaskTab {
  return TASK_TABS.some((t) => t.key === value);
}

/** Bounded AI reasoning trace persisted per engineering step (model output is untrusted text). */
export interface StepReasoning {
  status?: string;
  trace_id?: string;
  provider?: string;
  model?: string;
  simulated?: boolean;
  duration_ms?: number;
  error_kind?: string | null;
  error?: string;
  output?: string;
  usage?: Record<string, number>;
}
