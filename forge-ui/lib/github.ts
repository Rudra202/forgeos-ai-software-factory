/**
 * Types mirroring forge-api's GitHub/snapshot schemas, plus pure presentation helpers (unit-tested).
 * Nothing here ever holds a GitHub credential: the API never sends one to the browser.
 */

import type { Role } from './api';

export interface GitHubStatus {
  mode: 'disabled' | 'mock' | 'app' | string;
  enabled: boolean;
  simulated: boolean;
  reason: string | null;
  permissions: Record<string, string>;
  limits: Record<string, number>;
  /** Origin the browser may be sent to for authorization (GitHub.com or GitHub Enterprise Server); null in mock mode. */
  authorize_origin?: string | null;
  webhooks_enabled?: boolean;
}

export interface GitHubConnection {
  id: string;
  workspace_id: string;
  installation_id: number;
  account_login: string;
  account_type: string;
  repository_selection: string;
  status: 'active' | 'revoked';
  simulated: boolean;
  created_at: string;
  revoked_at: string | null;
}

export interface GitHubRepository {
  id: number;
  owner: string;
  name: string;
  full_name: string;
  default_branch: string;
  private: boolean;
  html_url: string;
  updated_at: string | null;
  archived: boolean;
}

export interface RepositoryPage {
  repositories: GitHubRepository[];
  page: number;
  per_page: number;
  has_more: boolean;
  total_count: number;
}

export interface ProjectRepository {
  id: string;
  project_id: string;
  connection_id: string | null;
  connection_status: 'active' | 'revoked' | null;
  github_repository_id: number;
  owner: string;
  name: string;
  full_name: string;
  default_branch: string;
  private: boolean;
  html_url: string;
  simulated: boolean;
  auto_ingest: boolean;
  created_at: string;
}

export type SnapshotStatus = 'queued' | 'ingesting' | 'completed' | 'failed';

export interface Snapshot {
  id: string;
  project_id: string;
  repository_full_name: string;
  /** False for snapshots of a repository that was since unlinked or replaced (history). */
  repository_active: boolean;
  /** Null when queued by a push webhook. */
  requested_by: string | null;
  branch: string;
  commit_sha: string;
  status: SnapshotStatus;
  error: string | null;
  attempts: number;
  file_count: number;
  stored_bytes: number;
  archive_bytes: number;
  skipped: Record<string, number>;
  simulated: boolean;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface SnapshotFileMeta {
  path: string;
  size: number;
  sha256: string;
  content_status: 'stored' | 'binary' | 'too_large';
}

export interface SnapshotTree {
  path: string;
  directories: string[];
  files: SnapshotFileMeta[];
  /** Cursor for the next page (pass as `after`); null on the last page. */
  next_after: string | null;
}

/** Append a further page of the same directory (pages never overlap: the API pages by sorted path). */
export function mergeTreePages(current: SnapshotTree, next: SnapshotTree): SnapshotTree {
  return {
    path: current.path,
    directories: [...current.directories, ...next.directories],
    files: [...current.files, ...next.files],
    next_after: next.next_after,
  };
}

export interface SnapshotFileContent extends SnapshotFileMeta {
  content: string | null;
}

// ---- permissions ------------------------------------------------------------------------------------

/** Connecting and disconnecting GitHub is workspace-owner only (the API enforces the same). */
export function canManageConnections(role: Role): boolean {
  return role === 'owner';
}

/** Listing repositories, linking and requesting snapshots need editor or owner on an active project. */
export function canUseRepository(role: Role, projectStatus: 'active' | 'archived' = 'active'): boolean {
  return (role === 'owner' || role === 'editor') && projectStatus === 'active';
}

// ---- formatting -------------------------------------------------------------------------------------

export function shortSha(sha: string): string {
  return /^[0-9a-f]{40}$/.test(sha) ? sha.slice(0, 7) : sha;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[unit]}`;
}

const SKIP_LABELS: Record<string, string> = {
  secret: 'secret or credential files',
  excluded_dir: 'dependency, build or VCS files',
  symlink: 'symbolic links',
  special_file: 'special files',
  path_too_long: 'paths too long',
};

/** "3 secret or credential files, 120 dependency, build or VCS files" (stable order). */
export function skippedSummary(skipped: Record<string, number>): string {
  const parts = Object.entries(skipped)
    .filter(([, n]) => n > 0)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([reason, n]) => `${n} ${SKIP_LABELS[reason] ?? reason.replace(/_/g, ' ')}`);
  return parts.length ? parts.join(', ') : 'none';
}

export function snapshotStatusTone(status: SnapshotStatus): 'neutral' | 'indigo' | 'green' | 'red' {
  return status === 'completed' ? 'green' : status === 'failed' ? 'red' : status === 'ingesting' ? 'indigo' : 'neutral';
}

export function isSnapshotActive(status: SnapshotStatus): boolean {
  return status === 'queued' || status === 'ingesting';
}

export const SNAPSHOT_POLL_MS = 1500;

/** Poll while any listed snapshot is still being ingested; stop otherwise. */
export function snapshotPollInterval(snapshots: Pick<Snapshot, 'status'>[] | undefined): number | null {
  return snapshots?.some((s) => isSnapshotActive(s.status)) ? SNAPSHOT_POLL_MS : null;
}

/** Breadcrumb segments for a directory path: "a/b" -> [{name:"a",path:"a"},{name:"b",path:"a/b"}]. */
export function pathSegments(path: string): { name: string; path: string }[] {
  const parts = path.split('/').filter((p) => p && p !== '.' && p !== '..');
  return parts.map((name, i) => ({ name, path: parts.slice(0, i + 1).join('/') }));
}

export function parentPath(path: string): string {
  const parts = pathSegments(path);
  return parts.length > 1 ? (parts[parts.length - 2]?.path ?? '') : '';
}

export function baseName(path: string): string {
  return path.split('/').pop() ?? path;
}

// ---- connection flow ----------------------------------------------------------------------------------

const CALLBACK_MESSAGES: Record<string, string> = {
  invalid_state: 'The GitHub connection link expired or was already used. Start again.',
  installation_not_accessible: 'Your GitHub account cannot access that installation, so it was not connected.',
  authorization_failed: 'GitHub did not confirm the authorization. Try connecting again.',
  installation_suspended: 'That GitHub App installation is suspended on GitHub.',
  github_unavailable: 'GitHub was unavailable. Try again shortly.',
  invalid_request: 'GitHub returned an incomplete response. Try connecting again.',
  forbidden: 'Only workspace owners can connect GitHub.',
  rate_limited: 'Too many GitHub requests. Wait a moment and try again.',
  disabled: 'GitHub integration is not enabled on this server.',
};

/** Message for the `?github=` result the API's callback redirects to; reasons are fixed codes, never echoed text. */
export function callbackMessage(result: string | null, reason: string | null): { tone: 'green' | 'red'; text: string } | null {
  if (result === 'connected') return { tone: 'green', text: 'GitHub connected.' };
  if (result === 'error') return { tone: 'red', text: CALLBACK_MESSAGES[reason ?? ''] ?? 'Connecting GitHub failed.' };
  return null;
}

/**
 * Only navigate the browser to an authorization URL that is either this origin's own callback (mock mode)
 * or an https URL on the authorization origin the server reports (GitHub.com, or a GitHub Enterprise
 * Server). Defence in depth: the URL comes from our own API. Without a reported origin (older servers),
 * only github.com is accepted.
 */
export function isSafeAuthorizeUrl(url: string, currentOrigin: string, authorizeOrigin?: string | null): boolean {
  let parsed: URL;
  try {
    parsed = new URL(url, currentOrigin);
  } catch {
    return false;
  }
  if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return false;
  if (parsed.origin === currentOrigin) return parsed.pathname === '/api/v1/github/callback';
  if (parsed.protocol !== 'https:') return false;
  if (authorizeOrigin) {
    let allowed: URL;
    try {
      allowed = new URL(authorizeOrigin);
    } catch {
      return false;
    }
    return allowed.protocol === 'https:' && parsed.origin === allowed.origin;
  }
  return parsed.hostname === 'github.com';
}
