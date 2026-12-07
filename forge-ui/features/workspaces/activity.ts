/**
 * Workspace activity feed (GET /workspaces/{id}/activity): types and pure presentation helpers. The API merges
 * audit entries, workflow runs, engineering task events and App Builder versions of ONE workspace, newest first,
 * with allow-listed details only. Nothing here invents activity: unknown kinds are shown by their name.
 */

import type { StatusTone } from '@/components/ui';

export type ActivitySource = 'audit' | 'run' | 'engineering' | 'app';

export interface ActivityItem {
  id: string;
  source: ActivitySource;
  kind: string;
  status: string | null;
  label: string | null;
  created_at: string;
  project: { id: string; name: string } | null;
  actor: { id: string; display_name: string } | null;
  target_type: string | null;
  target_id: string | null;
  details: Record<string, unknown>;
}

export interface ActivityPage {
  items: ActivityItem[];
  next_cursor: string | null;
}

/** Feed filters: each maps to the API's `source` values (empty = everything). */
export const ACTIVITY_FILTERS = [
  { key: 'all', label: 'All', sources: [] },
  { key: 'team', label: 'Team & settings', sources: ['audit'] },
  { key: 'runs', label: 'Workflow runs', sources: ['run'] },
  { key: 'engineering', label: 'Engineering', sources: ['engineering'] },
  { key: 'app', label: 'App Builder', sources: ['app'] },
] as const satisfies readonly { key: string; label: string; sources: readonly ActivitySource[] }[];
export type ActivityFilter = (typeof ACTIVITY_FILTERS)[number]['key'];

export function activityQuery(opts: { cursor?: string | null; limit?: number; sources?: readonly ActivitySource[] }): string {
  const q = new URLSearchParams();
  if (opts.limit) q.set('limit', String(opts.limit));
  if (opts.cursor) q.set('cursor', opts.cursor);
  for (const s of opts.sources ?? []) q.append('source', s);
  const s = q.toString();
  return s ? `?${s}` : '';
}

const AUDIT: Record<string, string> = {
  'workspace.create': 'created the workspace',
  'workspace.update': 'updated workspace settings',
  'workspace.member_add': 'added a member',
  'workspace.member_remove': 'removed a member',
  'workspace.member_role_change': 'changed a member’s role',
  'project.create': 'created a project',
  'project.update': 'updated a project',
  'project.delete': 'deleted a project',
  'appbuilder.approval': 'recorded an App Builder review',
};

const ENGINEERING: Record<string, string> = {
  task_created: 'created an engineering task',
  task_updated: 'edited an engineering task',
  plan_requested: 'requested a plan',
  plan_created: 'plan ready',
  patch_requested: 'requested a patch',
  patch_created: 'patch ready',
  review_requested: 'requested a review',
  review_completed: 'review completed',
  job_retried: 'retried a job',
  job_failed: 'job failed',
  job_paused: 'job paused: model failed',
  cancelled: 'cancelled a task',
  approval_invalidated: 'approval reset',
};

const APP: Record<string, string> = { generate: 'generated an app', modify: 'changed an app', restore: 'restored an app version' };

function humanize(kind: string): string {
  return kind.replace(/[._]+/g, ' ').trim();
}

function str(v: unknown): string | null {
  return typeof v === 'string' || typeof v === 'number' ? String(v) : null;
}

/** "added a member (viewer)", "plan ready", "ran wf-key"... always derived from the item's own fields. */
export function describeActivity(item: ActivityItem): string {
  const d = item.details ?? {};
  switch (item.source) {
    case 'audit': {
      const base = AUDIT[item.kind] ?? humanize(item.kind);
      if (item.kind === 'workspace.member_role_change' && str(d.from) && str(d.to)) return `${base}: ${d.from} → ${d.to}`;
      if (item.kind === 'workspace.member_add' && str(d.role)) return `${base} (${d.role})`;
      if (item.kind === 'appbuilder.approval' && str(d.decision)) {
        return `${base}: ${String(d.decision).replace('_', ' ')}${str(d.version) ? ` for v${d.version}` : ''}`;
      }
      if (item.kind === 'project.delete' && str(d.name)) return `${base} “${d.name}”`;
      return base;
    }
    case 'run':
      return `ran workflow ${item.label ?? ''}`.trim();
    case 'engineering':
      return ENGINEERING[item.kind] ?? humanize(item.kind);
    case 'app':
      return `${APP[item.kind] ?? humanize(item.kind)}${item.label ? ` (${item.label})` : ''}${d.simulated ? ' · demo' : ''}`;
  }
}

export function activityTone(item: ActivityItem): StatusTone | null {
  switch (item.status) {
    case null:
    case undefined:
      return null;
    case 'completed':
    case 'succeeded':
      return 'success';
    case 'failed':
    case 'rejected':
      return 'danger';
    case 'queued':
    case 'running':
      return 'running';
    case 'waiting_for_approval':
      return 'warning';
    default:
      return 'neutral';
  }
}

/** Where the item lives in the app, or null when there is no page for it. */
export function activityHref(item: ActivityItem): string | null {
  const id = item.target_id ? encodeURIComponent(item.target_id) : null;
  if (item.source === 'run' && id) return `/runs/${id}`;
  if (item.source === 'engineering' && id) return `/tasks/${id}`;
  if (item.source === 'app' && item.project) return `/builder/${encodeURIComponent(item.project.id)}`;
  if (item.source === 'audit' && item.target_type === 'project' && id && item.kind !== 'project.delete') return `/projects/${id}`;
  return null;
}

export const SOURCE_LABEL: Record<ActivitySource, string> = {
  audit: 'Team',
  run: 'Run',
  engineering: 'Engineering',
  app: 'App Builder',
};
