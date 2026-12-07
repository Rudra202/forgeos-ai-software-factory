/** App Builder types (mirroring forge-api schemas/appbuilder.py) and pure helpers. */

import type { Project } from '@/lib/api';

export type BuildStatus = 'queued' | 'running' | 'succeeded' | 'failed';

export interface BuilderStatus {
  mode: 'ai' | 'demo';
  provider: string;
  model: string | null;
  requested_provider: string;
  configuration_message: string | null;
  stack: string;
  preview_available: boolean;
  preview_message: string;
  max_requests_per_hour: number;
}

export interface VersionSummary {
  version: number;
  kind: 'generate' | 'modify' | 'restore';
  status: BuildStatus;
  prompt: string;
  base_version: number | null;
  summary: string | null;
  provider: string | null;
  model: string | null;
  simulated: boolean;
  error: string | null;
  changed_paths: string[];
  deleted_paths: string[];
  created_at: string;
  finished_at: string | null;
}

export interface AppFile {
  path: string;
  content: string;
  size: number;
}

export interface VersionDetail extends VersionSummary {
  files: AppFile[];
}

export interface AppState {
  project: Project;
  current_version: number | null;
  active_version: number | null;
  versions: VersionSummary[];
}

export interface AppListItem {
  project: Project;
  latest: VersionSummary;
}

export const PROMPT_MIN = 10;
export const PROMPT_MAX = 8000;

/** Poll while a build is queued/running; stop otherwise. */
export function buildPollInterval(app: AppState | undefined): number | null {
  return app && app.active_version !== null ? 2000 : null;
}

export function isActive(status: BuildStatus): boolean {
  return status === 'queued' || status === 'running';
}

export function statusTone(status: BuildStatus): 'amber' | 'green' | 'red' | 'indigo' {
  return status === 'succeeded' ? 'green' : status === 'failed' ? 'red' : status === 'running' ? 'indigo' : 'amber';
}

/** Who produced a version, stated honestly: demo template output is never called AI. */
export function sourceLabel(v: Pick<VersionSummary, 'simulated' | 'provider' | 'model' | 'kind' | 'status'>): string {
  if (v.status !== 'succeeded') return '';
  if (v.kind === 'restore') return v.simulated ? 'Restored (demo template)' : 'Restored';
  if (v.simulated) return 'Demo template (not AI)';
  return `AI: ${v.provider ?? 'unknown'}${v.model ? ` / ${v.model}` : ''}`;
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export interface TreeRow {
  /** Full path for files; directory path for folders. */
  path: string;
  name: string;
  depth: number;
  isDir: boolean;
}

/** Flatten file paths into an indented tree (directories first, then files, alphabetical). */
export function fileTree(paths: string[]): TreeRow[] {
  interface Node {
    dirs: Map<string, Node>;
    files: string[];
  }
  const root: Node = { dirs: new Map(), files: [] };
  for (const p of paths) {
    const parts = p.split('/');
    let node = root;
    for (const part of parts.slice(0, -1)) {
      if (!node.dirs.has(part)) node.dirs.set(part, { dirs: new Map(), files: [] });
      node = node.dirs.get(part)!;
    }
    node.files.push(parts[parts.length - 1] ?? p);
  }
  const rows: TreeRow[] = [];
  const walk = (node: Node, prefix: string, depth: number) => {
    for (const name of [...node.dirs.keys()].sort()) {
      const path = prefix ? `${prefix}/${name}` : name;
      rows.push({ path, name, depth, isDir: true });
      walk(node.dirs.get(name)!, path, depth + 1);
    }
    for (const name of [...node.files].sort()) {
      rows.push({ path: prefix ? `${prefix}/${name}` : name, name, depth, isDir: false });
    }
  };
  walk(root, '', 0);
  return rows;
}

/** Prefer the main page, then README, then the first file. */
export function defaultFile(paths: string[]): string | null {
  for (const p of ['app/page.tsx', 'src/app/page.tsx', 'README.md']) if (paths.includes(p)) return p;
  return paths[0] ?? null;
}

export function downloadUrl(projectId: string, version: number): string {
  return `/api/v1/projects/${encodeURIComponent(projectId)}/app/versions/${version}/download`;
}
