/**
 * Types mirroring forge-api's execution and patch application schemas, plus pure helpers (unit-tested).
 * Distinctions kept visible: approval is not application; applying writes a ForgeOS working copy, never the repository;
 * a test plan is not an executed test; execution needs a validated sandbox, which does not exist yet (BLOCKED).
 */

import type { Task } from './engineering';

export interface Capabilities {
  provider: string;
  available: boolean;
  validated: boolean;
  can_execute: boolean;
  reason: string;
  isolation: Record<string, boolean>;
  required_isolation: string[];
  static_validation_only: boolean;
}

export interface Policy {
  version: number;
  commands: string[];
  available_commands: string[];
  limits: { timeout_s: number; memory_mb: number; cpus: number; pids: number; network: boolean };
  disk_mb: number;
  max_log_bytes: number;
  network: string;
  env: string[];
  allowed_env: string[];
  dependencies: { install: boolean; allow_install_scripts: boolean; require_lockfile: boolean; registries: string[] };
}

export type ExecutionStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'timed_out' | 'interrupted' | 'blocked';

export interface ExecutionJob {
  id: string;
  kind: 'apply' | 'rollback' | 'test';
  status: ExecutionStatus;
  command_key: string | null;
  timeout_s: number;
  cancel_requested: boolean;
  executed_code: boolean;
  exit_code: number | null;
  resource_usage: Record<string, number>;
  log_bytes: number;
  attempts: number;
  error: string | null;
  summary: string | null;
  application_id: string | null;
  rollback_id: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface WorkingCopyFile {
  path: string;
  deleted: boolean;
  sha256: string | null;
  size: number | null;
  application_id: string | null;
}

export interface WorkingCopy {
  id: string;
  snapshot_id: string | null;
  commit_sha: string;
  status: 'active' | 'discarded';
  version: number;
  created_at: string;
  updated_at: string;
  files: WorkingCopyFile[];
  active_job: ExecutionJob | null;
}

export interface Application {
  id: string;
  working_copy_id: string;
  plan_version: number;
  patch_version: number;
  patch_digest: string;
  approval_id: string;
  status: 'queued' | 'applied' | 'failed' | 'rolled_back' | 'cancelled';
  error: string | null;
  problems: { path?: string; problem?: string }[];
  checks: { check: string; status: string; detail: string }[];
  created_at: string;
  applied_at: string | null;
  rolled_back_at: string | null;
}

export interface ApplicationDetail extends Application {
  files: { path: string; change_type: string; before_sha256: string | null; before_source: string; after_sha256: string | null }[];
  rollbacks: { id: string; status: string; reason: string | null; problems: { path: string; problem: string }[]; created_at: string; finished_at: string | null }[];
}

export interface LogLine {
  seq: number;
  stream: 'system' | 'stdout' | 'stderr';
  message: string;
  created_at: string;
}

const STATUS_TONES: Record<string, 'neutral' | 'indigo' | 'green' | 'amber' | 'red'> = {
  queued: 'neutral', running: 'indigo', completed: 'green', failed: 'red', cancelled: 'neutral', timed_out: 'red',
  interrupted: 'amber', blocked: 'amber', applied: 'green', rolled_back: 'neutral',
};

export function executionTone(status: string) {
  return STATUS_TONES[status] ?? 'neutral';
}

export function executionLabel(status: string): string {
  return status === 'blocked' ? 'BLOCKED' : status === 'timed_out' ? 'timed out' : status.replace(/_/g, ' ');
}

export function isExecutionActive(status: string): boolean {
  return status === 'queued' || status === 'running';
}

export const EXECUTION_POLL_MS = 1500;

export interface ApplyGate {
  allowed: boolean;
  reasons: string[];
}

/**
 * Whether the "Apply to working copy" action may be offered. Mirrors the API: an approved task, the current patch,
 * a valid approval, no job running, and nothing already applied. Approval alone never applies anything.
 */
export function applyGate(
  task: Pick<Task, 'status' | 'role' | 'project_status' | 'decision' | 'current_patch_version'>,
  copy: Pick<WorkingCopy, 'id' | 'active_job'> | null,
  applications: Pick<Application, 'status' | 'working_copy_id'>[],
): ApplyGate {
  const reasons: string[] = [];
  if (!(task.role === 'owner' || task.role === 'editor')) reasons.push('Only editors and owners can apply patches');
  if (task.project_status !== 'active') reasons.push('The project is archived');
  if (task.status !== 'approved' || task.decision?.decision !== 'approved') reasons.push('Approve the current patch first');
  if (task.decision && task.current_patch_version !== task.decision.patch_version) reasons.push('The approval is for another patch version');
  if (copy?.active_job) reasons.push('A job is running on the working copy');
  // Only the active working copy matters: a discarded copy's applications are history, not a blocker.
  if (copy && applications.some((a) => a.working_copy_id === copy.id && (a.status === 'applied' || a.status === 'queued'))) {
    reasons.push('A patch is already applied or queued; roll it back first');
  }
  return { allowed: reasons.length === 0, reasons };
}

/** The first and last 8 characters of a fingerprint, for confirmation dialogs. */
export function shortDigest(digest: string): string {
  return /^[0-9a-f]{64}$/.test(digest) ? `${digest.slice(0, 8)}…${digest.slice(-8)}` : digest;
}

export function formatUsage(usage: Record<string, number>): string {
  const parts: string[] = [];
  if (usage.duration_ms != null) parts.push(`${usage.duration_ms} ms`);
  if (usage.duration_s != null) parts.push(`${usage.duration_s} s`);
  if (usage.files != null) parts.push(`${usage.files} file(s)`);
  if (usage.bytes_written != null) parts.push(`${usage.bytes_written} bytes written`);
  if (usage.max_rss_mb != null) parts.push(`${usage.max_rss_mb} MB peak memory`);
  return parts.length ? parts.join(' · ') : 'not recorded';
}

const ISOLATION_LABELS: Record<string, string> = {
  filesystem: 'Filesystem isolation', network: 'Network disabled', cpu: 'CPU limit', memory: 'Memory limit', pids: 'Process limit',
  disk: 'Disk limit', no_host_credentials: 'No host credentials', no_container_socket: 'No container socket',
  ephemeral_workspace: 'Disposable workspace',
};

export function isolationLabel(key: string): string {
  return ISOLATION_LABELS[key] ?? key.replace(/_/g, ' ');
}
