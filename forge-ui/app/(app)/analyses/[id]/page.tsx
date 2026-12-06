'use client';

import Link from 'next/link';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { useState } from 'react';

import { Badge, Breadcrumbs, Button, Card, ErrorState, LoadingState, formatDate } from '@/components/ui';
import { intelligenceApi } from '@/features/intelligence/api';
import { AgentOutcomes, AnalysisStatusBadge, AnalysisSummaryView, SectionFindings, SectionTabs } from '@/features/intelligence/components';
import { projectsApi } from '@/features/projects/api';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { actionErrorMessage } from '@/lib/api';
import { shortSha } from '@/lib/github';
import { analysisPollInterval, canAnalyze, isSectionKey, KIND_INFO, type SectionKey } from '@/lib/intelligence';

/** One repository analysis: identity, summary, per-agent outcome and findings by section (?section= in the URL). */
export default function AnalysisPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const params = useSearchParams();
  const sectionParam = params.get('section');
  const section: SectionKey = isSectionKey(sectionParam) ? sectionParam : 'overview';

  const analysis = useApiData((signal) => intelligenceApi.get(id, signal), [id]);
  const projectId = analysis.status === 'ready' ? analysis.data.identity.project_id : null;
  const project = useApiData((signal) => (projectId ? projectsApi.get(projectId, signal) : Promise.resolve(null)), [projectId]);
  const pollMs = analysisPollInterval(analysis.status === 'ready' ? [analysis.data] : undefined);
  useInterval(analysis.reload, pollMs ?? 0, pollMs !== null);
  const { pending, run } = useMutation();
  const [retryError, setRetryError] = useState<string>();

  if (analysis.status === 'loading') return <LoadingState />;
  if (analysis.status === 'error') {
    return (
      <div className="flex flex-col gap-4">
        <Breadcrumbs items={[{ label: 'Dashboard', href: '/dashboard' }, { label: 'Analysis' }]} />
        <ErrorState message={analysis.error.status === 404 ? 'Analysis not found.' : analysis.error.message} onRetry={analysis.error.status === 404 ? undefined : analysis.reload} />
      </div>
    );
  }
  const a = analysis.data;
  const p = project.status === 'ready' ? project.data : null;
  const projectCrumb = p ? { label: p.name, href: `/projects/${p.id}` } : { label: 'Project', href: `/projects/${a.identity.project_id}` };
  const mayRetry = p !== null && canAnalyze(p.role, p.status) && a.status === 'failed';

  async function retry() {
    setRetryError(undefined);
    const result = await run(() => intelligenceApi.retry(a.id));
    if (!result.ok) setRetryError(actionErrorMessage(result.error));
    analysis.reload();
  }

  return (
    <div className="flex flex-col gap-6">
      <div>
        <Breadcrumbs items={[{ label: 'Dashboard', href: '/dashboard' }, projectCrumb, { label: `Analysis ${shortSha(a.identity.commit_sha)}` }]} />
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">{a.identity.repository_full_name}</h1>
          <AnalysisStatusBadge analysis={a} />
          {a.ai_used && <Badge tone="amber">Includes AI overview</Badge>}
        </div>
        <p className="mt-2 text-xs text-zinc-500">
          Commit{' '}
          <Link href={`/snapshots/${a.identity.snapshot_id}`} className="font-mono text-indigo-600 hover:underline">
            {a.identity.commit_sha}
          </Link>{' '}
          on {a.identity.branch} · analysis v{a.identity.analysis_version} · attempt {a.attempts} · requested {formatDate(a.created_at)}
          {a.finished_at ? ` · finished ${formatDate(a.finished_at)}` : ''}
        </p>
      </div>

      {a.status === 'failed' && (
        <div className="flex flex-col gap-2">
          <ErrorState message={`Analysis failed: ${a.error ?? 'unknown error'}`} />
          {mayRetry && (
            <div>
              <Button onClick={() => void retry()} disabled={pending}>
                Retry analysis
              </Button>
            </div>
          )}
          {retryError && <p role="alert" className="text-sm text-red-600 dark:text-red-400">{retryError}</p>}
        </div>
      )}
      {(a.status === 'queued' || a.status === 'running') && (
        <Card>
          <p role="status" className="text-sm">
            {a.status === 'queued' ? 'Waiting for the analysis worker…' : `Analysing (${a.progress}%): ${a.stage ?? ''}`}
          </p>
        </Card>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="flex flex-col gap-6 lg:col-span-2">
          {a.status === 'completed' && (
            <Card title="Findings">
              <SectionTabs current={section} onSelect={(s) => router.replace(`/analyses/${encodeURIComponent(a.id)}?section=${s}`)} />
              <div className="mt-4">
                <SectionFindings analysisId={a.id} snapshotId={a.identity.snapshot_id} section={section} />
              </div>
            </Card>
          )}
        </div>
        <div className="flex flex-col gap-6">
          {a.status === 'completed' && (
            <Card title="Summary">
              <AnalysisSummaryView analysis={a} />
            </Card>
          )}
          <Card title="Agents">
            <AgentOutcomes analysis={a} />
            {!a.stats.agents && <p className="text-sm text-zinc-500">Agent results appear when the analysis completes.</p>}
          </Card>
          <Card title="How to read findings">
            <ul className="flex flex-col gap-1 text-sm text-zinc-600 dark:text-zinc-400">
              {Object.values(KIND_INFO).map((k) => (
                <li key={k.label}>
                  <Badge tone={k.tone}>{k.label}</Badge> {k.help}
                </li>
              ))}
            </ul>
            <p className="mt-3 text-xs text-zinc-500">
              Evidence links open the exact lines in this snapshot. Static analysis only: no code, tests or package managers were run,
              so nothing here measures test coverage or known vulnerabilities.
            </p>
          </Card>
        </div>
      </div>
    </div>
  );
}
