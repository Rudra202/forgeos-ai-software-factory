/** App Builder types (mirroring forge-api schemas/appbuilder.py) and pure helpers. */

import type { Project } from '@/lib/api';

export type BuildStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled';

export interface AgentConfig {
  stages: string[];
  ai_review: boolean;
  max_improve_rounds: number;
  max_model_calls: number;
}

export interface PreviewCapability {
  provider: string;
  available: boolean;
  reason: string;
  missing: string[];
}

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
  /** App Builder 2.0 (optional so an older API still renders). */
  agent?: AgentConfig;
  preview?: PreviewCapability;
}

/** The agent pipeline, in order (forge-control STAGES). */
export const AGENT_STAGES = [
  { key: 'understand', label: 'Understanding requirements' },
  { key: 'plan', label: 'Planning' },
  { key: 'generate', label: 'Generating files' },
  { key: 'inspect', label: 'Inspecting code' },
  { key: 'review', label: 'Reviewing code' },
  { key: 'improve', label: 'Improving output' },
  { key: 'ready', label: 'Ready' },
] as const;

export type AgentStage = (typeof AGENT_STAGES)[number]['key'];

export type EventKind =
  | 'stage_started'
  | 'stage_completed'
  | 'stage_skipped'
  | 'stage_failed'
  | 'message'
  | 'decision'
  | 'file_written'
  | 'finding';

export interface BuildEvent {
  seq: number;
  stage: string;
  kind: EventKind;
  level: 'info' | 'warning' | 'error';
  message: string;
  data: Record<string, unknown>;
  simulated: boolean;
  created_at: string;
}

export interface EventsPage {
  events: BuildEvent[];
  next_after: number;
  done: boolean;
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
  /** Provider/model requested for this build (null = server default). */
  selection?: { provider: string; model: string | null } | null;
  /** App Builder 2.0: current agent stage, progress 0..100, real model calls made. */
  stage?: string | null;
  progress?: number;
  model_calls?: number;
  /** The succeeded version whose files a modification was built on (from_version), when it differs. */
  source_version?: number | null;
}

export interface AppFile {
  path: string;
  content: string;
  size: number;
}

export interface Requirement {
  id: string;
  kind: 'functional' | 'non_functional' | 'assumption' | string;
  text: string;
}

export interface BuildPlan {
  summary: string;
  files: { path: string; purpose: string }[];
  decisions: string[];
}

export type Severity = 'error' | 'warning' | 'info';

export interface Finding {
  id: string;
  severity: Severity;
  path: string | null;
  message: string;
  source: 'inspection' | 'review';
}

export type ApprovalDecision = 'approved' | 'changes_requested' | 'pending';

/** Latest reviewer sign-off on a version (append-only audit history server-side). Never runs or deploys code. */
export interface Approval {
  version: number;
  decision: ApprovalDecision;
  note: string | null;
  by: string | null;
  at: string | null;
}

export interface VersionDetail extends VersionSummary {
  files: AppFile[];
  /** Absent from older APIs: treat as pending. */
  approval?: Approval;
  requirements?: Requirement[];
  plan?: BuildPlan | null;
  inspection?: Finding[];
  review?: Finding[];
  improved?: boolean;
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

export type PreviewStatus = 'blocked' | 'queued' | 'starting' | 'running' | 'stopped' | 'failed' | 'expired';

export interface PreviewOut {
  id: string;
  version: number;
  status: PreviewStatus;
  provider: string;
  reason: string | null;
  missing: string[];
  url: string | null;
  created_at: string;
  expires_at: string | null;
}

export const PROMPT_MIN = 10;
export const PROMPT_MAX = 8000;
export const CHANGE_MIN = 3;

export const EXAMPLE_PROMPTS = [
  'A team expense tracker: add expenses with amount, category and date, see totals per category and filter by month.',
  'A habit tracker with daily check-ins, streak counts and a weekly overview.',
  'A recipe box: save recipes with ingredients and steps, search by ingredient and tag favourites.',
  'A kanban board with columns for To do, Doing and Done, drag-free buttons to move cards, and local storage.',
];

export const EXAMPLE_CHANGES = [
  'Add a dark mode toggle to the header.',
  'Add form validation with inline error messages.',
  'Make the layout responsive on small screens.',
  'Add an empty state when there is no data yet.',
];

/** Poll while a build is queued/running; stop otherwise. */
export function buildPollInterval(app: AppState | undefined): number | null {
  return app && app.active_version !== null ? 2000 : null;
}

export function isActive(status: BuildStatus): boolean {
  return status === 'queued' || status === 'running';
}

export function statusTone(status: BuildStatus): 'amber' | 'green' | 'red' | 'indigo' | 'neutral' {
  return status === 'succeeded'
    ? 'green'
    : status === 'failed'
      ? 'red'
      : status === 'running'
        ? 'indigo'
        : status === 'cancelled'
          ? 'neutral'
          : 'amber';
}

export function statusLabel(status: BuildStatus): string {
  return { queued: 'Queued', running: 'Building', succeeded: 'Ready', failed: 'Failed', cancelled: 'Cancelled' }[status] ?? status;
}

/**
 * Split a build error into a one-line headline and the remaining detail (hint), so a failure is stated in full once
 * (the rebuild bar) and only as a headline elsewhere (chat, toast).
 */
export function splitError(error: string | null | undefined): { headline: string; detail: string } {
  const text = (error ?? '').trim();
  if (!text) return { headline: 'Failed', detail: '' };
  const m = /^(.{12,240}?[.)])\s+(?=[A-Z])/.exec(text);
  if (!m || !m[1]) return { headline: text, detail: '' };
  return { headline: m[1], detail: text.slice(m[0].length).trim() };
}

/** Who produced a version, stated honestly: demo template output is never called AI. */
export function sourceLabel(v: Pick<VersionSummary, 'simulated' | 'provider' | 'model' | 'kind' | 'status'>): string {
  if (v.status !== 'succeeded') return '';
  if (v.kind === 'restore') return v.simulated ? 'Restored (demo template)' : 'Restored';
  if (v.simulated) return 'Demo template (not AI)';
  return `AI: ${v.provider ?? 'unknown'}${v.model ? ` / ${v.model}` : ''}`;
}

export function kindLabel(kind: VersionSummary['kind']): string {
  return { generate: 'Generated', modify: 'Changed', restore: 'Restored' }[kind];
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** "45 s", "3 min 05 s", "1 h 02 min". Negative or invalid input gives "". */
export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return '';
  const s = Math.floor(ms / 1000);
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ${String(s % 60).padStart(2, '0')} s`;
  return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')} min`;
}

/** Elapsed time of a build from the API's timestamps (live while it runs, given `now`). */
export function buildDuration(v: Pick<VersionSummary, 'created_at' | 'finished_at'>, now: number = Date.now()): string {
  const start = Date.parse(v.created_at);
  const end = v.finished_at ? Date.parse(v.finished_at) : now;
  if (Number.isNaN(start) || Number.isNaN(end)) return '';
  return formatDuration(end - start);
}

/** Short relative time: "just now", "5 min ago", "3 h ago", or a date. */
export function timeAgo(iso: string, now: number = Date.now()): string {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return '';
  const s = Math.round((now - t) / 1000);
  if (s < 45) return 'just now';
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(t).toLocaleDateString(undefined, { dateStyle: 'medium' });
}

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return '';
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return '';
  return new Date(t).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

// ---- Agent activity ------------------------------------------------------------------------------

/** `not_reviewed`: the review stage finished without the API confirming `reviewed: true`. */
export type StepState = 'pending' | 'active' | 'done' | 'skipped' | 'failed' | 'stopped' | 'not_reviewed';

export interface StageStep {
  key: string;
  label: string;
  state: StepState;
  startedAt: string | null;
  endedAt: string | null;
  /** The latest user-facing message the API reported for this stage. */
  message: string | null;
}

export interface Timeline {
  steps: StageStep[];
  /** 0..100 as reported by the API; null when the API reports no progress (shown as indeterminate). */
  percent: number | null;
  /** False when the API recorded no stage data for this version (e.g. built before the agent pipeline). */
  recorded: boolean;
  headline: string;
}

export function stageLabel(key: string | null | undefined): string {
  return AGENT_STAGES.find((s) => s.key === key)?.label ?? (key ? key : '');
}

const STAGE_INDEX = new Map<string, number>(AGENT_STAGES.map((s, i) => [s.key, i]));

/**
 * The stage timeline of one build, from the API only: its stage events, its `stage`, `progress` and status.
 * Nothing is simulated: a stage is done only when the API reports it completed (or a later stage started).
 */
export function stageTimeline(v: VersionSummary, events: BuildEvent[]): Timeline {
  const active = isActive(v.status);
  const byStage = new Map<string, BuildEvent[]>();
  for (const e of events) {
    if (!STAGE_INDEX.has(e.stage)) continue;
    const list = byStage.get(e.stage) ?? [];
    list.push(e);
    byStage.set(e.stage, list);
  }
  const reportedIdx = v.stage && STAGE_INDEX.has(v.stage) ? STAGE_INDEX.get(v.stage)! : -1;
  let furthest = reportedIdx;
  for (const key of byStage.keys()) furthest = Math.max(furthest, STAGE_INDEX.get(key)!);
  const recorded = furthest >= 0;

  const steps: StageStep[] = AGENT_STAGES.map((s, i) => {
    const evs = byStage.get(s.key) ?? [];
    const started = evs.find((e) => e.kind === 'stage_started');
    const end = [...evs].reverse().find((e) => e.kind === 'stage_completed' || e.kind === 'stage_skipped' || e.kind === 'stage_failed');
    const lastMsg = [...evs].reverse().find((e) => e.message)?.message ?? null;
    let state: StepState;
    if (end?.kind === 'stage_completed') state = 'done';
    else if (end?.kind === 'stage_skipped') state = 'skipped';
    else if (end?.kind === 'stage_failed') state = 'failed';
    else if (i < furthest) state = 'done'; // the pipeline is ordered: a later stage was reached
    else if (i === furthest && (started || reportedIdx === i)) {
      state = active ? 'active' : v.status === 'failed' ? 'failed' : v.status === 'cancelled' ? 'stopped' : 'done';
    } else state = 'pending';
    // Never imply the code was reviewed unless the API says so explicitly.
    if (s.key === 'review' && state === 'done') {
      const completed = evs.find((e) => e.kind === 'stage_completed');
      if (completed?.data?.reviewed !== true) state = 'not_reviewed';
    }
    return {
      key: s.key,
      label: s.label,
      state,
      startedAt: started?.created_at ?? null,
      endedAt: end?.created_at ?? null,
      message: lastMsg,
    };
  });

  const percent =
    typeof v.progress === 'number' ? Math.max(0, Math.min(100, Math.round(v.progress))) : v.status === 'succeeded' ? 100 : null;
  const current = steps.find((s) => s.state === 'active');
  const headline =
    v.status === 'succeeded'
      ? 'Build complete'
      : v.status === 'failed'
        ? 'Build failed'
        : v.status === 'cancelled'
          ? 'Build cancelled'
          : v.status === 'queued'
            ? 'Waiting for a worker'
            : current
              ? `${current.label}…`
              : 'Agent working…';
  return { steps, percent: v.status === 'succeeded' ? 100 : percent, recorded, headline };
}

/** Merge a new page of events into a list (dedupe by seq, keep order). */
export function mergeEvents(prev: BuildEvent[], next: BuildEvent[]): BuildEvent[] {
  if (next.length === 0) return prev;
  const seen = new Set(prev.map((e) => e.seq));
  const merged = [...prev, ...next.filter((e) => !seen.has(e.seq))];
  merged.sort((a, b) => a.seq - b.seq);
  return merged;
}

/** Poll events every second while a build runs; stop when the API says it is done. */
export function eventsPollInterval(status: BuildStatus | undefined, done: boolean): number | null {
  return status && isActive(status) && !done ? 1000 : null;
}

export type ReviewOutcome = 'reviewed' | 'not_reviewed' | 'skipped';

/** Whether the AI review actually ran, from the review stage's events (`data.reviewed === true` only). */
export function reviewOutcome(events: BuildEvent[]): ReviewOutcome {
  const review = events.filter((e) => e.stage === 'review');
  if (review.some((e) => e.kind === 'stage_completed' && e.data?.reviewed === true)) return 'reviewed';
  if (review.some((e) => e.kind === 'stage_skipped')) return 'skipped';
  return 'not_reviewed';
}

// ---- Findings ------------------------------------------------------------------------------------

const SEVERITY_ORDER: Record<string, number> = { error: 0, warning: 1, info: 2 };

export function sortFindings(findings: Finding[]): Finding[] {
  return [...findings].sort(
    (a, b) => (SEVERITY_ORDER[a.severity] ?? 3) - (SEVERITY_ORDER[b.severity] ?? 3) || (a.path ?? '').localeCompare(b.path ?? ''),
  );
}

export function findingCounts(findings: Finding[]): Record<Severity, number> {
  const c: Record<Severity, number> = { error: 0, warning: 0, info: 0 };
  for (const f of findings) if (f.severity in c) c[f.severity] += 1;
  return c;
}

// ---- Line diff -----------------------------------------------------------------------------------

export interface DiffLine {
  type: 'same' | 'add' | 'del';
  text: string;
  /** 1-based line number in the old file (same/del). */
  a?: number;
  /** 1-based line number in the new file (same/add). */
  b?: number;
}

export type DiffRow = DiffLine | { type: 'skip'; count: number };

/** Myers line diff. Returns null when the files differ by more than `maxEdits` lines (too large to show). */
export function lineDiff(oldText: string, newText: string, maxEdits = 3000): DiffLine[] | null {
  const a = oldText === '' ? [] : oldText.split('\n');
  const b = newText === '' ? [] : newText.split('\n');
  const n = a.length;
  const m = b.length;
  const max = n + m;
  const offset = max + 1;
  const v = new Int32Array(2 * max + 3);
  const trace: Int32Array[] = [];
  let found = -1;
  outer: for (let d = 0; d <= Math.min(max, maxEdits); d++) {
    trace.push(v.slice(offset - d - 1, offset + d + 2));
    for (let k = -d; k <= d; k += 2) {
      let x = k === -d || (k !== d && v[offset + k - 1]! < v[offset + k + 1]!) ? v[offset + k + 1]! : v[offset + k - 1]! + 1;
      let y = x - k;
      while (x < n && y < m && a[x] === b[y]) {
        x++;
        y++;
      }
      v[offset + k] = x;
      if (x >= n && y >= m) {
        found = d;
        break outer;
      }
    }
  }
  if (found < 0) return null;

  const rev: DiffLine[] = [];
  let x = n;
  let y = m;
  for (let d = found; d >= 0; d--) {
    const snap = trace[d]!;
    const get = (k: number) => snap[k + d + 1]!;
    const k = x - y;
    const prevK = k === -d || (k !== d && get(k - 1) < get(k + 1)) ? k + 1 : k - 1;
    const prevX = d === 0 ? 0 : get(prevK);
    const prevY = d === 0 ? 0 : prevX - prevK;
    while (x > prevX && y > prevY) {
      rev.push({ type: 'same', text: a[x - 1]! });
      x--;
      y--;
    }
    if (d > 0) {
      if (x === prevX) rev.push({ type: 'add', text: b[y - 1]! });
      else rev.push({ type: 'del', text: a[x - 1]! });
      x = prevX;
      y = prevY;
    }
  }
  const out = rev.reverse();
  let ai = 0;
  let bi = 0;
  for (const l of out) {
    if (l.type !== 'add') l.a = ++ai;
    if (l.type !== 'del') l.b = ++bi;
  }
  return out;
}

export function diffStats(lines: DiffLine[]): { added: number; removed: number } {
  let added = 0;
  let removed = 0;
  for (const l of lines) {
    if (l.type === 'add') added++;
    else if (l.type === 'del') removed++;
  }
  return { added, removed };
}

/** Collapse long unchanged runs, keeping `context` lines around each change. */
export function diffHunks(lines: DiffLine[], context = 3): DiffRow[] {
  const keep = new Array<boolean>(lines.length).fill(false);
  lines.forEach((l, i) => {
    if (l.type === 'same') return;
    for (let j = Math.max(0, i - context); j <= Math.min(lines.length - 1, i + context); j++) keep[j] = true;
  });
  const rows: DiffRow[] = [];
  let skipped = 0;
  lines.forEach((l, i) => {
    if (keep[i]) {
      if (skipped) rows.push({ type: 'skip', count: skipped });
      skipped = 0;
      rows.push(l);
    } else skipped++;
  });
  if (skipped) rows.push({ type: 'skip', count: skipped });
  return rows;
}

// ---- Preview -------------------------------------------------------------------------------------

export function previewIsLive(p: PreviewOut | null | undefined): boolean {
  return !!p && (p.status === 'queued' || p.status === 'starting' || p.status === 'running');
}

/**
 * The URL to show for a preview, or null. Shown only when the API reports the preview `running` with a URL,
 * and only for a same-origin path or an http(s) URL (never `javascript:` and the like).
 */
export function safePreviewUrl(p: PreviewOut | null | undefined): string | null {
  if (!p || p.status !== 'running' || !p.url) return null;
  const url = p.url.trim();
  if (url.startsWith('/') && !url.startsWith('//')) return url;
  try {
    const u = new URL(url);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.toString() : null;
  } catch {
    return null;
  }
}

export const PREVIEW_STATUS_LABEL: Record<PreviewStatus, string> = {
  blocked: 'Blocked',
  queued: 'Queued',
  starting: 'Starting',
  running: 'Running',
  stopped: 'Stopped',
  failed: 'Failed',
  expired: 'Expired',
};

// ---- Files ---------------------------------------------------------------------------------------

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

/** Rows not hidden inside a collapsed folder. */
export function visibleRows(rows: TreeRow[], collapsed: ReadonlySet<string>): TreeRow[] {
  if (collapsed.size === 0) return rows;
  return rows.filter((r) => {
    const parts = r.path.split('/');
    for (let i = 1; i < parts.length; i++) if (collapsed.has(parts.slice(0, i).join('/'))) return false;
    return true;
  });
}

/** Directories that contain `path` (so a selected file can be revealed). */
export function ancestors(path: string): string[] {
  const parts = path.split('/');
  return parts.slice(1).map((_, i) => parts.slice(0, i + 1).join('/'));
}

/** Prefer the main page, then README, then the first file. */
export function defaultFile(paths: string[]): string | null {
  for (const p of ['app/page.tsx', 'src/app/page.tsx', 'README.md']) if (paths.includes(p)) return p;
  return paths[0] ?? null;
}

export type FileKind = 'tsx' | 'ts' | 'js' | 'json' | 'css' | 'md' | 'html' | 'svg' | 'config' | 'text';

export function fileKind(path: string): FileKind {
  const name = path.split('/').pop()!.toLowerCase();
  if (name.startsWith('.') || /(^|\.)(config|rc)\.(m?js|cjs|ts|json)$/.test(name)) return 'config';
  const ext = name.includes('.') ? name.split('.').pop()! : '';
  if (ext === 'tsx' || ext === 'jsx') return 'tsx';
  if (ext === 'ts' || ext === 'mts' || ext === 'cts') return 'ts';
  if (ext === 'js' || ext === 'mjs' || ext === 'cjs') return 'js';
  if (ext === 'json') return 'json';
  if (ext === 'css' || ext === 'scss') return 'css';
  if (ext === 'md' || ext === 'mdx') return 'md';
  if (ext === 'html') return 'html';
  if (ext === 'svg') return 'svg';
  return 'text';
}

export const FILE_KIND_LABEL: Record<FileKind, string> = {
  tsx: 'React component',
  ts: 'TypeScript',
  js: 'JavaScript',
  json: 'JSON',
  css: 'Stylesheet',
  md: 'Markdown',
  html: 'HTML',
  svg: 'SVG image',
  config: 'Configuration',
  text: 'Text',
};

// ---- Code tokens (display only; content is rendered as escaped text) -----------------------------

export type TokenType = 'comment' | 'string' | 'keyword' | 'number' | 'tag' | 'plain';
export interface Token {
  type: TokenType;
  text: string;
}

const KEYWORDS = new Set(
  (
    'import export from default function return const let var if else for while do switch case break continue new ' +
    'class extends interface type enum implements async await try catch finally throw typeof instanceof in of as ' +
    'true false null undefined this void yield static public private protected readonly declare keyof satisfies'
  ).split(' '),
);

/** Highlighting is skipped above this size to keep the viewer fast. */
export const HIGHLIGHT_MAX_CHARS = 120_000;

/** Split source into coloured tokens per line. Lightweight and lossless: joining tokens returns the input. */
export function tokenizeLines(content: string, kind: FileKind): Token[][] {
  const codeLike = kind === 'tsx' || kind === 'ts' || kind === 'js' || kind === 'json' || kind === 'css' || kind === 'config';
  if (!codeLike || content.length > HIGHLIGHT_MAX_CHARS) {
    return content.split('\n').map((line) => [{ type: 'plain' as const, text: line }]);
  }
  const re =
    kind === 'css'
      ? /(\/\*[\s\S]*?(?:\*\/|$))|("(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.)*'?)|(\b\d+(?:\.\d+)?[a-z%]*\b)|([^\s"'/\d]+|[\s\S])/gy
      : /(\/\*[\s\S]*?(?:\*\/|$)|\/\/[^\n]*)|("(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.)*'?|`(?:[^`\\]|\\[\s\S])*`?)|(\b\d+(?:\.\d+)?\b)|(<\/?[A-Za-z][\w.]*)|([A-Za-z_$][\w$]*|[\s\S])/gy;
  const tokens: Token[] = [];
  let m: RegExpExecArray | null;
  re.lastIndex = 0;
  while (re.lastIndex < content.length && (m = re.exec(content)) !== null) {
    const text = m[0];
    let type: TokenType = 'plain';
    if (m[1]) type = 'comment';
    else if (m[2]) type = 'string';
    else if (m[3]) type = 'number';
    else if (kind !== 'css' && m[4]) type = 'tag';
    else if (kind !== 'css' && KEYWORDS.has(text)) type = 'keyword';
    const last = tokens[tokens.length - 1];
    if (type === 'plain' && last?.type === 'plain') last.text += text;
    else tokens.push({ type, text });
  }
  const lines: Token[][] = [[]];
  for (const t of tokens) {
    const parts = t.text.split('\n');
    parts.forEach((part, i) => {
      if (i > 0) lines.push([]);
      if (part) lines[lines.length - 1]!.push({ type: t.type, text: part });
    });
  }
  return lines;
}

// ---- Versions ------------------------------------------------------------------------------------

export interface CompareRow {
  label: string;
  a: string;
  b: string;
  differs: boolean;
}

/** Side-by-side metadata of two versions (what the API reports; file contents are not diffed). */
export function compareVersions(a: VersionSummary, b: VersionSummary): CompareRow[] {
  const row = (label: string, x: string, y: string): CompareRow => ({ label, a: x, b: y, differs: x !== y });
  const src = (v: VersionSummary) => sourceLabel(v) || '—';
  return [
    row('Type', kindLabel(a.kind), kindLabel(b.kind)),
    row('Status', statusLabel(a.status), statusLabel(b.status)),
    row('Based on', a.base_version ? `v${a.base_version}` : '—', b.base_version ? `v${b.base_version}` : '—'),
    row('Source', src(a), src(b)),
    row('Files added/changed', String(a.changed_paths.length), String(b.changed_paths.length)),
    row('Files deleted', String(a.deleted_paths.length), String(b.deleted_paths.length)),
    row('Build time', buildDuration(a) || '—', buildDuration(b) || '—'),
    row('Created', new Date(a.created_at).toLocaleString(), new Date(b.created_at).toLocaleString()),
  ];
}

/** Paths each side touched that the other did not, from the versions' own change lists. */
export function changedPathsDiff(a: VersionSummary, b: VersionSummary): { onlyA: string[]; onlyB: string[]; both: string[] } {
  const A = new Set([...a.changed_paths, ...a.deleted_paths]);
  const B = new Set([...b.changed_paths, ...b.deleted_paths]);
  return {
    onlyA: [...A].filter((p) => !B.has(p)).sort(),
    onlyB: [...B].filter((p) => !A.has(p)).sort(),
    both: [...A].filter((p) => B.has(p)).sort(),
  };
}

/** What the user is told after a restore request, from the API's answer. */
export function restoreMessage(source: number, created: VersionSummary): string {
  const kept = `Earlier versions are kept; nothing was overwritten.`;
  if (created.status === 'succeeded') return `Restored v${source} as new version v${created.version}. ${kept}`;
  if (created.status === 'failed') return `Restoring v${source} failed: ${created.error ?? 'unknown error'}.`;
  return `Restoring v${source} as new version v${created.version}… ${kept}`;
}

// ---- Export --------------------------------------------------------------------------------------

export function downloadUrl(projectId: string, version: number): string {
  return `/api/v1/projects/${encodeURIComponent(projectId)}/app/versions/${version}/download`;
}

/** File name from a Content-Disposition header (RFC 6266 `filename*` preferred), sanitised; or the fallback. */
export function filenameFromDisposition(header: string | null, fallback: string): string {
  if (!header) return fallback;
  let name: string | undefined;
  const star = /filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/.exec(header);
  if (star?.[1]) {
    try {
      name = decodeURIComponent(star[1].trim());
    } catch {
      name = undefined;
    }
  }
  if (!name) name = /filename\s*=\s*"([^"]*)"/.exec(header)?.[1] ?? /filename\s*=\s*([^;]+)/.exec(header)?.[1]?.trim();
  const clean = (name ?? '').replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_').trim();
  return clean && clean !== '.' && clean !== '..' ? clean : fallback;
}


export type MobilePanel = 'files' | 'code' | 'agent' | 'preview' | 'versions';
