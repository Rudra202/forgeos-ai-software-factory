import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

import {
  buildPollInterval,
  defaultFile,
  downloadUrl,
  fileTree,
  formatBytes,
  sourceLabel,
  type AppState,
  type BuilderStatus,
  type VersionSummary,
} from '../lib/appbuilder';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));

const { ChatHistory, CodeViewer, FileTreeView, ModeBanner, PreviewPanel, VersionHistory } = await import(
  '../features/appbuilder/components'
);

const html = (node: React.ReactElement) => renderToStaticMarkup(node);

const v = (o: Partial<VersionSummary> = {}): VersionSummary => ({
  version: 1, kind: 'generate', status: 'succeeded', prompt: 'A todo app', base_version: null, summary: 'Built it',
  provider: 'anthropic', model: 'claude-opus-5-5', simulated: false, error: null, changed_paths: ['app/page.tsx'],
  deleted_paths: [], created_at: '2026-12-07T10:00:00Z', finished_at: '2026-12-07T10:01:00Z', ...o,
});

const status = (o: Partial<BuilderStatus> = {}): BuilderStatus => ({
  mode: 'demo', provider: 'demo', model: null, requested_provider: 'mock',
  configuration_message: 'No AI provider is configured. Set FORGE_LLM_API_KEY.', stack: 'nextjs-react-typescript',
  preview_available: false, preview_message: 'Live preview is unavailable: no validated sandbox.', max_requests_per_hour: 30, ...o,
});

describe('app builder helpers', () => {
  it('builds a directories-first tree', () => {
    const rows = fileTree(['package.json', 'app/page.tsx', 'app/layout.tsx', 'components/ui/Button.tsx', 'README.md']);
    expect(rows.map((r) => `${'  '.repeat(r.depth)}${r.name}${r.isDir ? '/' : ''}`)).toEqual([
      'app/', '  layout.tsx', '  page.tsx', 'components/', '  ui/', '    Button.tsx', 'README.md', 'package.json',
    ]);
  });

  it('labels demo output honestly and never as AI', () => {
    expect(sourceLabel(v({ simulated: true, provider: 'demo' }))).toBe('Demo template (not AI)');
    expect(sourceLabel(v())).toBe('AI: anthropic / claude-opus-5-5');
    expect(sourceLabel(v({ status: 'failed' }))).toBe('');
    expect(sourceLabel(v({ kind: 'restore', simulated: true }))).toContain('demo');
  });

  it('polls only while a build is active', () => {
    const app = { active_version: null } as AppState;
    expect(buildPollInterval(undefined)).toBeNull();
    expect(buildPollInterval(app)).toBeNull();
    expect(buildPollInterval({ ...app, active_version: 2 })).toBe(2000);
  });

  it('picks a sensible default file, formats sizes and encodes the download URL', () => {
    expect(defaultFile(['README.md', 'app/page.tsx'])).toBe('app/page.tsx');
    expect(defaultFile(['x.ts'])).toBe('x.ts');
    expect(defaultFile([])).toBeNull();
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2.0 KB');
    expect(downloadUrl('a/b', 3)).toBe('/api/v1/projects/a%2Fb/app/versions/3/download');
  });
});

describe('app builder components', () => {
  it('shows the demo-mode configuration message and the AI mode banner', () => {
    expect(html(<ModeBanner status={status()} />)).toContain('Demo mode: AI is not configured');
    const ai = html(<ModeBanner status={status({ mode: 'ai', provider: 'anthropic', model: 'claude-opus-5-5', configuration_message: null })} />);
    expect(ai).toContain('AI generation is on');
    expect(ai).toContain('claude-opus-5-5');
  });

  it('states that preview is unavailable', () => {
    const out = html(<PreviewPanel status={status()} />);
    expect(out).toContain('Live preview unavailable');
    expect(out).toContain('no validated sandbox');
  });

  it('renders code as escaped text with line numbers', () => {
    const out = html(<CodeViewer file={{ path: 'app/page.tsx', content: '<script>alert(1)</script>\nline2', size: 30 }} />);
    expect(out).not.toContain('<script>');
    expect(out).toContain('&lt;script&gt;');
    expect(out).toContain('2 lines');
  });

  it('marks changed files in the tree', () => {
    const out = html(
      <FileTreeView
        files={[{ path: 'app/page.tsx', content: 'x', size: 1 }, { path: 'README.md', content: 'y', size: 1 }]}
        selected="app/page.tsx"
        changed={['app/page.tsx']}
        onSelect={() => undefined}
      />,
    );
    expect(out).toContain('aria-current="true"');
    expect(out).toContain('Changed in this version');
  });

  it('shows the conversation with failures and demo labels', () => {
    const out = html(
      <ChatHistory
        versions={[
          v({ version: 2, kind: 'modify', status: 'failed', prompt: 'Make it blue', error: 'AI provider error (auth)' }),
          v({ simulated: true, provider: 'demo', summary: '[DEMO] template' }),
        ]}
      />,
    );
    expect(out.indexOf('A todo app')).toBeLessThan(out.indexOf('Make it blue'));
    expect(out).toContain('AI provider error (auth)');
    expect(out).toContain('Demo template (not AI)');
  });

  it('offers restore only to editors and not for the current version', () => {
    const versions = [v({ version: 2 }), v({ version: 1 })];
    const props = { versions, current: 2, viewing: 2, busy: false, onView: () => undefined, onRestore: () => undefined };
    expect(html(<VersionHistory {...props} canEdit />)).toContain('Restore');
    expect(html(<VersionHistory {...props} canEdit={false} />)).not.toContain('Restore');
    expect(html(<VersionHistory {...props} versions={[v({ version: 2 })]} canEdit />)).not.toContain('Restore');
  });
});
