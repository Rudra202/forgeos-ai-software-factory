'use client';

import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { useEffect, useState } from 'react';

import { Breadcrumbs, Button, Card, ErrorState, LoadingState } from '@/components/ui';
import { githubApi } from '@/features/github/api';
import { FileView, SimulatedBadge, SnapshotMetadata, TreeListing } from '@/features/github/components';
import { projectsApi } from '@/features/projects/api';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { actionErrorMessage } from '@/lib/api';
import { baseName, mergeTreePages, parentPath, pathSegments, shortSha, type SnapshotTree } from '@/lib/github';
import { parseLineRange } from '@/lib/intelligence';

/** Read-only snapshot browser. Directory, open file and highlighted lines live in the URL (?path=, ?file=, ?lines=) so views can be shared. */
export default function SnapshotPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const params = useSearchParams();
  const dir = params.get('path') ?? '';
  const filePath = params.get('file');
  // ?lines=12-20 (from an analysis evidence link) highlights that range of the open file.
  const highlight = parseLineRange(params.get('lines'));

  const snapshot = useApiData((signal) => githubApi.snapshot(id, signal), [id]);
  const ready = snapshot.status === 'ready' && snapshot.data.status === 'completed';
  const project = useApiData((signal) => (snapshot.status === 'ready' ? projectsApi.get(snapshot.data.project_id, signal) : Promise.resolve(null)),
    [snapshot.status === 'ready' ? snapshot.data.project_id : null]);
  const tree = useApiData((signal) => (ready ? githubApi.tree(id, dir, signal) : Promise.resolve(null)), [id, dir, ready]);
  const file = useApiData((signal) => (ready && filePath ? githubApi.file(id, filePath, signal) : Promise.resolve(null)), [id, filePath, ready]);
  // Further pages of the current directory ("Load more"); reset whenever the directory changes.
  const [more, setMore] = useState<SnapshotTree | null>(null);
  const [moreError, setMoreError] = useState<string>();
  const { pending: loadingMore, run } = useMutation();
  useEffect(() => {
    setMore(null);
    setMoreError(undefined);
  }, [id, dir]);
  const shownTree = tree.status === 'ready' && tree.data ? (more ?? tree.data) : null;
  async function loadMore() {
    if (!shownTree?.next_after) return;
    const result = await run(() => githubApi.tree(id, dir, undefined, { after: shownTree.next_after }));
    if (result.ok) setMore(mergeTreePages(shownTree, result.data));
    else setMoreError(actionErrorMessage(result.error));
  }

  const go = (next: { path?: string; file?: string | null }) => {
    const q = new URLSearchParams();
    const p = next.path ?? dir;
    if (p) q.set('path', p);
    if (next.file) q.set('file', next.file);
    router.push(`/snapshots/${encodeURIComponent(id)}${q.size ? `?${q.toString()}` : ''}`);
  };

  if (snapshot.status === 'loading') return <LoadingState />;
  if (snapshot.status === 'error') {
    return (
      <div className="flex flex-col gap-4">
        <Breadcrumbs items={[{ label: 'Dashboard', href: '/dashboard' }, { label: 'Snapshot' }]} />
        <ErrorState message={snapshot.error.status === 404 ? 'Snapshot not found.' : snapshot.error.message} onRetry={snapshot.error.status === 404 ? undefined : snapshot.reload} />
      </div>
    );
  }
  const s = snapshot.data;
  const projectCrumb = project.status === 'ready' && project.data ? { label: project.data.name, href: `/projects/${project.data.id}` } : { label: 'Project', href: `/projects/${s.project_id}` };

  return (
    <div className="flex flex-col gap-6">
      <div>
        <Breadcrumbs items={[{ label: 'Dashboard', href: '/dashboard' }, projectCrumb, { label: `Snapshot ${shortSha(s.commit_sha)}` }]} />
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">{s.repository_full_name}</h1>
          <SimulatedBadge simulated={s.simulated} />
        </div>
      </div>

      {!ready && <ErrorState message={s.status === 'failed' ? `Ingestion failed: ${s.error ?? 'unknown error'}` : `This snapshot is ${s.status}; files appear when ingestion completes.`} onRetry={snapshot.reload} />}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="flex flex-col gap-6 lg:col-span-2">
          {ready && (
            <Card title="Files">
              <nav aria-label="Directory" className="mb-2 flex flex-wrap items-center gap-1 text-sm">
                <button type="button" className="text-indigo-600 hover:underline" onClick={() => go({ path: '', file: null })}>{s.repository_full_name}</button>
                {pathSegments(dir).map((seg) => (
                  <span key={seg.path}>
                    {' / '}
                    <button type="button" className="text-indigo-600 hover:underline" onClick={() => go({ path: seg.path, file: null })}>{seg.name}</button>
                  </span>
                ))}
                {dir && <Button variant="ghost" onClick={() => go({ path: parentPath(dir), file: null })}>Up</Button>}
              </nav>
              {tree.status === 'loading' && <LoadingState />}
              {tree.status === 'error' && <ErrorState message={tree.error.status === 404 ? 'Directory not found.' : tree.error.message} onRetry={tree.error.status === 404 ? undefined : tree.reload} />}
              {shownTree && (
                <TreeListing tree={shownTree} onOpenDir={(p) => go({ path: p, file: null })} onOpenFile={(f) => go({ file: f })} onLoadMore={loadMore} loadingMore={loadingMore} />
              )}
              {moreError && <ErrorState message={moreError} onRetry={loadMore} />}
            </Card>
          )}
          {ready && filePath && (
            <Card title={baseName(filePath)}>
              <p className="mb-2 break-all text-xs text-zinc-500"><code>{filePath}</code></p>
              {file.status === 'loading' && <LoadingState />}
              {file.status === 'error' && <ErrorState message={file.error.status === 404 ? 'File not found in this snapshot.' : file.error.message} onRetry={file.error.status === 404 ? undefined : file.reload} />}
              {file.status === 'ready' && file.data && <FileView file={file.data} highlight={highlight} />}
            </Card>
          )}
        </div>
        <div className="flex flex-col gap-6">
          <Card title="Snapshot">
            <SnapshotMetadata snapshot={s} />
          </Card>
          <Card title="Read-only">
            <p className="text-sm text-zinc-500">
              A stored copy of the repository at one commit. Secret-looking files, dependency and build directories and
              VCS internals are never indexed. Nothing from the repository is executed.
            </p>
          </Card>
        </div>
      </div>
    </div>
  );
}
