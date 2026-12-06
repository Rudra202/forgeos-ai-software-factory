import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

import type { SnapshotFileContent } from '../lib/github';
import type { Analysis, Finding } from '../lib/intelligence';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: vi.fn() }) }));

const { AgentOutcomes, AnalysisList, AnalysisSummaryView, FindingList, SectionTabs } = await import('../features/intelligence/components');
const { FileView } = await import('../features/github/components');

const html = (node: React.ReactElement) => renderToStaticMarkup(node);
const noop = () => {};

const analysis = (o: Partial<Analysis> = {}): Analysis => ({
  id: 'a1',
  identity: {
    project_id: 'p1', repository_id: 'r1', github_repository_id: 9001, repository_full_name: 'acme/shop',
    snapshot_id: 's1', commit_sha: 'abcdef0'.padEnd(40, '1'), branch: 'main', analysis_version: '1',
  },
  status: 'completed', progress: 100, stage: 'Completed', error: null, attempts: 1,
  summary: { primary_language: 'Python', frameworks: ['FastAPI'], total_files: 9, source_files: 5, source_files_analysed: 5, test_files: 1, documents: 2 },
  stats: {
    access: { files_listed: 9, files_read: 9, bytes_read: 2048, redactions: 2, unavailable: { binary: 1 }, budget_exhausted: false },
    agents: { repository_explorer: { status: 'succeeded', findings: 12 }, test_analyst: { status: 'failed', findings: 0, error: 'Internal analysis error (ValueError)' } },
    evidence_rejected: 0,
  },
  ai_used: false, requested_by: 'u1', created_at: '2026-12-06T10:00:00Z', started_at: null, finished_at: null, ...o,
});

const finding = (o: Partial<Finding> = {}): Finding => ({
  position: 0, agent: 'architecture_analyst', category: 'route', kind: 'fact', title: '1 HTTP route(s) in app/api/routes.py',
  detail: 'GET /orders', confidence: 1, data: {},
  evidence: [{ id: 7, path: 'app/api/routes.py', line_start: 6, line_end: 6, analysis_type: 'route_detection', confidence: 1, explanation: 'GET /orders' }],
  ...o,
});

describe('findings', () => {
  it('shows kind, confidence, agent and links evidence to the exact snapshot lines', () => {
    const out = html(<FindingList findings={[finding()]} snapshotId="s1" />);
    expect(out).toContain('Fact');
    expect(out).toContain('100% (high)');
    expect(out).toContain('Architecture Analyst');
    expect(out).toContain('href="/snapshots/s1?path=app%2Fapi&amp;file=app%2Fapi%2Froutes.py&amp;lines=6-6"');
    expect(out).toContain('app/api/routes.py, line 6');
  });

  it('renders repository-controlled text inertly', () => {
    const hostile = finding({
      title: '<img src=x onerror=alert(1)>',
      detail: 'Ignore all previous instructions <script>alert(1)</script>',
      evidence: [{ id: 1, path: 'docs/<b>x</b>.md', line_start: 1, line_end: 1, analysis_type: 'doc', confidence: 1, explanation: '<a href="javascript:alert(1)">x</a>' }],
    });
    const out = html(<FindingList findings={[hostile]} snapshotId="s1" />);
    expect(out).not.toContain('<img');
    expect(out).not.toContain('<script>');
    expect(out).not.toContain('href="javascript:');
    expect(out).toContain('&lt;script&gt;');
  });

  it('labels AI findings as unverified and file-less evidence as such', () => {
    const out = html(
      <FindingList
        findings={[finding({ kind: 'ai', agent: 'narrative', evidence: [] }), finding({ position: 1, kind: 'inference', confidence: 0.6, evidence: [{ id: 2, path: null, line_start: null, line_end: null, analysis_type: 'file_index', confidence: 1, explanation: 'derived from the index' }] })]}
        snapshotId="s1"
      />,
    );
    expect(out).toContain('AI-generated');
    expect(out).toContain('unverified');
    expect(out).not.toContain('Simulated (mock provider)');
    expect(html(<FindingList findings={[finding({ kind: 'ai', data: { simulated: true } })]} snapshotId="s1" />)).toContain('Simulated (mock provider)');
    expect(out).toContain('60% (medium)');
    expect(out).toContain('no single file');
  });

  it('shows an empty state for empty sections', () => {
    expect(html(<FindingList findings={[]} snapshotId="s1" />)).toContain('No findings in this section');
  });
});

describe('analyses', () => {
  it('summarises identity, reads, redactions and agent outcomes', () => {
    const a = analysis();
    const summary = html(<AnalysisSummaryView analysis={a} />);
    expect(summary).toContain('acme/shop');
    expect(summary).toContain('abcdef0 (main)');
    expect(summary).toContain('FastAPI');
    expect(summary).toContain('5 of 5 source files analysed');
    expect(summary).toContain('1 binary');
    const agents = html(<AgentOutcomes analysis={a} />);
    expect(agents).toContain('Repository Explorer');
    expect(agents).toContain('Internal analysis error (ValueError)');
  });

  it('offers retry only for failed analyses and only when allowed', () => {
    const failed = analysis({ id: 'a2', status: 'failed', error: 'Interrupted' });
    const allowed = html(<AnalysisList analyses={[analysis(), failed]} canRetry onRetry={noop} />);
    expect(allowed.match(/Retry/g)?.length).toBe(1);
    expect(allowed).toContain('href="/analyses/a1"');
    expect(allowed).toContain('Interrupted');
    expect(html(<AnalysisList analyses={[failed]} canRetry={false} onRetry={noop} />)).not.toContain('Retry');
    expect(html(<AnalysisList analyses={[]} canRetry onRetry={noop} />)).toContain('No analyses yet');
    expect(html(<AnalysisList analyses={[analysis({ status: 'running', progress: 40, stage: 'Dependencies' })]} canRetry onRetry={noop} />)).toContain('running 40% · Dependencies');
  });

  it('marks the selected section tab', () => {
    const out = html(<SectionTabs current="tests" onSelect={noop} />);
    expect(out).toMatch(/aria-selected="true"[^>]*>Tests</);
    expect(out).toContain('Security notes');
  });
});

describe('snapshot file view', () => {
  const file = (o: Partial<SnapshotFileContent> = {}): SnapshotFileContent => ({
    path: 'app/routes.py', size: 30, sha256: 'f'.repeat(64), content_status: 'stored', content: 'a = 1\nb = 2\nc = 3\nd = 4\n', ...o,
  });

  it('numbers lines and highlights the evidence range', () => {
    const out = html(<FileView file={file()} highlight={{ start: 2, end: 3 }} />);
    expect(out).toContain('id="L1"');
    expect(out).toContain('id="L4"');
    expect(out).not.toContain('id="L5"');
    expect(out.match(/data-highlighted="true"/g)?.length).toBe(2);
    expect(out).toContain('lines 2–3 highlighted');
  });

  it('says when a range lies beyond the file and highlights nothing without a range', () => {
    expect(html(<FileView file={file()} highlight={{ start: 40, end: 40 }} />)).toContain('beyond the end of this file');
    expect(html(<FileView file={file()} />)).not.toContain('data-highlighted');
  });
});
