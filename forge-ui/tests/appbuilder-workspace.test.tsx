/**
 * The builder workspace and pages rendered with fixture API data (no network, no DB).
 * `useApiData` is replaced by a synchronous fake: a mocked API function returns its fixture directly,
 * and a pending promise stays "loading", so each page state can be rendered statically.
 */

import { renderToStaticMarkup } from 'react-dom/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { AppListItem, AppState, BuilderStatus, VersionDetail, VersionSummary } from '../lib/appbuilder';

const fixtures: {
  status: BuilderStatus | Error | 'loading';
  app: AppState | Error | 'loading';
  version: VersionDetail | 'loading';
  list: AppListItem[] | 'loading';
} = { status: 'loading', app: 'loading', version: 'loading', list: 'loading' };

const pending = () => new Promise(() => undefined);
const fx = <T,>(value: T | Error | 'loading') => (value === 'loading' ? pending() : value instanceof Error ? { __error: value } : value);

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/builder/p1',
  useParams: () => ({ id: 'p1' }),
}));
vi.mock('@/hooks/useApiData', () => ({
  useApiData: (loader: (s: AbortSignal) => unknown) => {
    const out = loader(new AbortController().signal) as unknown;
    const reload = () => undefined;
    if (out instanceof Promise) return { status: 'loading', reload };
    if (out && typeof out === 'object' && '__error' in out) {
      const e = (out as { __error: Error & { status?: number } }).__error;
      return { status: 'error', error: { message: e.message, status: e.status ?? 500 }, reload };
    }
    return { status: 'ready', data: out, reload };
  },
  useMutation: () => ({ pending: false, run: vi.fn() }),
}));
vi.mock('@/lib/aiSelection', () => ({
  useAiSelection: () => ({ selection: null, setSelection: vi.fn(), providers: null, status: 'loading', refresh: vi.fn(), unconfirmed: false }),
  selectionBlocker: () => null,
}));
vi.mock('@/features/ai/components', () => ({
  ProviderPicker: ({ idPrefix }: { idPrefix?: string }) => <div data-provider-picker={idPrefix} />,
}));
vi.mock('@/features/workspaces/api', () => ({
  workspacesApi: { list: () => [{ id: 'w', name: 'Team', description: '', owner_id: 'u', role: 'editor', project_count: 1, created_at: '', updated_at: '' }] },
}));
vi.mock('@/features/appbuilder/api', () => ({
  appBuilderApi: {
    status: () => fx(fixtures.status),
    get: () => fx(fixtures.app),
    version: () => fx(fixtures.version),
    list: () => fx(fixtures.list),
    preview: () => null,
    events: () => pending(),
  },
}));

const { BuilderWorkspace, saveState } = await import('../features/appbuilder/workspace');
const { default: BuilderPage } = await import('../app/(app)/builder/page');
const { default: BuilderProjectPage } = await import('../app/(app)/builder/[id]/page');
const { AppShell } = await import('../components/AppShell');

const html = (node: React.ReactElement) => renderToStaticMarkup(node);

const v = (o: Partial<VersionSummary> = {}): VersionSummary => ({
  version: 2, kind: 'modify', status: 'succeeded', prompt: 'Add a filter', base_version: 1, summary: 'Added a filter',
  provider: 'demo', model: null, simulated: true, error: null, changed_paths: ['app/page.tsx'], deleted_paths: [],
  created_at: '2026-12-07T10:00:00Z', finished_at: '2026-12-07T10:00:20Z', stage: 'ready', progress: 100, model_calls: 0, source_version: null, ...o,
});

const status: BuilderStatus = {
  mode: 'demo', provider: 'demo', model: null, requested_provider: 'mock', configuration_message: 'Set FORGE_LLM_API_KEY.',
  stack: 'nextjs', preview_available: false, preview_message: 'Preview unavailable.', max_requests_per_hour: 30,
  preview: { provider: 'disabled', available: false, reason: 'No isolated runtime.', missing: ['isolated runtime (container/VM) not installed'] },
};

const project = (role = 'owner', st = 'active') => ({ id: 'p1', workspace_id: 'w', name: 'Expense tracker', description: '', status: st, role, created_at: '', updated_at: '' });

const app = (o: Partial<AppState> = {}): AppState => ({
  project: project() as AppState['project'],
  current_version: 2,
  active_version: null,
  versions: [v(), v({ version: 1, kind: 'generate', base_version: null, prompt: 'An expense tracker' })],
  ...o,
});

const detail: VersionDetail = {
  ...v(),
  files: [
    { path: 'app/page.tsx', content: "'use client';\nexport default function Page() { return <main>Hi</main>; }", size: 70 },
    { path: 'package.json', content: '{"name":"x"}', size: 12 },
  ],
  requirements: [],
  plan: null,
  inspection: [],
  review: [],
  improved: false,
};

beforeEach(() => {
  fixtures.status = status;
  fixtures.app = app();
  fixtures.version = detail;
  fixtures.list = [];
});

describe('builder workspace', () => {
  it('renders the IDE layout: header, explorer, code, assistant panels', () => {
    const out = html(<BuilderWorkspace projectId="p1" />);
    expect(out).toContain('<h1');
    expect(out).toContain('Expense tracker');
    expect(out).toContain('Saved · v2');
    expect(out).toContain('DEMO · not AI');
    expect(out).toContain('aria-label="Explorer"');
    expect(out).toContain('aria-label="Generated files"');
    expect(out).toContain('Source of app/page.tsx');
    expect(out).toContain('Changes vs v1');
    expect(out).toContain('Generated code');
    expect(out).toContain('role="tablist"');
    expect(out).toContain('Download ZIP');
    expect(out).toContain('href="/builder"');
    // Demo mode is labelled at page level.
    expect(out).toContain('Every result is a labelled demo template, not AI.');
  });

  it('is responsive: one panel at a time below lg, three columns above', () => {
    const out = html(<BuilderWorkspace projectId="p1" />);
    expect(out).toMatch(/class="[^"]*lg:hidden[^"]*"[^>]*>\s*<div role="tablist" aria-label="Workspace panels"/);
    // One connected workbench: explorer | editor | assistant, widths from CSS variables (explorer toggle, resizable side).
    expect(out).toContain('xl:grid-cols-[var(--ab-explorer)_minmax(0,1fr)_var(--ab-side)]');
    expect(out).toContain('lg:grid-cols-[min(var(--ab-explorer),13rem)_minmax(0,1fr)_min(var(--ab-side),22rem)]');
    expect(out).toContain('--ab-explorer:15rem');
    expect(out).toContain('--ab-side:26rem');
    expect(out).toContain('role="separator" aria-orientation="vertical" aria-label="Resize the assistant panel"');
    // Explorer and assistant are hidden on small screens until chosen; the code panel is shown.
    expect(out).toMatch(/aria-label="Explorer" class="[^"]*hidden[^"]*lg:flex/);
    expect(out).toMatch(/aria-label="Assistant" class="[^"]*hidden lg:flex/);
    expect(out).not.toMatch(/aria-label="Editor" class="[^"]*hidden lg:flex/);
  });

  it('shows a running build: cancel for editors, live state in header, change form disabled with the reason', () => {
    fixtures.app = app({ active_version: 3, versions: [v({ version: 3, status: 'running', stage: 'generate', progress: 40, finished_at: null }), ...app().versions] });
    const out = html(<BuilderWorkspace projectId="p1" />);
    expect(out).toContain('Building v3 · Generating files');
    expect(out).toContain('Cancel build');
    expect(out).toContain('Wait for v3 to finish (or cancel it).');
  });

  it('hides mutations from viewers and explains why', () => {
    fixtures.app = app({ project: project('viewer') as AppState['project'], active_version: 3, versions: [v({ version: 3, status: 'running', finished_at: null }), v()] });
    const out = html(<BuilderWorkspace projectId="p1" />);
    expect(out).not.toContain('Cancel build');
    expect(out).toContain('viewer role');
    expect(out).not.toContain('Restore…');
  });

  it('shows the real provider and model for a free OpenAI-compatible provider', () => {
    fixtures.status = { ...status, mode: 'ai', provider: 'openrouter', model: 'meta-llama/llama-3.3-70b-instruct:free', requested_provider: 'openrouter', configuration_message: null };
    const out = html(<BuilderWorkspace projectId="p1" />);
    expect(out).toContain('AI · openrouter / meta-llama/llama-3.3-70b-instruct:free');
    expect(out).not.toContain('DEMO · not AI');
    expect(out).not.toContain('billed');
  });

  it('offers user-controlled approval of the shown version, pending by default', () => {
    const out = html(<BuilderWorkspace projectId="p1" />);
    expect(out).toContain('aria-label="Review decision for v2"');
    expect(out).toContain('Awaiting review');
    expect(out).toContain('Request changes');
    expect(out).toContain('Approve');
    expect(out).toContain('Demo template output, not AI.');
  });

  it('shows a recorded approval and flags error findings before approval', () => {
    fixtures.version = { ...detail, approval: { version: 2, decision: 'approved', note: 'LGTM', by: 'Alice', at: '2026-12-07T10:01:00Z' } };
    let out = html(<BuilderWorkspace projectId="p1" />);
    expect(out).toContain('Approved');
    expect(out).toContain('by Alice');
    expect(out).toContain('LGTM');
    fixtures.version = { ...detail, review: [{ id: 'V1', severity: 'error', path: 'app/page.tsx', message: 'XSS', source: 'review' }] };
    out = html(<BuilderWorkspace projectId="p1" />);
    expect(out).toContain('1 error finding');
    expect(out).toContain('check the Review tab first.');
  });

  it('shows the approval state to viewers without decision controls', () => {
    fixtures.app = app({ project: project('viewer') as AppState['project'] });
    const out = html(<BuilderWorkspace projectId="p1" />);
    expect(out).toContain('Awaiting review');
    expect(out).not.toContain('Request changes');
  });

  it('offers a provider picker on the change form, and rebuild with another provider for a failed latest build', () => {
    fixtures.app = app({ versions: [v({ version: 3, status: 'failed', provider: 'groq', model: 'openai/gpt-oss-20b', simulated: false, error: 'AI provider error (rate_limit): limit.' }), ...app().versions] });
    const out = html(<BuilderWorkspace projectId="p1" />);
    expect(out).not.toContain('data-provider-picker="ab-change-ai"'); // one global selector, not a dropdown per form
    expect(out).toContain('change it in the header');
    expect(out).toContain('aria-label="Rebuild v3"');
    expect(out).toContain('data-provider-picker="ab-rebuild-ai"');
    expect(out).toContain('with groq / openai/gpt-oss-20b');
    // The full error is stated once (rebuild bar); chat shows the headline only.
    expect(out.split('AI provider error (rate_limit)').length - 1).toBeLessThanOrEqual(2);
    expect(out).toContain('AI provider error (rate_limit)');
  });

  it('does not offer rebuild to viewers, while a build runs, or when the latest build succeeded', () => {
    expect(html(<BuilderWorkspace projectId="p1" />)).not.toContain('Rebuild v');
    const failed = v({ version: 3, status: 'failed' });
    fixtures.app = app({ project: project('viewer') as AppState['project'], versions: [failed, ...app().versions] });
    expect(html(<BuilderWorkspace projectId="p1" />)).not.toContain('Rebuild v');
    fixtures.app = app({ active_version: 4, versions: [v({ version: 4, status: 'running', finished_at: null }), failed, ...app().versions] });
    expect(html(<BuilderWorkspace projectId="p1" />)).not.toContain('Rebuild v');
  });

  it('marks archived projects read-only', () => {
    fixtures.app = app({ project: project('owner', 'archived') as AppState['project'] });
    const out = html(<BuilderWorkspace projectId="p1" />);
    expect(out).toContain('archived');
    expect(out).toContain('This project is archived: read-only.');
  });

  it('shows a first build in progress before any files exist', () => {
    fixtures.app = app({ current_version: null, active_version: 1, versions: [v({ version: 1, kind: 'generate', status: 'queued', stage: null, finished_at: null })] });
    const out = html(<BuilderWorkspace projectId="p1" />);
    expect(out).toContain('Building v1…');
    expect(out).toContain('Waiting for a worker.');
    expect(out).toContain('Files appear when the first build completes.');
    expect(out).toContain('No successful version to download yet.');
  });

  it('shows a failed latest version honestly', () => {
    fixtures.app = app({ versions: [v({ version: 3, status: 'failed', error: 'truncated' }), ...app().versions] });
    expect(html(<BuilderWorkspace projectId="p1" />)).toContain('v3 failed · v2 is current');
  });

  it('shows loading skeletons and API errors', () => {
    fixtures.app = 'loading';
    expect(html(<BuilderWorkspace projectId="p1" />)).toContain('aria-label="Loading app"');
    fixtures.app = Object.assign(new Error('Not found'), { status: 404 });
    expect(html(<BuilderWorkspace projectId="p1" />)).toContain('App not found, or you do not have access to it.');
    fixtures.app = new Error('Cannot reach the ForgeOS API');
    const err = html(<BuilderWorkspace projectId="p1" />);
    expect(err).toContain('Cannot reach the ForgeOS API');
    expect(err).toContain('Retry');
    fixtures.app = app();
    fixtures.version = 'loading';
    expect(html(<BuilderWorkspace projectId="p1" />)).toContain('aria-label="Loading files"');
  });

  it('summarises save state from the version list', () => {
    expect(saveState({ current_version: 2, active_version: null, versions: [v()] }).text).toBe('Saved · v2');
    expect(saveState({ current_version: null, active_version: null, versions: [] }).text).toBe('Nothing built yet');
    expect(saveState({ current_version: 2, active_version: null, versions: [v({ version: 3, status: 'cancelled' }), v()] }).text).toBe('v3 cancelled · v2 is current');
  });
});

describe('builder navigation and pages', () => {
  it('routes /builder/[id] to the workspace', () => {
    expect(html(<BuilderProjectPage />)).toContain('Expense tracker');
  });

  it('renders the landing hero, prompt box and app cards linking to the workspace', () => {
    fixtures.list = [{ project: project() as AppState['project'], latest: v() }];
    const out = html(<BuilderPage />);
    expect(out).toContain('What do you want to build?');
    expect(out).toContain('id="app-prompt"');
    expect(out).toContain('href="/builder/p1"');
    expect(out).toContain('Demo mode: AI is not configured');
  });

  it('shows loading, empty and error states on the landing page', () => {
    fixtures.list = 'loading';
    expect(html(<BuilderPage />)).toContain('aria-label="Loading apps"');
    fixtures.list = [];
    expect(html(<BuilderPage />)).toContain('No apps yet');
    fixtures.status = new Error('status down');
    expect(html(<BuilderPage />)).toContain('Builder status unavailable: status down');
  });

  it('keeps App builder in the main navigation, active on builder routes', () => {
    const out = html(
      <AppShell user={{ id: 'u', email: 'a@example.test', display_name: 'A', created_at: '' }} onLogout={async () => undefined}>
        <p>child</p>
      </AppShell>,
    );
    const link = /<a[^>]*>App builder<\/a>/.exec(out)?.[0] ?? '';
    expect(link).toContain('href="/builder"');
    expect(link).toContain('font-medium');
  });
});
