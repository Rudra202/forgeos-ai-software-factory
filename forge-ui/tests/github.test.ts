import { afterEach, describe, expect, it, vi } from 'vitest';

import { githubApi } from '../features/github/api';
import {
  callbackMessage,
  canManageConnections,
  canUseRepository,
  formatBytes,
  isSafeAuthorizeUrl,
  mergeTreePages,
  parentPath,
  pathSegments,
  shortSha,
  skippedSummary,
  snapshotPollInterval,
  snapshotStatusTone,
} from '../lib/github';

const ORIGIN = 'http://localhost:3000';

describe('permissions', () => {
  it('lets only owners manage connections', () => {
    expect(canManageConnections('owner')).toBe(true);
    expect(canManageConnections('editor')).toBe(false);
    expect(canManageConnections('viewer')).toBe(false);
  });

  it('lets editors and owners use repositories on active projects only', () => {
    expect(canUseRepository('editor')).toBe(true);
    expect(canUseRepository('owner', 'active')).toBe(true);
    expect(canUseRepository('viewer')).toBe(false);
    expect(canUseRepository('owner', 'archived')).toBe(false);
  });
});

describe('formatting', () => {
  it('shortens only real commit SHAs', () => {
    expect(shortSha('a'.repeat(40))).toBe('aaaaaaa');
    expect(shortSha('main')).toBe('main');
  });

  it('formats byte sizes', () => {
    expect(formatBytes(0)).toBe('0 B');
    expect(formatBytes(1536)).toBe('1.5 KB');
    expect(formatBytes(50 * 1024 * 1024)).toBe('50 MB');
    expect(formatBytes(-1)).toBe('—');
  });

  it('summarises skipped files in a stable, readable order', () => {
    expect(skippedSummary({ secret: 2, excluded_dir: 1, symlink: 0 })).toBe('1 dependency, build or VCS files, 2 secret or credential files');
    expect(skippedSummary({})).toBe('none');
    expect(skippedSummary({ new_reason: 3 })).toBe('3 new reason');
  });

  it('maps snapshot statuses to tones', () => {
    expect(snapshotStatusTone('completed')).toBe('green');
    expect(snapshotStatusTone('failed')).toBe('red');
    expect(snapshotStatusTone('ingesting')).toBe('indigo');
    expect(snapshotStatusTone('queued')).toBe('neutral');
  });
});

describe('snapshot polling', () => {
  it('polls only while a snapshot is queued or ingesting', () => {
    expect(snapshotPollInterval([{ status: 'queued' }])).toBe(1500);
    expect(snapshotPollInterval([{ status: 'completed' }, { status: 'ingesting' }])).toBe(1500);
    expect(snapshotPollInterval([{ status: 'completed' }, { status: 'failed' }])).toBeNull();
    expect(snapshotPollInterval(undefined)).toBeNull();
  });
});

describe('paths', () => {
  it('builds breadcrumb segments and parents without traversal', () => {
    expect(pathSegments('src/app/main.py')).toEqual([
      { name: 'src', path: 'src' },
      { name: 'app', path: 'src/app' },
      { name: 'main.py', path: 'src/app/main.py' },
    ]);
    expect(pathSegments('../a/./b')).toEqual([{ name: 'a', path: 'a' }, { name: 'b', path: 'a/b' }]);
    expect(parentPath('src/app')).toBe('src');
    expect(parentPath('src')).toBe('');
  });
});

describe('connection callback', () => {
  it('maps fixed reason codes and never echoes unknown text', () => {
    expect(callbackMessage('connected', null)).toEqual({ tone: 'green', text: 'GitHub connected.' });
    expect(callbackMessage('error', 'invalid_state')?.text).toContain('expired');
    expect(callbackMessage('error', '<script>alert(1)</script>')).toEqual({ tone: 'red', text: 'Connecting GitHub failed.' });
    expect(callbackMessage(null, null)).toBeNull();
  });

  it('follows only GitHub or our own callback when connecting', () => {
    expect(isSafeAuthorizeUrl('https://github.com/apps/forgeos/installations/new?state=x', ORIGIN)).toBe(true);
    expect(isSafeAuthorizeUrl('http://localhost:3000/api/v1/github/callback?code=mock', ORIGIN)).toBe(true);
    expect(isSafeAuthorizeUrl('/api/v1/github/callback?code=mock', ORIGIN)).toBe(true);
    expect(isSafeAuthorizeUrl('https://evil.example.com/github.com', ORIGIN)).toBe(false);
    expect(isSafeAuthorizeUrl('https://github.com.evil.example/x', ORIGIN)).toBe(false);
    expect(isSafeAuthorizeUrl('http://github.com/apps/x', ORIGIN)).toBe(false);
    expect(isSafeAuthorizeUrl('javascript:alert(1)', ORIGIN)).toBe(false);
    expect(isSafeAuthorizeUrl('http://localhost:3000/dashboard', ORIGIN)).toBe(false);
  });
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('githubApi', () => {
  it('uses same-origin paths, encodes ids and sends the CSRF header only on mutations', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => jsonResponse({}));
    vi.stubGlobal('fetch', fetchMock);

    await githubApi.connections('w 1');
    await githubApi.startConnect('w1');
    await githubApi.disconnect('w1', 'c/1');
    await githubApi.repositories('w1', 'c1', 2, 50);
    await githubApi.linkRepository('p1', { connection_id: 'c1', repository_id: 9001 });
    await githubApi.requestSnapshot('p1');
    await githubApi.requestSnapshot('p1', 'develop');
    await githubApi.retrySnapshot('s1');
    await githubApi.tree('s1', 'src/app');
    await githubApi.file('s1', 'src/a b.py');
    await githubApi.files('s1', { prefix: 'src', after: 'src/a.py', limit: 10 });

    const calls = fetchMock.mock.calls.map(([url, init]) => [url, init.method, init.headers['X-Forge-Request'], init.body]);
    expect(calls).toEqual([
      ['/api/v1/workspaces/w%201/github/connections', 'GET', undefined, undefined],
      ['/api/v1/workspaces/w1/github/connect', 'POST', '1', undefined],
      ['/api/v1/workspaces/w1/github/connections/c%2F1', 'DELETE', '1', undefined],
      ['/api/v1/workspaces/w1/github/connections/c1/repositories?page=2&per_page=50', 'GET', undefined, undefined],
      ['/api/v1/projects/p1/repository', 'PUT', '1', JSON.stringify({ connection_id: 'c1', repository_id: 9001 })],
      ['/api/v1/projects/p1/repository/snapshots', 'POST', '1', '{}'],
      ['/api/v1/projects/p1/repository/snapshots', 'POST', '1', JSON.stringify({ branch: 'develop' })],
      ['/api/v1/snapshots/s1/retry', 'POST', '1', undefined],
      ['/api/v1/snapshots/s1/tree?path=src%2Fapp', 'GET', undefined, undefined],
      ['/api/v1/snapshots/s1/file?path=src%2Fa+b.py', 'GET', undefined, undefined],
      ['/api/v1/snapshots/s1/files?prefix=src&after=src%2Fa.py&limit=10', 'GET', undefined, undefined],
    ]);
  });

  it('surfaces API errors such as 409 for a revoked connection', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ detail: 'This GitHub connection was disconnected; reconnect GitHub' }, 409)));
    await expect(githubApi.requestSnapshot('p1')).rejects.toMatchObject({ status: 409, message: expect.stringContaining('reconnect') });
  });
});

describe('Phase 4.2 helpers', () => {
  it('follows only the authorization origin the server reports (GitHub Enterprise Server)', () => {
    const ghes = 'https://ghe.corp.example';
    expect(isSafeAuthorizeUrl('https://ghe.corp.example/apps/forgeos/installations/new?state=x', ORIGIN, ghes)).toBe(true);
    expect(isSafeAuthorizeUrl('https://github.com/apps/forgeos/installations/new', ORIGIN, ghes)).toBe(false);
    expect(isSafeAuthorizeUrl('http://ghe.corp.example/apps/x', ORIGIN, ghes)).toBe(false);
    expect(isSafeAuthorizeUrl('https://ghe.corp.example.evil.example/apps/x', ORIGIN, ghes)).toBe(false);
    expect(isSafeAuthorizeUrl('https://ghe.corp.example/apps/x', ORIGIN, 'http://ghe.corp.example')).toBe(false);
    expect(isSafeAuthorizeUrl('https://github.com/apps/x', ORIGIN, 'https://github.com')).toBe(true);
    expect(isSafeAuthorizeUrl('https://api.github.com/apps/x', ORIGIN)).toBe(false); // github.com only by default
    expect(isSafeAuthorizeUrl('/api/v1/github/callback?code=mock', ORIGIN, null)).toBe(true);
  });

  it('merges tree pages in order and keeps the latest cursor', () => {
    const first = { path: 'src', directories: ['a'], files: [], next_after: 'd:src/a' };
    const second = { path: 'src', directories: ['b'], files: [{ path: 'src/x.py', size: 1, sha256: 'h', content_status: 'stored' as const }], next_after: null };
    expect(mergeTreePages(first, second)).toEqual({ path: 'src', directories: ['a', 'b'], files: second.files, next_after: null });
  });
});

describe('githubApi (Phase 4.2)', () => {
  it('relinks with replace, toggles auto-ingest, unlinks and pages the tree', async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string, init: { method: string }) =>
      init.method === 'DELETE' ? new Response(null, { status: 204 }) : jsonResponse({}));
    vi.stubGlobal('fetch', fetchMock);
    await githubApi.linkRepository('p1', { connection_id: 'c1', repository_id: 2, replace: true });
    await githubApi.updateRepository('p1', { auto_ingest: true });
    await githubApi.unlinkRepository('p1');
    await githubApi.tree('s1', '', undefined, { after: 'f:a.txt', limit: 100 });
    await githubApi.tree('s1');
    const calls = fetchMock.mock.calls.map(([url, init]) => [url, init.method, init.headers['X-Forge-Request'], init.body]);
    expect(calls).toEqual([
      ['/api/v1/projects/p1/repository', 'PUT', '1', JSON.stringify({ connection_id: 'c1', repository_id: 2, replace: true })],
      ['/api/v1/projects/p1/repository', 'PATCH', '1', JSON.stringify({ auto_ingest: true })],
      ['/api/v1/projects/p1/repository', 'DELETE', '1', undefined],
      ['/api/v1/snapshots/s1/tree?after=f%3Aa.txt&limit=100', 'GET', undefined, undefined],
      ['/api/v1/snapshots/s1/tree', 'GET', undefined, undefined],
    ]);
  });
});
