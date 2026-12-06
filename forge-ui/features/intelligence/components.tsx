'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';

import { Badge, Button, Card, EmptyState, ErrorState, LoadingState, formatDate } from '@/components/ui';
import { githubApi } from '@/features/github/api';
import { intelligenceApi } from '@/features/intelligence/api';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { actionErrorMessage, type Role } from '@/lib/api';
import { formatBytes, shortSha } from '@/lib/github';
import {
  agentLabel,
  analysisPollInterval,
  analysisStatusTone,
  canAnalyze,
  confidenceLabel,
  evidenceHref,
  formatLineRange,
  kindInfo,
  latestAnalyzableSnapshot,
  orderedAgents,
  SECTIONS,
  unavailableSummary,
  type Analysis,
  type Evidence,
  type Finding,
  type SectionKey,
} from '@/lib/intelligence';

// ---- presentational ---------------------------------------------------------------------------------------

export function KindBadge({ kind }: { kind: string }) {
  const info = kindInfo(kind);
  return (
    <span title={info.help}>
      <Badge tone={info.tone}>{info.label}</Badge>
    </span>
  );
}

export function AnalysisStatusBadge({ analysis }: { analysis: Pick<Analysis, 'status' | 'progress' | 'stage'> }) {
  const label = analysis.status === 'running' ? `running ${analysis.progress}%${analysis.stage ? ` · ${analysis.stage}` : ''}` : analysis.status;
  return <Badge tone={analysisStatusTone(analysis.status)}>{label}</Badge>;
}

export function EvidenceList({ evidence, snapshotId }: { evidence: Evidence[]; snapshotId: string }) {
  if (!evidence.length) return null;
  return (
    <ul aria-label="Evidence" className="mt-2 flex flex-col gap-1 border-l-2 border-zinc-200 pl-3 text-xs dark:border-zinc-700">
      {evidence.map((e) => {
        const href = evidenceHref(snapshotId, e);
        const range = formatLineRange(e);
        return (
          <li key={e.id} className="break-words text-zinc-600 dark:text-zinc-400">
            {href ? (
              <Link href={href} className="font-mono text-indigo-600 hover:underline">
                {e.path}
                {range ? `, ${range}` : ''}
              </Link>
            ) : (
              <span className="italic">no single file</span>
            )}
            {' — '}
            {e.explanation || e.analysis_type.replace(/_/g, ' ')}
          </li>
        );
      })}
    </ul>
  );
}

export function FindingItem({ finding, snapshotId }: { finding: Finding; snapshotId: string }) {
  return (
    <li className="rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
      <div className="flex flex-wrap items-center gap-2">
        <KindBadge kind={finding.kind} />
        {finding.data.simulated === true && <Badge tone="amber">Simulated (mock provider)</Badge>}
        <span className="text-xs text-zinc-500" title="Confidence">
          {confidenceLabel(finding.confidence)}
        </span>
        <span className="text-xs text-zinc-400">{agentLabel(finding.agent)}</span>
      </div>
      <p className="mt-1 break-words text-sm font-medium">{finding.title}</p>
      {finding.detail && <p className="mt-1 whitespace-pre-line break-words text-sm text-zinc-600 dark:text-zinc-400">{finding.detail}</p>}
      <EvidenceList evidence={finding.evidence} snapshotId={snapshotId} />
    </li>
  );
}

export function FindingList({ findings, snapshotId }: { findings: Finding[]; snapshotId: string }) {
  if (!findings.length) return <EmptyState title="No findings in this section" />;
  return (
    <ul className="flex flex-col gap-3">
      {findings.map((f) => (
        <FindingItem key={f.position} finding={f} snapshotId={snapshotId} />
      ))}
    </ul>
  );
}

export function AnalysisSummaryView({ analysis }: { analysis: Analysis }) {
  const s = analysis.summary;
  const access = analysis.stats.access;
  const rows: [string, string][] = [
    ['Repository', analysis.identity.repository_full_name],
    ['Commit', `${shortSha(analysis.identity.commit_sha)} (${analysis.identity.branch})`],
    ['Primary language', s.primary_language ?? 'unknown'],
    ['Frameworks', s.frameworks?.length ? s.frameworks.join(', ') : 'none detected'],
    ['Files', `${s.total_files ?? '—'} total · ${s.source_files_analysed ?? '—'} of ${s.source_files ?? '—'} source files analysed`],
    ['Tests / docs', `${s.test_files ?? 0} test file(s) · ${s.documents ?? 0} document(s)`],
  ];
  if (access) {
    rows.push(['Read', `${access.files_read} file(s), ${formatBytes(access.bytes_read)}${access.budget_exhausted ? ' (read budget reached)' : ''}`]);
    rows.push(['Not readable', unavailableSummary(access.unavailable)]);
    rows.push(['Secrets redacted', String(access.redactions)]);
  }
  if (analysis.stats.evidence_rejected) rows.push(['Evidence rejected', `${analysis.stats.evidence_rejected} (failed verification, not stored)`]);
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-zinc-500">{k}</dt>
          <dd className="break-words">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function AgentOutcomes({ analysis }: { analysis: Analysis }) {
  const agents = orderedAgents(analysis.stats.agents);
  if (!agents.length) return null;
  return (
    <ul className="flex flex-col gap-1 text-sm">
      {agents.map(([key, a]) => (
        <li key={key} className="flex flex-wrap items-center gap-2">
          <Badge tone={a.status === 'succeeded' ? 'green' : a.status === 'failed' ? 'red' : 'neutral'}>{a.status}</Badge>
          <span>{agentLabel(key)}</span>
          <span className="text-xs text-zinc-500">{a.findings} finding(s)</span>
          {a.error && <span className="break-words text-xs text-red-600 dark:text-red-400">{a.error}</span>}
        </li>
      ))}
    </ul>
  );
}

export function AnalysisList({ analyses, canRetry, onRetry }: { analyses: Analysis[]; canRetry: boolean; onRetry: (a: Analysis) => void }) {
  if (!analyses.length) return <EmptyState title="No analyses yet">Analyze a completed snapshot to see its structure, dependencies, tests and docs.</EmptyState>;
  return (
    <ul className="flex flex-col divide-y divide-zinc-200 dark:divide-zinc-800">
      {analyses.map((a) => (
        <li key={a.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <Link href={`/analyses/${a.id}`} className="font-mono text-indigo-600 hover:underline">
              {shortSha(a.identity.commit_sha)}
            </Link>
            <span className="text-zinc-500">{a.identity.branch}</span>
            <AnalysisStatusBadge analysis={a} />
            {a.ai_used && <Badge tone="amber">AI overview</Badge>}
          </div>
          <div className="flex items-center gap-2 text-xs text-zinc-500">
            {formatDate(a.created_at)}
            {a.status === 'failed' && canRetry && (
              <Button variant="ghost" onClick={() => onRetry(a)}>
                Retry
              </Button>
            )}
          </div>
          {a.status === 'failed' && a.error && <p className="w-full break-words text-xs text-red-600 dark:text-red-400">{a.error}</p>}
        </li>
      ))}
    </ul>
  );
}

// ---- containers -------------------------------------------------------------------------------------------

/** Project page card: analysis history, "Analyze latest snapshot" for editors, live progress while running. */
export function ProjectIntelligenceCard({ projectId, role, projectStatus }: { projectId: string; role: Role; projectStatus: 'active' | 'archived' }) {
  const analyses = useApiData((signal) => intelligenceApi.list(projectId, signal), [projectId]);
  const snapshots = useApiData((signal) => githubApi.snapshots(projectId, signal), [projectId]);
  const pollMs = analysisPollInterval(analyses.status === 'ready' ? analyses.data : undefined);
  useInterval(analyses.reload, pollMs ?? 0, pollMs !== null);
  const { pending, run } = useMutation();
  const [error, setError] = useState<string>();
  const allowed = canAnalyze(role, projectStatus);
  const latest = snapshots.status === 'ready' ? latestAnalyzableSnapshot(snapshots.data) : null;

  async function act(fn: () => Promise<Analysis>) {
    setError(undefined);
    const result = await run(fn);
    if (!result.ok) setError(actionErrorMessage(result.error));
    analyses.reload();
  }

  return (
    <Card
      title="Repository intelligence"
      actions={
        allowed && latest ? (
          <Button onClick={() => void act(() => intelligenceApi.start(latest.id))} disabled={pending}>
            Analyze snapshot {shortSha(latest.commit_sha)}
          </Button>
        ) : undefined
      }
    >
      <p className="mb-3 text-xs text-zinc-500">
        Read-only static analysis of a stored snapshot. Nothing from the repository is executed; repository text is treated as data, never as instructions.
      </p>
      {error && <p role="alert" className="mb-2 text-sm text-red-600 dark:text-red-400">{error}</p>}
      {analyses.status === 'loading' && <LoadingState />}
      {analyses.status === 'error' && <ErrorState message={analyses.error.message} onRetry={analyses.reload} />}
      {analyses.status === 'ready' && (
        <AnalysisList analyses={analyses.data} canRetry={allowed} onRetry={(a) => void act(() => intelligenceApi.retry(a.id))} />
      )}
    </Card>
  );
}

/** One section of findings with "Load more" (keyset pages by position). */
export function SectionFindings({ analysisId, snapshotId, section }: { analysisId: string; snapshotId: string; section: SectionKey }) {
  const first = useApiData((signal) => intelligenceApi.findings(analysisId, { section }, signal), [analysisId, section]);
  const [extra, setExtra] = useState<{ findings: Finding[]; next: number | null } | null>(null);
  const [moreError, setMoreError] = useState<string>();
  const { pending, run } = useMutation();
  useEffect(() => {
    setExtra(null);
    setMoreError(undefined);
  }, [analysisId, section]);

  if (first.status === 'loading') return <LoadingState />;
  if (first.status === 'error') return <ErrorState message={first.error.message} onRetry={first.reload} />;
  const findings = [...first.data.findings, ...(extra?.findings ?? [])];
  const next = extra ? extra.next : first.data.next_after;

  async function loadMore() {
    if (next == null) return;
    setMoreError(undefined);
    const result = await run(() => intelligenceApi.findings(analysisId, { section, after: next }));
    if (result.ok) setExtra({ findings: [...(extra?.findings ?? []), ...result.data.findings], next: result.data.next_after });
    else setMoreError(actionErrorMessage(result.error));
  }

  return (
    <div className="flex flex-col gap-3">
      <FindingList findings={findings} snapshotId={snapshotId} />
      {next != null && (
        <Button variant="secondary" onClick={() => void loadMore()} disabled={pending}>
          Load more
        </Button>
      )}
      {moreError && <ErrorState message={moreError} onRetry={loadMore} />}
    </div>
  );
}

export function SectionTabs({ current, onSelect }: { current: SectionKey; onSelect: (s: SectionKey) => void }) {
  return (
    <div role="tablist" aria-label="Analysis sections" className="flex flex-wrap gap-1">
      {SECTIONS.map((s) => (
        <button
          key={s.key}
          type="button"
          role="tab"
          aria-selected={s.key === current}
          onClick={() => onSelect(s.key)}
          className={
            s.key === current
              ? 'rounded-md bg-indigo-600 px-3 py-1 text-sm font-medium text-white'
              : 'rounded-md px-3 py-1 text-sm text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800'
          }
        >
          {s.label}
        </button>
      ))}
    </div>
  );
}
