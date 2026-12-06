import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

import type { GitHubConnection, GitHubRepository, ProjectRepository, Snapshot, SnapshotFileContent } from '../lib/github';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: vi.fn() }) }));

const {
  ConnectionList,
  FileView,
  GitHubDisabledNotice,
  LinkedRepositorySummary,
  RepositoryChoices,
  RepositoryManagement,
  SnapshotList,
  SnapshotMetadata,
  TreeListing,
} = await import('../features/github/components');

const html = (node: React.ReactElement) => renderToStaticMarkup(node);
const noop = () => {};

const connection = (o: Partial<GitHubConnection> = {}): GitHubConnection => ({
  id: 'c1', workspace_id: 'w1', installation_id: 42, account_login: 'acme', account_type: 'Organization',
  repository_selection: 'selected', status: 'active', simulated: false, created_at: '2026-12-06T10:00:00Z', revoked_at: null, ...o,
});
const repo = (o: Partial<GitHubRepository> = {}): GitHubRepository => ({
  id: 9001, owner: 'acme', name: 'api', full_name: 'acme/api', default_branch: 'main', private: true,
  html_url: 'https://github.com/acme/api', updated_at: '2026-12-01T00:00:00Z', archived: false, ...o,
});
const snapshot = (o: Partial<Snapshot> = {}): Snapshot => ({
  id: 's1', project_id: 'p1', repository_full_name: 'acme/api', repository_active: true, requested_by: 'u1', branch: 'main', commit_sha: 'abcdef0'.padEnd(40, '1'),
  status: 'completed', error: null, attempts: 1, file_count: 8, stored_bytes: 2048, archive_bytes: 4096,
  skipped: { secret: 2 }, simulated: false, created_at: '2026-12-06T10:00:00Z', started_at: null, finished_at: '2026-12-06T10:00:05Z', ...o,
});

describe('GitHub connections', () => {
  it('lets owners disconnect active connections and labels mock data', () => {
    const out = html(<ConnectionList connections={[connection({ simulated: true })]} canManage onDisconnect={noop} />);
    expect(out).toContain('acme');
    expect(out).toContain('Connected');
    expect(out).toContain('Simulated (mock GitHub)');
    expect(out).toContain('Disconnect');
  });

  it('hides management for non-owners and for revoked connections', () => {
    expect(html(<ConnectionList connections={[connection()]} canManage={false} onDisconnect={noop} />)).not.toContain('Disconnect<');
    const revoked = html(<ConnectionList connections={[connection({ status: 'revoked' })]} canManage onDisconnect={noop} />);
    expect(revoked).toContain('Disconnected');
    expect(revoked).not.toContain('>Disconnect<');
  });

  it('has distinct empty states for owners and others', () => {
    expect(html(<ConnectionList connections={[]} canManage onDisconnect={noop} />)).toContain('Connect a GitHub account');
    expect(html(<ConnectionList connections={[]} canManage={false} onDisconnect={noop} />)).toContain('A workspace owner can connect GitHub');
  });

  it('explains when the integration is disabled', () => {
    const out = html(<GitHubDisabledNotice status={{ mode: 'disabled', enabled: false, simulated: false, reason: 'GitHub integration is disabled.', permissions: {}, limits: {} }} />);
    expect(out).toContain('GitHub integration is disabled.');
    expect(out).toContain('GitHub App');
  });
});

describe('repository selection', () => {
  it('renders an accessible radio list with visibility and default branch', () => {
    const out = html(<RepositoryChoices repositories={[repo(), repo({ id: 2, full_name: 'acme/web', private: false })]} selectedId={9001} onSelect={noop} />);
    expect(out).toContain('<legend');
    expect(out).toContain('type="radio"');
    expect(out).toContain('acme/api');
    expect(out).toContain('Private');
    expect(out).toContain('Public');
    expect(out).toContain('<code>main</code>');
  });

  it('shows an empty state when the installation has no repositories', () => {
    expect(html(<RepositoryChoices repositories={[]} onSelect={noop} />)).toContain('No repositories');
  });
});

describe('linked repository', () => {
  const linked: ProjectRepository = {
    id: 'r1', project_id: 'p1', connection_id: 'c1', connection_status: 'active', github_repository_id: 9001, owner: 'acme',
    name: 'api', full_name: 'acme/api', default_branch: 'main', private: true, html_url: '', simulated: false, auto_ingest: false, created_at: '2026-12-06T10:00:00Z',
  };

  it('summarises the repository', () => {
    const out = html(<LinkedRepositorySummary repo={linked} />);
    expect(out).toContain('acme/api');
    expect(out).not.toContain('disconnected');
  });

  it('warns when the connection was revoked', () => {
    expect(html(<LinkedRepositorySummary repo={{ ...linked, connection_status: 'revoked' }} />)).toContain('disconnected');
  });
});

describe('snapshots', () => {
  it('links completed snapshots and shows progress states', () => {
    const out = html(<SnapshotList snapshots={[snapshot(), snapshot({ id: 's2', status: 'ingesting' })]} canRetry onRetry={noop} />);
    expect(out).toContain('href="/snapshots/s1"');
    expect(out).not.toContain('href="/snapshots/s2"');
    expect(out).toContain('abcdef0');
    expect(out).toContain('ingesting');
    expect(out).toContain('8 files');
  });

  it('offers retry on failed snapshots only to those allowed', () => {
    const failed = snapshot({ status: 'failed', error: 'Repository archive is malformed' });
    const editor = html(<SnapshotList snapshots={[failed]} canRetry onRetry={noop} />);
    expect(editor).toContain('Repository archive is malformed');
    expect(editor).toContain('Retry ingestion');
    expect(html(<SnapshotList snapshots={[failed]} canRetry={false} onRetry={noop} />)).not.toContain('Retry ingestion');
  });

  it('has an empty state', () => {
    expect(html(<SnapshotList snapshots={[]} canRetry onRetry={noop} />)).toContain('No snapshots yet');
  });

  it('shows provenance metadata', () => {
    const out = html(<SnapshotMetadata snapshot={snapshot()} />);
    expect(out).toContain('abcdef0'.padEnd(40, '1'));
    expect(out).toContain('2 secret or credential files');
    expect(out).toContain('4.0 KB');
  });
});

describe('snapshot browsing', () => {
  it('lists directories before files, relative to the current directory', () => {
    const out = html(<TreeListing tree={{ path: 'src', directories: ['app'], files: [{ path: 'src/main.py', size: 10, sha256: 'x', content_status: 'stored' }], next_after: null }} onOpenDir={noop} onOpenFile={noop} />);
    expect(out).toContain('app/');
    expect(out).toContain('main.py');
    expect(out).not.toContain('src/main.py<');
    expect(out.indexOf('app/')).toBeLessThan(out.indexOf('main.py'));
    expect(out).toContain('aria-label="Contents of src"');
  });

  const file = (o: Partial<SnapshotFileContent>): SnapshotFileContent => ({ path: 'a.txt', size: 3, sha256: 'f'.repeat(64), content_status: 'stored', content: 'abc', ...o });

  it('renders text files as escaped text, never as HTML', () => {
    const out = html(<FileView file={file({ content: '<script>alert(1)</script>' })} />);
    expect(out).toContain('&lt;script&gt;');
    expect(out).not.toContain('<script>');
  });

  it('explains binary and oversized files instead of showing content', () => {
    expect(html(<FileView file={file({ content_status: 'binary', content: null })} />)).toContain('Binary file');
    expect(html(<FileView file={file({ content_status: 'too_large', content: null })} />)).toContain('size limit');
  });
});

describe('Phase 4.2', () => {
  it('labels snapshots of previous repositories and webhook-triggered ones, and never offers retry for history', () => {
    const out = html(
      <SnapshotList
        snapshots={[
          snapshot({ id: 'old', status: 'failed', repository_active: false, repository_full_name: 'acme/old' }),
          snapshot({ id: 'hook', requested_by: null }),
        ]}
        canRetry
        onRetry={noop}
      />,
    );
    expect(out).toContain('Previous repository: acme/old');
    expect(out).toContain('Push webhook');
    expect(out).not.toContain('Retry ingestion');
  });

  it('offers change, unlink and the auto-ingest toggle, explaining when webhooks are off', () => {
    const repo: ProjectRepository = {
      id: 'r1', project_id: 'p1', connection_id: 'c1', connection_status: 'active', github_repository_id: 1, owner: 'acme',
      name: 'api', full_name: 'acme/api', default_branch: 'main', private: false, html_url: '', simulated: false, auto_ingest: true,
      created_at: '2026-12-06T10:00:00Z',
    };
    const off = html(<RepositoryManagement repo={repo} webhooksEnabled={false} pending={false} onToggleAutoIngest={noop} onChange={noop} onUnlink={noop} />);
    expect(off).toContain('Change repository');
    expect(off).toContain('Unlink');
    expect(off).toContain('checked=""');
    expect(off).toContain('webhooks are not configured');
    const on = html(<RepositoryManagement repo={repo} webhooksEnabled pending={false} onToggleAutoIngest={noop} onChange={noop} onUnlink={noop} />);
    expect(on).not.toContain('webhooks are not configured');
  });

  it('shows Load more only while the directory has further pages', () => {
    const page = { path: '', directories: ['a'], files: [], next_after: 'd:a' };
    expect(html(<TreeListing tree={page} onOpenDir={noop} onOpenFile={noop} onLoadMore={noop} />)).toContain('Load more');
    expect(html(<TreeListing tree={{ ...page, next_after: null }} onOpenDir={noop} onOpenFile={noop} onLoadMore={noop} />)).not.toContain('Load more');
  });
});
