/**
 * Types mirroring forge-api's repository-intelligence schemas, plus pure presentation helpers (unit-tested).
 * Findings describe repository content; their text came from untrusted files and is only ever rendered as text.
 */

import type { Role } from './api';

export type AnalysisStatus = 'queued' | 'running' | 'completed' | 'failed';
export type FindingKind = 'fact' | 'inference' | 'unknown' | 'ai';

export interface AnalysisIdentity {
  project_id: string;
  repository_id: string;
  github_repository_id: number;
  repository_full_name: string;
  snapshot_id: string;
  commit_sha: string;
  branch: string;
  analysis_version: string;
}

export interface AnalysisLanguage {
  name: string;
  files: number;
  bytes: number;
  share: number | null;
}

export interface AnalysisSummary {
  repository?: string;
  total_files?: number;
  languages?: AnalysisLanguage[];
  primary_language?: string | null;
  frameworks?: string[];
  source_files?: number;
  source_files_analysed?: number;
  test_files?: number;
  documents?: number;
  manifests?: number;
  index_truncated?: boolean;
}

export interface AgentOutcome {
  status: string;
  findings: number;
  error?: string;
}

export interface AnalysisStats {
  access?: {
    files_listed: number;
    files_read: number;
    bytes_read: number;
    redactions: number;
    unavailable: Record<string, number>;
    budget_exhausted: boolean;
  };
  agents?: Record<string, AgentOutcome>;
  evidence_rejected?: number;
  findings?: number;
}

export interface Analysis {
  id: string;
  identity: AnalysisIdentity;
  status: AnalysisStatus;
  progress: number;
  stage: string | null;
  error: string | null;
  attempts: number;
  summary: AnalysisSummary;
  stats: AnalysisStats;
  ai_used: boolean;
  requested_by: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Evidence {
  id: number;
  path: string | null;
  line_start: number | null;
  line_end: number | null;
  analysis_type: string;
  confidence: number;
  explanation: string;
}

export interface Finding {
  position: number;
  agent: string;
  category: string;
  kind: FindingKind;
  title: string;
  detail: string;
  confidence: number;
  data: Record<string, unknown>;
  evidence: Evidence[];
}

export interface FindingPage {
  identity: AnalysisIdentity;
  findings: Finding[];
  next_after: number | null;
}

// ---- sections -----------------------------------------------------------------------------------------

export const SECTIONS = [
  { key: 'overview', label: 'Overview' },
  { key: 'architecture', label: 'Architecture' },
  { key: 'dependencies', label: 'Dependencies' },
  { key: 'code', label: 'Code' },
  { key: 'tests', label: 'Tests' },
  { key: 'documentation', label: 'Documentation' },
  { key: 'security', label: 'Security notes' },
] as const;

export type SectionKey = (typeof SECTIONS)[number]['key'];

export function isSectionKey(value: string | null): value is SectionKey {
  return SECTIONS.some((s) => s.key === value);
}

const AGENT_LABELS: Record<string, string> = {
  repository_explorer: 'Repository Explorer',
  architecture_analyst: 'Architecture Analyst',
  dependency_analyst: 'Dependency Analyst',
  code_understanding: 'Code Understanding',
  test_analyst: 'Test Analyst',
  documentation_analyst: 'Documentation Analyst',
  narrative: 'AI overview',
};

export function agentLabel(key: string): string {
  return AGENT_LABELS[key] ?? key.replace(/_/g, ' ');
}

const AGENT_ORDER = Object.keys(AGENT_LABELS);

/** Per-agent outcomes in workflow order (the database does not preserve object key order); unknown keys last. */
export function orderedAgents<T>(agents: Record<string, T> | undefined): [string, T][] {
  const rank = (k: string) => (AGENT_ORDER.includes(k) ? AGENT_ORDER.indexOf(k) : AGENT_ORDER.length);
  return Object.entries(agents ?? {}).sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b));
}

// ---- kinds, confidence, status --------------------------------------------------------------------------

export const KIND_INFO: Record<FindingKind, { label: string; tone: 'green' | 'indigo' | 'neutral' | 'amber'; help: string }> = {
  fact: { label: 'Fact', tone: 'green', help: 'Read directly from the snapshot; see the evidence.' },
  inference: { label: 'Inference', tone: 'indigo', help: 'A conclusion drawn from facts; it may be wrong.' },
  unknown: { label: 'Unknown', tone: 'neutral', help: 'Could not be determined from the snapshot.' },
  ai: { label: 'AI-generated', tone: 'amber', help: 'Written by a language model from the findings; unverified.' },
};

export function kindInfo(kind: string) {
  return KIND_INFO[kind as FindingKind] ?? KIND_INFO.unknown;
}

export function confidenceLabel(confidence: number): string {
  if (!Number.isFinite(confidence)) return 'unknown confidence';
  const pct = Math.round(Math.min(1, Math.max(0, confidence)) * 100);
  const band = pct >= 90 ? 'high' : pct >= 50 ? 'medium' : pct > 0 ? 'low' : 'none';
  return `${pct}% (${band})`;
}

export function analysisStatusTone(status: AnalysisStatus): 'neutral' | 'indigo' | 'green' | 'red' {
  return status === 'completed' ? 'green' : status === 'failed' ? 'red' : status === 'running' ? 'indigo' : 'neutral';
}

export function isAnalysisActive(status: AnalysisStatus): boolean {
  return status === 'queued' || status === 'running';
}

export const ANALYSIS_POLL_MS = 1500;

/** Poll while any listed analysis can still change; stop otherwise. */
export function analysisPollInterval(analyses: Pick<Analysis, 'status'>[] | undefined): number | null {
  return analyses?.some((a) => isAnalysisActive(a.status)) ? ANALYSIS_POLL_MS : null;
}

/** Starting and retrying analyses needs editor or owner on an active project (the API enforces the same). */
export function canAnalyze(role: Role, projectStatus: 'active' | 'archived' = 'active'): boolean {
  return (role === 'owner' || role === 'editor') && projectStatus === 'active';
}

/** The newest completed snapshot of the currently linked repository (what "Analyze latest snapshot" uses). */
export function latestAnalyzableSnapshot<T extends { status: string; repository_active?: boolean; created_at: string }>(snapshots: T[]): T | null {
  const ok = snapshots.filter((s) => s.status === 'completed' && s.repository_active !== false);
  ok.sort((a, b) => b.created_at.localeCompare(a.created_at));
  return ok[0] ?? null;
}

// ---- evidence links ---------------------------------------------------------------------------------------

export interface LineRange {
  start: number;
  end: number;
}

const MAX_LINE = 10_000_000;

/** Parse "12" or "12-20" from the URL; anything else (or an inverted/absurd range) is ignored. */
export function parseLineRange(value: string | null): LineRange | null {
  const m = /^(\d{1,8})(?:-(\d{1,8}))?$/.exec(value ?? '');
  if (!m) return null;
  const start = Number(m[1]);
  const end = m[2] === undefined ? start : Number(m[2]);
  if (start < 1 || end < start || end > MAX_LINE) return null;
  return { start, end };
}

export function formatLineRange(e: Pick<Evidence, 'line_start' | 'line_end'>): string | null {
  if (e.line_start == null) return null;
  const end = e.line_end ?? e.line_start;
  return end === e.line_start ? `line ${e.line_start}` : `lines ${e.line_start}–${end}`;
}

function parentDir(path: string): string {
  const i = path.lastIndexOf('/');
  return i > 0 ? path.slice(0, i) : '';
}

/**
 * Link from an evidence item to the exact source lines in the analysed snapshot (same commit, never a newer one).
 * Null when the evidence has no file (e.g. "derived from the file index").
 */
export function evidenceHref(snapshotId: string, e: Pick<Evidence, 'path' | 'line_start' | 'line_end'>): string | null {
  if (!e.path) return null;
  const q = new URLSearchParams();
  const dir = parentDir(e.path);
  if (dir) q.set('path', dir);
  q.set('file', e.path);
  if (e.line_start != null) q.set('lines', `${e.line_start}-${e.line_end ?? e.line_start}`);
  return `/snapshots/${encodeURIComponent(snapshotId)}?${q.toString()}`;
}

export function lineInRange(line: number, range: LineRange | null): boolean {
  return range !== null && line >= range.start && line <= range.end;
}

/** "3 binary, 2 too large" from the access stats' unavailable counter (stable order). */
export function unavailableSummary(unavailable: Record<string, number> | undefined): string {
  const parts = Object.entries(unavailable ?? {})
    .filter(([, n]) => n > 0)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([reason, n]) => `${n} ${reason.replace(/_/g, ' ')}`);
  return parts.length ? parts.join(', ') : 'none';
}
