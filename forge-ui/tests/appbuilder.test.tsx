import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

import {
  ancestors,
  buildPollInterval,
  changedPathsDiff,
  compareVersions,
  defaultFile,
  diffHunks,
  diffStats,
  downloadUrl,
  eventsPollInterval,
  fileKind,
  fileTree,
  filenameFromDisposition,
  formatBytes,
  formatDuration,
  lineDiff,
  mergeEvents,
  restoreMessage,
  reviewOutcome,
  safePreviewUrl,
  sortFindings,
  sourceLabel,
  stageTimeline,
  statusLabel,
  tokenizeLines,
  visibleRows,
  type AppState,
  type BuildEvent,
  type BuilderStatus,
  type PreviewOut,
  type VersionDetail,
  type VersionSummary,
} from '../lib/appbuilder';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));

const {
  AgentActivity,
  AppCard,
  ChangeForm,
  ChatHistory,
  CodeViewer,
  CompareVersions,
  CreateAppForm,
  DiffViewer,
  EventFeed,
  ExportButton,
  FileTreeView,
  ModeBanner,
  PlanView,
  PreviewBody,
  ReviewView,
  StageTimeline,
  VersionHistory,
} = await import('../features/appbuilder/components');
const { ModeBadge, ProgressBar } = await import('../features/appbuilder/primitives');
const { appBuilderApi } = await import('../features/appbuilder/api');

const html = (node: React.ReactElement) => renderToStaticMarkup(node);

const v = (o: Partial<VersionSummary> = {}): VersionSummary => ({
  version: 1, kind: 'generate', status: 'succeeded', prompt: 'A todo app', base_version: null, summary: 'Built it',
  provider: 'anthropic', model: 'claude-opus-5-5', simulated: false, error: null, changed_paths: ['app/page.tsx'],
  deleted_paths: [], created_at: '2026-12-07T10:00:00Z', finished_at: '2026-12-07T10:01:05Z', stage: 'ready', progress: 100,
  model_calls: 3, source_version: null, ...o,
});

const status = (o: Partial<BuilderStatus> = {}): BuilderStatus => ({
  mode: 'demo', provider: 'demo', model: null, requested_provider: 'mock',
  configuration_message: 'No AI provider is configured. Set FORGE_LLM_API_KEY.', stack: 'nextjs-react-typescript',
  preview_available: false, preview_message: 'Live preview is unavailable: no validated sandbox.', max_requests_per_hour: 30,
  agent: { stages: ['understand', 'plan', 'generate', 'inspect', 'review', 'improve', 'ready'], ai_review: true, max_improve_rounds: 1, max_model_calls: 4 },
  preview: { provider: 'disabled', available: false, reason: 'No validated isolated runtime on this host.', missing: ['isolated runtime (container/VM) not installed', 'provider not implemented/validated'] },
  ...o,
});

let seq = 0;
const ev = (stage: string, kind: BuildEvent['kind'], o: Partial<BuildEvent> = {}): BuildEvent => ({
  seq: ++seq, stage, kind, level: 'info', message: `${stage} ${kind}`, data: {}, simulated: false,
  created_at: '2026-12-07T10:00:10Z', ...o,
});

const detail = (o: Partial<VersionDetail> = {}): VersionDetail => ({
  ...v(),
  files: [
    { path: 'app/page.tsx', content: 'export default function Page() {}', size: 33 },
    { path: 'package.json', content: '{}', size: 2 },
  ],
  requirements: [{ id: 'R1', kind: 'functional', text: 'Add todos' }, { id: 'R2', kind: 'assumption', text: 'Single user' }],
  plan: { summary: 'A single page app.', files: [{ path: 'app/page.tsx', purpose: 'Main page' }, { path: 'app/gone.tsx', purpose: 'Dropped' }], decisions: ['Use local state'] },
  inspection: [{ id: 'I1', severity: 'warning', path: 'app/page.tsx', message: 'Hooks without use client', source: 'inspection' }],
  review: [{ id: 'V1', severity: 'error', path: 'app/page.tsx', message: 'Missing key prop', source: 'review' }],
  improved: true,
  ...o,
});

// ---- helpers -------------------------------------------------------------------------------------

describe('app builder helpers', () => {
  it('builds a directories-first tree and collapses folders', () => {
    const rows = fileTree(['package.json', 'app/page.tsx', 'app/layout.tsx', 'components/ui/Button.tsx', 'README.md']);
    expect(rows.map((r) => `${'  '.repeat(r.depth)}${r.name}${r.isDir ? '/' : ''}`)).toEqual([
      'app/', '  layout.tsx', '  page.tsx', 'components/', '  ui/', '    Button.tsx', 'README.md', 'package.json',
    ]);
    const shown = visibleRows(rows, new Set(['components']));
    expect(shown.map((r) => r.path)).toEqual(['app', 'app/layout.tsx', 'app/page.tsx', 'components', 'README.md', 'package.json']);
    expect(ancestors('components/ui/Button.tsx')).toEqual(['components', 'components/ui']);
  });

  it('classifies file kinds', () => {
    expect(fileKind('app/page.tsx')).toBe('tsx');
    expect(fileKind('lib/x.ts')).toBe('ts');
    expect(fileKind('next.config.mjs')).toBe('config');
    expect(fileKind('.gitignore')).toBe('config');
    expect(fileKind('app/globals.css')).toBe('css');
    expect(fileKind('README.md')).toBe('md');
    expect(fileKind('LICENSE')).toBe('text');
  });

  it('labels demo output honestly and never as AI', () => {
    expect(sourceLabel(v({ simulated: true, provider: 'demo' }))).toBe('Demo template (not AI)');
    expect(sourceLabel(v())).toBe('AI: anthropic / claude-opus-5-5');
    expect(sourceLabel(v({ status: 'failed' }))).toBe('');
    expect(sourceLabel(v({ status: 'cancelled' }))).toBe('');
    expect(sourceLabel(v({ kind: 'restore', simulated: true }))).toContain('demo');
    expect(statusLabel('cancelled')).toBe('Cancelled');
  });

  it('polls the app while a build is active and events every second until done', () => {
    const app = { active_version: null } as AppState;
    expect(buildPollInterval(undefined)).toBeNull();
    expect(buildPollInterval(app)).toBeNull();
    expect(buildPollInterval({ ...app, active_version: 2 })).toBe(2000);
    expect(eventsPollInterval('running', false)).toBe(1000);
    expect(eventsPollInterval('queued', false)).toBe(1000);
    expect(eventsPollInterval('running', true)).toBeNull();
    expect(eventsPollInterval('succeeded', false)).toBeNull();
    expect(eventsPollInterval(undefined, false)).toBeNull();
  });

  it('merges event pages without duplicates, ordered by seq', () => {
    const a = ev('plan', 'stage_started', { seq: 2 });
    const b = ev('plan', 'stage_completed', { seq: 3 });
    const c = ev('understand', 'stage_completed', { seq: 1 });
    expect(mergeEvents([a], [a, b, c]).map((e) => e.seq)).toEqual([1, 2, 3]);
    const prev = [a];
    expect(mergeEvents(prev, [])).toBe(prev);
  });

  it('picks a sensible default file, formats sizes/durations and encodes the download URL', () => {
    expect(defaultFile(['README.md', 'app/page.tsx'])).toBe('app/page.tsx');
    expect(defaultFile(['x.ts'])).toBe('x.ts');
    expect(defaultFile([])).toBeNull();
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2.0 KB');
    expect(formatDuration(45_000)).toBe('45 s');
    expect(formatDuration(185_000)).toBe('3 min 05 s');
    expect(formatDuration(-1)).toBe('');
    expect(downloadUrl('a/b', 3)).toBe('/api/v1/projects/a%2Fb/app/versions/3/download');
  });

  it('reads and sanitises the ZIP file name', () => {
    expect(filenameFromDisposition(`attachment; filename="todo-v2.zip"; filename*=UTF-8''todo%20app-v2.zip`, 'x.zip')).toBe('todo app-v2.zip');
    expect(filenameFromDisposition('attachment; filename="plain.zip"', 'x.zip')).toBe('plain.zip');
    expect(filenameFromDisposition(`attachment; filename*=UTF-8''..%2F..%2Fevil.zip`, 'x.zip')).toBe('.._.._evil.zip');
    expect(filenameFromDisposition(null, 'fallback.zip')).toBe('fallback.zip');
    expect(filenameFromDisposition('attachment; filename=".."', 'fallback.zip')).toBe('fallback.zip');
  });

  it('tokenises source losslessly', () => {
    const src = "import x from 'y';\n// note\nconst n = 42; /* a\nb */ <Foo />";
    const lines = tokenizeLines(src, 'tsx');
    expect(lines.map((l) => l.map((t) => t.text).join('')).join('\n')).toBe(src);
    const flat = lines.flat();
    expect(flat.find((t) => t.text === 'import')?.type).toBe('keyword');
    expect(flat.find((t) => t.text === "'y'")?.type).toBe('string');
    expect(flat.find((t) => t.text === '// note')?.type).toBe('comment');
    expect(flat.find((t) => t.text === '42')?.type).toBe('number');
    expect(flat.find((t) => t.text === '<Foo')?.type).toBe('tag');
    expect(tokenizeLines('# Title', 'md')).toEqual([[{ type: 'plain', text: '# Title' }]]);
  });

  it('computes a correct line diff', () => {
    const a = 'one\ntwo\nthree\nfour';
    const b = 'one\n2\nthree\nfour\nfive';
    const d = lineDiff(a, b)!;
    expect(d.filter((l) => l.type !== 'add').map((l) => l.text).join('\n')).toBe(a);
    expect(d.filter((l) => l.type !== 'del').map((l) => l.text).join('\n')).toBe(b);
    expect(diffStats(d)).toEqual({ added: 2, removed: 1 });
    expect(d.find((l) => l.text === 'five')).toMatchObject({ type: 'add', b: 5 });
    expect(lineDiff('', 'x\ny')!.every((l) => l.type === 'add')).toBe(true);
    expect(lineDiff('x', '')!.every((l) => l.type === 'del')).toBe(true);
    expect(lineDiff(Array.from({ length: 50 }, (_, i) => `a${i}`).join('\n'), Array.from({ length: 50 }, (_, i) => `b${i}`).join('\n'), 10)).toBeNull();
  });

  it('collapses unchanged runs into hunks', () => {
    const a = Array.from({ length: 30 }, (_, i) => `l${i}`);
    const b = [...a];
    b[15] = 'changed';
    const rows = diffHunks(lineDiff(a.join('\n'), b.join('\n'))!, 2);
    expect(rows[0]).toEqual({ type: 'skip', count: 13 });
    expect(rows.filter((r) => r.type !== 'skip')).toHaveLength(6);
    expect(rows[rows.length - 1]).toEqual({ type: 'skip', count: 12 });
  });

  it('compares version metadata and explains restores', () => {
    const a = v({ version: 1, changed_paths: ['a', 'b'] });
    const b = v({ version: 2, kind: 'modify', base_version: 1, simulated: true, changed_paths: ['b', 'c'], deleted_paths: ['d'] });
    const rows = compareVersions(a, b);
    expect(rows.find((r) => r.label === 'Type')).toMatchObject({ a: 'Generated', b: 'Changed', differs: true });
    expect(rows.find((r) => r.label === 'Source')?.b).toBe('Demo template (not AI)');
    expect(changedPathsDiff(a, b)).toEqual({ onlyA: ['a'], onlyB: ['c', 'd'], both: ['b'] });
    expect(restoreMessage(1, v({ version: 5, kind: 'restore' }))).toBe('Restored v1 as new version v5. Earlier versions are kept; nothing was overwritten.');
    expect(restoreMessage(1, v({ version: 5, status: 'queued' }))).toContain('Restoring v1 as new version v5');
    expect(restoreMessage(1, v({ version: 5, status: 'failed', error: 'boom' }))).toBe('Restoring v1 failed: boom.');
  });

  it('shows a preview URL only for a running preview with a safe URL', () => {
    const p = (o: Partial<PreviewOut>): PreviewOut => ({
      id: 'p', version: 1, status: 'running', provider: 'container', reason: null, missing: [], url: '/preview/p/', created_at: '2026-12-07T10:00:00Z', expires_at: null, ...o,
    });
    expect(safePreviewUrl(p({}))).toBe('/preview/p/');
    expect(safePreviewUrl(p({ url: 'http://127.0.0.1:4100/' }))).toBe('http://127.0.0.1:4100/');
    expect(safePreviewUrl(p({ url: 'javascript:alert(1)' }))).toBeNull();
    expect(safePreviewUrl(p({ url: '//evil.example/' }))).toBeNull();
    expect(safePreviewUrl(p({ status: 'blocked', url: '/x' }))).toBeNull();
    expect(safePreviewUrl(p({ status: 'starting' }))).toBeNull();
    expect(safePreviewUrl(null)).toBeNull();
  });

  it('sorts findings by severity', () => {
    const f = (id: string, severity: 'error' | 'warning' | 'info') => ({ id, severity, path: null, message: id, source: 'inspection' as const });
    expect(sortFindings([f('a', 'info'), f('b', 'error'), f('c', 'warning')]).map((x) => x.id)).toEqual(['b', 'c', 'a']);
  });
});

// ---- agent timeline ------------------------------------------------------------------------------

describe('agent stage timeline', () => {
  it('marks stages from API events: done, active and pending', () => {
    const events = [ev('understand', 'stage_started'), ev('understand', 'stage_completed'), ev('plan', 'stage_completed'), ev('generate', 'stage_started', { message: 'Writing files' })];
    const tl = stageTimeline(v({ status: 'running', stage: 'generate', progress: 40, finished_at: null }), events);
    expect(tl.steps.map((s) => s.state)).toEqual(['done', 'done', 'active', 'pending', 'pending', 'pending', 'pending']);
    expect(tl.percent).toBe(40);
    expect(tl.headline).toBe('Generating files…');
    expect(tl.steps[2]!.message).toBe('Writing files');
    expect(tl.recorded).toBe(true);
  });

  it('shows skipped, failed and cancelled stages', () => {
    const skipped = stageTimeline(v({ simulated: true }), [ev('review', 'stage_skipped'), ev('improve', 'stage_skipped'), ev('ready', 'stage_completed')]);
    expect(skipped.steps.find((s) => s.key === 'review')!.state).toBe('skipped');
    expect(skipped.steps.find((s) => s.key === 'ready')!.state).toBe('done');
    const failed = stageTimeline(v({ status: 'failed', stage: 'generate', error: 'truncated' }), [ev('generate', 'stage_started'), ev('generate', 'stage_failed')]);
    expect(failed.steps.find((s) => s.key === 'generate')!.state).toBe('failed');
    expect(failed.headline).toBe('Build failed');
    const cancelled = stageTimeline(v({ status: 'cancelled', stage: 'plan' }), [ev('plan', 'stage_started')]);
    expect(cancelled.steps.find((s) => s.key === 'plan')!.state).toBe('stopped');
    expect(cancelled.steps.find((s) => s.key === 'generate')!.state).toBe('pending');
  });

  it('never implies a review happened unless the API reports reviewed=true', () => {
    const notReviewed = [ev('review', 'stage_completed', { level: 'warning', data: { reviewed: false }, message: 'Review unavailable: the code was not reviewed.' })];
    expect(stageTimeline(v(), notReviewed).steps.find((s) => s.key === 'review')!.state).toBe('not_reviewed');
    expect(reviewOutcome(notReviewed)).toBe('not_reviewed');
    // Reaching a later stage does not imply review either.
    expect(stageTimeline(v(), [ev('ready', 'stage_completed')]).steps.find((s) => s.key === 'review')!.state).toBe('not_reviewed');
    const reviewed = [ev('review', 'stage_completed', { data: { reviewed: true } })];
    expect(stageTimeline(v(), reviewed).steps.find((s) => s.key === 'review')!.state).toBe('done');
    expect(reviewOutcome(reviewed)).toBe('reviewed');
    expect(reviewOutcome([ev('review', 'stage_skipped')])).toBe('skipped');
    expect(reviewOutcome([])).toBe('not_reviewed');
  });

  it('reports no stage data honestly and indeterminate progress when none is given', () => {
    const legacy = stageTimeline(v({ stage: null, progress: undefined }), []);
    expect(legacy.recorded).toBe(false);
    expect(legacy.steps.every((s) => s.state === 'pending')).toBe(true);
    expect(legacy.percent).toBe(100);
    const queued = stageTimeline(v({ status: 'queued', stage: null, progress: undefined, finished_at: null }), []);
    expect(queued.percent).toBeNull();
    expect(queued.headline).toBe('Waiting for a worker');
    expect(stageTimeline(v({ status: 'running', progress: 250 }), []).percent).toBe(100);
  });
});

// ---- components ----------------------------------------------------------------------------------

describe('agent activity components', () => {
  it('renders the stage list with the active step and the not-reviewed warning', () => {
    const tl = stageTimeline(v({ status: 'running', stage: 'review', finished_at: null }), [ev('generate', 'stage_completed'), ev('review', 'stage_started')]);
    const out = html(<StageTimeline steps={tl.steps} />);
    expect(out).toContain('aria-label="Agent stages"');
    expect(out).toContain('aria-current="step"');
    expect(out).toContain('Understanding requirements');
    expect(out).toContain('Reviewing code');
    expect(out).toContain('In progress');
    const nr = stageTimeline(v(), [ev('review', 'stage_completed', { data: { reviewed: false } })]);
    expect(html(<StageTimeline steps={nr.steps} />)).toContain('Not reviewed');
  });

  it('renders the event feed as escaped text with demo labels', () => {
    const out = html(<EventFeed live events={[ev('generate', 'file_written', { message: '<img src=x onerror=alert(1)>', data: { path: 'app/page.tsx' }, simulated: true })]} />);
    expect(out).not.toContain('<img');
    expect(out).toContain('&lt;img');
    expect(out).toContain('app/page.tsx');
    expect(out).toContain('DEMO');
    expect(out).toContain('aria-live="polite"');
    expect(html(<EventFeed live={false} events={[]} />)).toContain('No activity was recorded');
    expect(html(<EventFeed live events={[]} />)).toContain('Waiting for the first activity');
  });

  it('shows progress, errors, model calls and the empty state', () => {
    const running = html(<AgentActivity version={v({ status: 'running', progress: undefined, finished_at: null })} events={[]} loading={false} error={null} now={Date.parse('2026-12-07T10:00:30Z')} />);
    expect(running).toContain('role="progressbar"');
    expect(running).not.toContain('aria-valuenow');
    expect(running).toContain('30 s elapsed');
    const failed = html(<AgentActivity version={v({ status: 'failed', error: 'AI provider error (auth)' })} events={[]} loading={false} error={null} now={0} />);
    expect(failed).toContain('AI provider error (auth)');
    expect(failed).toContain('Build failed');
    expect(html(<AgentActivity version={v({ simulated: true, model_calls: 0 })} events={[]} loading={false} error={null} now={0} />)).toContain('Demo template, not AI');
    expect(html(<AgentActivity version={null} events={[]} loading={false} error={null} now={0} />)).toContain('No builds yet');
    expect(html(<AgentActivity version={v()} events={[]} loading error={null} now={0} />)).toContain('Loading agent stages');
    expect(html(<AgentActivity version={v()} events={[]} loading={false} error="Activity unavailable" now={0} />)).toContain('Activity unavailable');
    expect(html(<ProgressBar percent={40} label="p" />)).toContain('aria-valuenow="40"');
  });
});

describe('explorer, code and diff', () => {
  const files = [
    { path: 'app/page.tsx', content: 'x', size: 1 },
    { path: 'app/new.tsx', content: 'y', size: 1 },
    { path: 'README.md', content: 'y', size: 1 },
  ];

  it('marks added and changed files and the selection', () => {
    const out = html(<FileTreeView files={files} selected="app/page.tsx" changed={['app/page.tsx', 'app/new.tsx']} added={['app/new.tsx']} onSelect={() => undefined} />);
    expect(out).toContain('aria-current="true"');
    expect(out).toContain('Changed in this version');
    expect(out).toContain('Added in this version');
    expect(out).toContain('aria-expanded="true"');
    expect(out).toContain('aria-label="Generated files"');
  });

  it('filters files', () => {
    const out = html(<FileTreeView files={files} selected={null} changed={[]} filter="readme" onSelect={() => undefined} />);
    expect(out).toContain('README.md');
    expect(out).not.toContain('page.tsx');
    expect(html(<FileTreeView files={files} selected={null} changed={[]} filter="zzz" onSelect={() => undefined} />)).toContain('No files match.');
  });

  it('renders code as escaped, highlighted text with line numbers', () => {
    const out = html(<CodeViewer file={{ path: 'app/page.tsx', content: "<script>alert(1)</script>\nconst a = 'b';", size: 30 }} />);
    expect(out).not.toContain('<script>');
    expect(out).toContain('&lt;script');
    expect(out).toContain('2 lines');
    expect(out).toContain('text-violet-300'); // keyword
    expect(out).toContain('text-emerald-300'); // string
    expect(html(<CodeViewer file={null} />)).toContain('Select a file');
  });

  it('never uses dangerouslySetInnerHTML in the builder', () => {
    const dir = join(process.cwd(), 'features', 'appbuilder');
    for (const f of readdirSync(dir)) {
      expect(readFileSync(join(dir, f), 'utf8')).not.toContain('dangerouslySetInnerHTML');
    }
  });

  it('renders a diff against the base version', () => {
    const out = html(<DiffViewer path="app/page.tsx" baseLabel="v1" oldContent={'a\nb'} newContent={'a\nc'} />);
    expect(out).toContain('Compared with v1');
    expect(out).toContain('+1');
    expect(out).toContain('−1');
    expect(out).toContain('added');
    expect(html(<DiffViewer path="x" baseLabel="v1" oldContent={null} newContent="new" />)).toContain('New file (not in v1)');
    expect(html(<DiffViewer path="x" baseLabel="v1" oldContent="same" newContent="same" />)).toContain('No changes');
  });
});

describe('plan and review tabs', () => {
  const existing = new Set(['app/page.tsx', 'package.json']);

  it('shows requirements, planned files (linked when present) and decisions', () => {
    const out = html(<PlanView version={detail()} existing={existing} onOpenFile={() => undefined} />);
    expect(out).toContain('Add todos');
    expect(out).toContain('Assumption');
    expect(out).toContain('Use local state');
    expect(out).toMatch(/<button[^>]*>app\/page.tsx<\/button>/);
    expect(out).toContain('Not in this version');
    expect(html(<PlanView version={detail({ simulated: true })} existing={existing} onOpenFile={() => undefined} />)).toContain('not by AI');
    expect(html(<PlanView version={detail({ requirements: [], plan: null, kind: 'restore' })} existing={existing} onOpenFile={() => undefined} />)).toContain('No plan recorded');
  });

  it('lists findings by severity with links to files, and states when code was not reviewed', () => {
    const out = html(<ReviewView version={detail()} existing={existing} aiReviewEnabled reviewed="reviewed" onOpenFile={() => undefined} />);
    expect(out.indexOf('Missing key prop')).toBeGreaterThan(-1);
    expect(out).toContain('title="Open app/page.tsx"');
    expect(out).toContain('1 error');
    expect(out).toContain('1 warning');
    expect(out).toContain('Reviewed');
    expect(out).toContain('Nothing was executed');
    const nr = html(<ReviewView version={detail({ review: [] })} existing={existing} aiReviewEnabled reviewed="not_reviewed" onOpenFile={() => undefined} />);
    expect(nr).toContain('Not reviewed');
    expect(nr).toContain('the AI review was unavailable');
    expect(nr).not.toContain('reported no findings');
    const demo = html(<ReviewView version={detail({ simulated: true, review: [] })} existing={existing} aiReviewEnabled reviewed="skipped" onOpenFile={() => undefined} />);
    expect(demo).toContain('needs a configured provider');
    expect(html(<ReviewView version={detail({ inspection: undefined, review: undefined })} existing={existing} aiReviewEnabled reviewed="not_reviewed" onOpenFile={() => undefined} />)).toContain('No review recorded');
  });
});

describe('conversation', () => {
  it('shows requests in order with results, failures, cancellations and demo labels', () => {
    const out = html(
      <ChatHistory
        now={Date.parse('2026-12-07T10:05:00Z')}
        versions={[
          v({ version: 3, kind: 'modify', status: 'cancelled', prompt: 'Add login' }),
          v({ version: 2, kind: 'modify', status: 'failed', prompt: 'Make it blue', error: 'AI provider error (auth)' }),
          v({ simulated: true, provider: 'demo', summary: '[DEMO] template', changed_paths: ['a', 'b'] }),
        ]}
      />,
    );
    expect(out.indexOf('A todo app')).toBeLessThan(out.indexOf('Make it blue'));
    expect(out).toContain('AI provider error (auth)');
    expect(out).toContain('Demo template (not AI)');
    expect(out).toContain('2 files added/changed');
    expect(out).toContain('Cancelled. No files were changed.');
    expect(out).toContain('5 min ago');
  });

  it('explains why the change form is disabled and offers improving an older version', () => {
    const disabled = html(<ChangeForm projectId="p" baseVersion={2} disabledReason="Wait for v3 to finish (or cancel it)." onQueued={() => undefined} />);
    expect(disabled).toContain('Wait for v3 to finish');
    expect(disabled).toMatch(/<textarea[^>]*disabled/);
    const older = html(<ChangeForm projectId="p" baseVersion={3} fromVersion={1} status={status()} onQueued={() => undefined} />);
    expect(older).toContain('Improve this version (v1)');
    expect(older).toContain('Demo mode: no AI call is made');
    expect(older).toContain('Add a dark mode toggle');
    expect(html(<ChangeForm projectId="p" baseVersion={null} onQueued={() => undefined} />)).toContain('Generate');
  });
});

describe('preview', () => {
  const preview = (o: Partial<PreviewOut>): PreviewOut => ({
    id: 'p', version: 2, status: 'blocked', provider: 'disabled', reason: 'No validated isolated runtime is available on this host.',
    missing: ['isolated runtime (container/VM) not installed'], url: null, created_at: '2026-12-07T10:00:00Z', expires_at: null, ...o,
  });

  it('shows the blocked reason and missing prerequisites, never a frame', () => {
    const out = html(<PreviewBody status={status()} preview={preview({})} />);
    expect(out).toContain('Live preview is blocked on this server');
    expect(out).toContain('No validated isolated runtime');
    expect(out).toContain('isolated runtime (container/VM) not installed');
    expect(out).not.toContain('<iframe');
  });

  it('uses the server capability before any preview was requested', () => {
    const out = html(<PreviewBody status={status()} preview={null} />);
    expect(out).toContain('blocked');
    expect(out).toContain('provider not implemented/validated');
    expect(out).not.toContain('<iframe');
  });

  it('shows starting, stopped, failed and expired states without a URL', () => {
    expect(html(<PreviewBody status={status()} preview={preview({ status: 'starting', reason: null, missing: [] })} />)).toContain('Preview starting…');
    expect(html(<PreviewBody status={status()} preview={preview({ status: 'stopped', reason: null, missing: [] })} />)).toContain('Preview stopped');
    expect(html(<PreviewBody status={status()} preview={preview({ status: 'failed', reason: 'Runtime crashed', missing: [] })} />)).toContain('Runtime crashed');
    expect(html(<PreviewBody status={status()} preview={preview({ status: 'expired', reason: null, missing: [] })} />)).toContain('Preview expired');
    const noUrl = html(<PreviewBody status={status()} preview={preview({ status: 'running', reason: null, missing: [] })} />);
    expect(noUrl).toContain('no viewable URL');
    expect(noUrl).not.toContain('<iframe');
  });

  it('frames a preview only when the API reports it running with a safe URL', () => {
    const ok = html(<PreviewBody status={status()} preview={preview({ status: 'running', url: '/preview/p/', reason: null, missing: [] })} />);
    expect(ok).toContain('<iframe');
    expect(ok).toContain('sandbox="allow-scripts allow-forms"');
    expect(ok).not.toContain('allow-same-origin');
    const bad = html(<PreviewBody status={status()} preview={preview({ status: 'running', url: 'javascript:alert(1)', reason: null, missing: [] })} />);
    expect(bad).not.toContain('<iframe');
  });
});

describe('versions and export', () => {
  it('offers restore only to editors and never for the current version', () => {
    const versions = [v({ version: 2 }), v({ version: 1 })];
    const props = { versions, current: 2, viewing: 2, busy: false, onView: () => undefined, onRestore: () => undefined };
    expect(html(<VersionHistory {...props} canEdit />)).toContain('Restore…');
    expect(html(<VersionHistory {...props} canEdit={false} />)).not.toContain('Restore');
    expect(html(<VersionHistory {...props} versions={[v({ version: 2 })]} canEdit />)).not.toContain('Restore');
    const out = html(<VersionHistory {...props} canEdit />);
    expect(out).toContain('current');
    expect(out).toContain('viewing');
    expect(out.indexOf('v2')).toBeLessThan(out.indexOf('v1'));
  });

  it('disables restore while a build runs, with the reason', () => {
    const out = html(<VersionHistory versions={[v({ version: 2 }), v({ version: 1 })]} current={2} viewing={2} canEdit busy onView={() => undefined} onRestore={() => undefined} />);
    expect(out).toContain('Wait for the current build to finish.');
    expect(out).toMatch(/<button[^>]*disabled[^>]*>.*Restore…/s);
  });

  it('compares two versions side by side', () => {
    const out = html(<CompareVersions versions={[v({ version: 2, kind: 'modify', changed_paths: ['x'] }), v({ version: 1 })]} />);
    expect(out).toContain('<table');
    expect(out).toContain('Generated');
    expect(out).toContain('Changed');
    expect(out).toContain('Only v2 touched');
    expect(html(<CompareVersions versions={[v()]} />)).toContain('needs at least two versions');
  });

  it('disables ZIP export, with a reason, when there is nothing to download', () => {
    const none = html(<ExportButton projectId="p" version={null} appName="App" />);
    expect(none).toMatch(/<button[^>]*disabled/);
    expect(none).toContain('No successful version to download yet.');
    expect(html(<ExportButton projectId="p" version={3} appName="App" />)).toContain('Download ZIP');
  });

  it('downloads a ZIP with the server file name and reports API errors', async () => {
    const ok = vi.fn(async () => new Response(new Blob(['PK']), { status: 200, headers: { 'Content-Disposition': `attachment; filename*=UTF-8''todo-v3.zip` } }));
    const res = await appBuilderApi.downloadZip('p/1', 3, ok as unknown as typeof fetch);
    expect(res.filename).toBe('todo-v3.zip');
    expect(ok).toHaveBeenCalledWith('/api/v1/projects/p%2F1/app/versions/3/download', expect.objectContaining({ credentials: 'same-origin' }));
    const fail = vi.fn(async () => new Response(JSON.stringify({ detail: 'Version 3 has no files' }), { status: 409, headers: { 'Content-Type': 'application/json' } }));
    await expect(appBuilderApi.downloadZip('p', 3, fail as unknown as typeof fetch)).rejects.toMatchObject({ message: 'Version 3 has no files', status: 409 });
    const down = vi.fn(async () => {
      throw new TypeError('network');
    });
    await expect(appBuilderApi.downloadZip('p', 3, down as unknown as typeof fetch)).rejects.toMatchObject({ status: 0 });
  });
});

describe('mode labels and landing', () => {
  it('labels demo and AI mode explicitly', () => {
    const demo = html(<ModeBanner status={status()} />);
    expect(demo).toContain('Demo mode: AI is not configured');
    expect(demo).toContain('not AI');
    const ai = html(<ModeBanner status={status({ mode: 'ai', provider: 'anthropic', model: 'claude-opus-5-5', configuration_message: null })} />);
    expect(ai).toContain('AI generation is on');
    expect(ai).toContain('claude-opus-5-5');
    expect(ai).toContain('Up to 4 model calls');
    expect(html(<ModeBadge status={status()} />)).toContain('DEMO · not AI');
    expect(html(<ModeBadge status={status({ mode: 'ai', provider: 'anthropic' })} />)).toContain('AI · anthropic');
  });

  it('renders the prompt box with examples, and the editor-only message', () => {
    const ws = { id: 'w', name: 'Team', description: '', owner_id: 'u', role: 'editor' as const, project_count: 0, created_at: '', updated_at: '' };
    const out = html(<CreateAppForm workspaces={[ws]} status={status()} onCreated={() => undefined} />);
    expect(out).toContain('Describe your app');
    expect(out).toContain('Try an example');
    expect(out).toContain('Generate demo app');
    expect(out).toMatch(/<button[^>]*type="submit"[^>]*disabled/);
    expect(html(<CreateAppForm workspaces={[{ ...ws, role: 'viewer' }]} onCreated={() => undefined} />)).toContain('editor role');
  });

  it('renders app cards with live progress and honest labels', () => {
    const project = { id: 'p1', workspace_id: 'w', name: 'Todo', description: '', status: 'active', role: 'owner', created_at: '', updated_at: '' };
    const active = html(<AppCard item={{ project, latest: v({ status: 'running', stage: 'plan', progress: 20, finished_at: null }) } as never} />);
    expect(active).toContain('href="/builder/p1"');
    expect(active).toContain('aria-valuenow="20"');
    expect(active).toContain('Planning');
    expect(html(<AppCard item={{ project, latest: v({ simulated: true }) } as never} />)).toContain('Demo template (not AI)');
  });
});
