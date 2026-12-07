import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

import type { History, Patch, Plan, Requirement, ReviewFinding, ValidationResult } from '../lib/engineering';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: vi.fn() }) }));

const { DiffView, HistoryView, JobStatus, PatchFileList, PatchHeader, PlanView, RequirementList, ReviewList, TaskList, ValidationList } =
  await import('../features/engineering/components');

const html = (node: React.ReactElement) => renderToStaticMarkup(node);

const patch = (o: Partial<Patch> = {}): Patch => ({
  version: 2, plan_version: 1, parent_version: 1, generator: 'placeholder', simulated: true, summary: 'Marks files',
  digest: 'd'.repeat(64), base_commit_sha: 'abcdef0'.padEnd(40, '1'), review_status: 'completed', created_at: '2026-12-06T10:00:00Z',
  current: true, file_count: 1, additions: 1, deletions: 0, notes: [], rejected: [{ path: '../x', reason: 'Unsafe path' }],
  files: [{ path: 'app/<b>x</b>.py', change_type: 'modify', base_sha256: 'a', new_sha256: 'b', line_ending: 'crlf', additions: 1,
    deletions: 0, reason: 'R1', requirement_keys: ['R1'], unit_keys: ['U1'], diff: '--- a/x\n+++ b/x\n@@ -1 +1,2 @@\n+<script>alert(1)</script>\n a\n',
    diff_truncated: false }],
  validation: [], review_counts: {}, freshness: { status: 'current', reason: 'ok', conflicts: [] }, ...o,
});

describe('requirements and plans', () => {
  it('separates explicit from inferred items and shows where each came from', () => {
    const reqs: Requirement[] = [
      { key: 'R1', kind: 'functional', origin: 'explicit', text: 'Support limit', source: { line: 3 } },
      { key: 'A1', kind: 'acceptance', origin: 'inferred', text: 'R1 is tested', source: { derived_from: 'R1' } },
      { key: 'Q1', kind: 'question', origin: 'inferred', text: 'Clarify <img src=x onerror=alert(1)>', source: {} },
    ];
    const out = html(<RequirementList requirements={reqs} />);
    expect(out).toContain('Functional requirements');
    expect(out).toContain('line 3');
    expect(out).toContain('from R1');
    expect(out).toContain('Unresolved questions');
    expect(out).not.toContain('<img');
  });

  it('shows units, file changes with inspection state, rejected paths and plan review', () => {
    const plan = {
      version: 1, snapshot_id: 's', commit_sha: 'f'.repeat(40), task_version: 1, engine_version: '1', created_at: '', current: false,
      file_changes: 1, requirements: 1, summary: '', requirements_list: [], relevant_files: [], test_requirements: [],
      steps: [{ key: 'U1', position: 0, title: 'Paginate', layer: 'api', complexity: 'medium', requirement_keys: ['R1'], depends_on: ['U0'],
        files: ['app/routes.py'], risks: ['Security-sensitive code'], tests: [], completion_criteria: ['R1 tested'], dependency_evidence: [] }],
      file_changes_list: [{ path: 'tests/test_new.py', change_type: 'add', reason: 'r', expected_change: 'Create tests', requirement_keys: ['R1'],
        unit_keys: ['U1'], depends_on: [], risks: [], expected_tests: [], evidence: [], inspected: false }],
      rejected_paths: [{ path: '.env', reason: 'secret location' }],
      plan_review: [{ severity: 'high', status: 'confirmed', title: 'R2 has no planned file change', detail: '', ref: 'R2' }],
    } as Plan;
    const out = html(<PlanView plan={plan} />);
    expect(out).toContain('outdated');
    expect(out).toContain('depends on U0');
    expect(out).toContain('new file');
    expect(out).toContain('.env: secret location');
    expect(out).toContain('R2 has no planned file change');
  });
});

describe('patches, review and validation', () => {
  it('labels simulated placeholders, says nothing is applied, and renders diffs inertly', () => {
    const header = html(<PatchHeader patch={patch()} />);
    expect(header).toContain('Simulated placeholder');
    expect(header).toContain('never applies patches');
    expect(header).toContain('revision of v1');
    const files = html(<PatchFileList patch={patch()} onEdit={() => {}} />);
    expect(files).toContain('app/&lt;b&gt;x&lt;/b&gt;.py');
    expect(files).not.toContain('<script>');
    expect(files).toContain('CRLF');
    expect(files).toContain('Edit proposal');
    expect(html(<PatchFileList patch={patch()} />)).not.toContain('Edit proposal');
  });

  it('renders diff rows with both line numbers', () => {
    const out = html(<DiffView diff={'@@ -1 +1 @@\n-old\n+new\n'} label="d" />);
    expect(out).toContain('data-kind="del"');
    expect(out).toContain('data-kind="add"');
  });

  it('shows severity, confirmed/potential and the evidence location', () => {
    const findings: ReviewFinding[] = [{ position: 0, category: 'security', severity: 'critical', status: 'confirmed',
      title: 'Credential added in a change', detail: 'x', path: 'a.py', line_start: 2, line_end: 2, side: 'new',
      evidence: 'credential-like value (redacted)' }];
    const out = html(<ReviewList findings={findings} />);
    expect(out).toContain('critical');
    expect(out).toContain('confirmed');
    expect(out).toContain('a.py:2 (proposed)');
  });

  it('marks blocked sandbox checks and says nothing was executed', () => {
    const results: ValidationResult[] = [
      { kind: 'sandbox', status: 'blocked', summary: 'No validated sandbox', details: {}, executed_code: false },
      { kind: 'syntax', status: 'passed', summary: 'ok', details: {}, executed_code: false },
    ];
    const out = html(<ValidationList results={results} freshness={{ status: 'stale', reason: 'x', conflicts: [{ path: 'a.py', problem: 'changed' }] }} />);
    expect(out).toContain('BLOCKED');
    expect(out).toContain('No repository code, tests, builds or package managers were run');
    expect(out).toContain('a.py: changed');
  });
});

describe('jobs, lists and history', () => {
  it('shows job progress, failures and retry only when offered', () => {
    const job = { id: 'j', kind: 'plan', workflow_key: 'engineering_plan', status: 'failed', stage: 'Failed', progress: 40, attempts: 1,
      error: 'Interrupted: the API stopped', plan_version: null, patch_version: null, created_at: '', started_at: null, finished_at: null,
      steps: { understand: { title: 'Understanding the task', status: 'succeeded', summary: '2 requirement(s)' } } };
    const out = html(<JobStatus job={job} onRetry={() => {}} />);
    expect(out).toContain('Interrupted');
    expect(out).toContain('Retry job');
    expect(html(<JobStatus job={job} />)).not.toContain('Retry job');
  });

  it('shows per-step AI reasoning: provider/model, tokens, time, escaped output, and failures', () => {
    const base = { id: 'j', kind: 'patch', workflow_key: 'engineering_patch', status: 'completed', stage: null, progress: 100, attempts: 1,
      error: null, plan_version: 1, patch_version: 1, created_at: '', started_at: null, finished_at: null };
    const job = { ...base, steps: {
      security_audit: { title: 'Auditing security', status: 'succeeded', summary: 'Low risk', reasoning: {
        status: 'succeeded', trace_id: '0513d65a', provider: 'groq', model: 'openai/gpt-oss-120b', simulated: false, duration_ms: 2200,
        usage: { input_tokens: 2664, output_tokens: 874 }, output: '{"risk_summary":"<img src=x onerror=alert(1)>","findings":["f1"]}' } },
      plan: { title: 'Planning', status: 'succeeded', summary: 'ok', reasoning: {
        status: 'failed', provider: 'groq', model: 'openai/gpt-oss-120b', error_kind: 'rate_limit', error: 'Groq rate limit' } },
      context: { title: 'Context', status: 'succeeded', summary: 'ok', reasoning: { status: 'succeeded', provider: 'mock', model: 'mock', simulated: true } },
      understand: { title: 'Understanding the task', status: 'succeeded', summary: '2 requirement(s)' },
    } };
    const out = html(<JobStatus job={job} />);
    expect(out).toContain('AI reasoning');
    expect(out).toContain('groq/openai/gpt-oss-120b');
    expect(out).toContain('3538 tokens');
    expect(out).toContain('2.2s');
    expect(out).toContain('risk_summary');
    expect(out).not.toContain('<img src=x');
    expect(out).toContain('&lt;img src=x onerror=alert(1)&gt;');
    expect(out).toContain('AI unavailable');
    expect(out).toContain('rate_limit: Groq rate limit');
    expect(out).toContain('AI (simulated)');
    expect(out.match(/<details/g)?.length).toBe(3);
  });

  it('lists tasks and history with invalidated decisions', () => {
    expect(html(<TaskList tasks={[]} />)).toContain('No engineering tasks yet');
    const history: History = {
      events: [{ id: 1, kind: 'approval_invalidated', actor_id: null, details: { reason: 'Patch revised' }, created_at: '' }],
      next_before: null, jobs: [],
      approvals: [{ id: 'a', decision: 'approved', plan_version: 1, patch_version: 1, patch_digest: 'd', comment: '', decided_by: 'u',
        decided_at: '', invalidated_at: '2026-12-06T10:00:00Z', invalidated_reason: 'Patch revised (version 2)' }],
    };
    const out = html(<HistoryView history={history} />);
    expect(out).toContain('Approval invalidated');
    expect(out).toContain('invalidated: Patch revised (version 2)');
  });
});
