'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useState, type ReactNode } from 'react';

import { Badge, Button, Card, EmptyState, ErrorState, Field, FormError, LoadingState, formatDate } from '@/components/ui';
import { githubApi } from '@/features/github/api';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { actionErrorMessage, type Role } from '@/lib/api';
import {
  callbackMessage,
  canManageConnections,
  canUseRepository,
  formatBytes,
  isSafeAuthorizeUrl,
  shortSha,
  skippedSummary,
  snapshotPollInterval,
  snapshotStatusTone,
  type GitHubConnection,
  type GitHubRepository,
  type GitHubStatus,
  type ProjectRepository,
  type Snapshot,
  type SnapshotFileContent,
  type SnapshotTree,
} from '@/lib/github';

// ---- presentational (SSR-tested) ---------------------------------------------------------------------

export function SimulatedBadge({ simulated }: { simulated: boolean }) {
  return simulated ? <Badge tone="amber">Simulated (mock GitHub)</Badge> : null;
}

export function GitHubDisabledNotice({ status }: { status: GitHubStatus }) {
  return (
    <p className="text-sm text-zinc-500">
      {status.reason ?? 'GitHub integration is not enabled on this server.'} Repository ingestion needs a GitHub App
      configured by the server administrator.
    </p>
  );
}

export function ConnectionList({
  connections,
  canManage,
  pendingId,
  onDisconnect,
}: {
  connections: GitHubConnection[];
  canManage: boolean;
  pendingId?: string;
  onDisconnect: (c: GitHubConnection) => void;
}) {
  if (connections.length === 0) {
    return (
      <EmptyState title="No GitHub connection">
        {canManage ? 'Connect a GitHub account or organization to link repositories to projects.' : 'A workspace owner can connect GitHub.'}
      </EmptyState>
    );
  }
  return (
    <ul className="flex flex-col divide-y divide-zinc-100 dark:divide-zinc-800">
      {connections.map((c) => (
        <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <strong>{c.account_login}</strong>
            <span className="text-zinc-500">{c.account_type}</span>
            <Badge tone={c.status === 'active' ? 'green' : 'neutral'}>{c.status === 'active' ? 'Connected' : 'Disconnected'}</Badge>
            <SimulatedBadge simulated={c.simulated} />
            <span className="text-xs text-zinc-500">
              {c.repository_selection === 'all' ? 'All repositories' : 'Selected repositories'} · since <time dateTime={c.created_at}>{formatDate(c.created_at)}</time>
            </span>
          </div>
          {canManage && c.status === 'active' && (
            <Button variant="ghost" pending={pendingId === c.id} onClick={() => onDisconnect(c)}>
              Disconnect
            </Button>
          )}
        </li>
      ))}
    </ul>
  );
}

export function RepositoryChoices({
  repositories,
  selectedId,
  onSelect,
}: {
  repositories: GitHubRepository[];
  selectedId?: number;
  onSelect: (id: number) => void;
}) {
  if (repositories.length === 0) {
    return <EmptyState title="No repositories">This GitHub installation cannot access any repositories yet.</EmptyState>;
  }
  return (
    <fieldset className="flex flex-col gap-1">
      <legend className="mb-1 text-sm font-medium text-zinc-700 dark:text-zinc-300">Authorized repositories</legend>
      {repositories.map((r) => (
        <label key={r.id} className="flex cursor-pointer flex-wrap items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
          <input type="radio" name="repository" value={r.id} checked={selectedId === r.id} onChange={() => onSelect(r.id)} />
          <span className="font-medium">{r.full_name}</span>
          <Badge tone={r.private ? 'amber' : 'neutral'}>{r.private ? 'Private' : 'Public'}</Badge>
          {r.archived && <Badge>Archived</Badge>}
          <span className="text-xs text-zinc-500">
            default <code>{r.default_branch}</code>
            {r.updated_at && (
              <>
                {' '}· updated <time dateTime={r.updated_at}>{formatDate(r.updated_at)}</time>
              </>
            )}
          </span>
        </label>
      ))}
    </fieldset>
  );
}

export function LinkedRepositorySummary({ repo }: { repo: ProjectRepository }) {
  return (
    <div className="flex flex-col gap-1 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <strong>{repo.full_name}</strong>
        <Badge tone={repo.private ? 'amber' : 'neutral'}>{repo.private ? 'Private' : 'Public'}</Badge>
        <SimulatedBadge simulated={repo.simulated} />
      </div>
      <p className="text-xs text-zinc-500">
        Default branch <code>{repo.default_branch}</code> · linked <time dateTime={repo.created_at}>{formatDate(repo.created_at)}</time>
      </p>
      {repo.connection_status !== 'active' && (
        <p role="status" className="rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:bg-amber-950 dark:text-amber-200">
          The GitHub connection for this repository is disconnected. Existing snapshots stay readable; a workspace owner
          must reconnect GitHub before new snapshots can be taken.
        </p>
      )}
    </div>
  );
}

export function SnapshotList({
  snapshots,
  canRetry,
  pendingId,
  onRetry,
}: {
  snapshots: Snapshot[];
  canRetry: boolean;
  pendingId?: string;
  onRetry: (s: Snapshot) => void;
}) {
  if (snapshots.length === 0) return <EmptyState title="No snapshots yet">Ingest the repository to browse its files here.</EmptyState>;
  return (
    <ul className="flex flex-col divide-y divide-zinc-100 dark:divide-zinc-800">
      {snapshots.map((s) => (
        <li key={s.id} className="flex flex-col gap-1 py-2 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={snapshotStatusTone(s.status)}>{s.status}</Badge>
            {s.status === 'completed' ? (
              <Link href={`/snapshots/${s.id}`} className="font-medium text-indigo-600 hover:underline">
                {s.branch} @ <code>{shortSha(s.commit_sha)}</code>
              </Link>
            ) : (
              <span className="font-medium">
                {s.branch} @ <code>{shortSha(s.commit_sha)}</code>
              </span>
            )}
            <SimulatedBadge simulated={s.simulated} />
            <span className="text-xs text-zinc-500">
              <time dateTime={s.created_at}>{formatDate(s.created_at)}</time>
              {s.status === 'completed' && ` · ${s.file_count} files · ${formatBytes(s.stored_bytes)}`}
            </span>
          </div>
          {s.status === 'failed' && (
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs text-red-700 dark:text-red-300">{s.error ?? 'Ingestion failed.'}</span>
              {canRetry && (
                <Button variant="secondary" pending={pendingId === s.id} onClick={() => onRetry(s)}>
                  Retry ingestion
                </Button>
              )}
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

export function SnapshotMetadata({ snapshot }: { snapshot: Snapshot }) {
  const rows: [string, ReactNode][] = [
    ['Repository', snapshot.repository_full_name],
    ['Branch', <code key="b">{snapshot.branch}</code>],
    ['Commit', <code key="c" className="break-all">{snapshot.commit_sha}</code>],
    ['Ingested', snapshot.finished_at ? <time key="t" dateTime={snapshot.finished_at}>{formatDate(snapshot.finished_at)}</time> : '—'],
    ['Files indexed', `${snapshot.file_count} (${formatBytes(snapshot.stored_bytes)} of text)`],
    ['Archive size', formatBytes(snapshot.archive_bytes)],
    ['Not indexed', skippedSummary(snapshot.skipped)],
    ['Attempts', String(snapshot.attempts)],
  ];
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-zinc-500">{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function TreeListing({ tree, onOpenDir, onOpenFile }: { tree: SnapshotTree; onOpenDir: (path: string) => void; onOpenFile: (path: string) => void }) {
  const prefix = tree.path ? `${tree.path}/` : '';
  if (tree.directories.length === 0 && tree.files.length === 0) return <EmptyState title="Empty directory" />;
  return (
    <ul className="flex flex-col text-sm" aria-label={`Contents of ${tree.path || 'repository root'}`}>
      {tree.directories.map((d) => (
        <li key={`d:${d}`}>
          <button type="button" className="w-full rounded px-2 py-1 text-left hover:bg-zinc-50 dark:hover:bg-zinc-800/50" onClick={() => onOpenDir(`${prefix}${d}`)}>
            <span aria-hidden="true">📁 </span>
            {d}/
          </button>
        </li>
      ))}
      {tree.files.map((f) => (
        <li key={`f:${f.path}`}>
          <button type="button" className="flex w-full justify-between gap-2 rounded px-2 py-1 text-left hover:bg-zinc-50 dark:hover:bg-zinc-800/50" onClick={() => onOpenFile(f.path)}>
            <span>
              <span aria-hidden="true">📄 </span>
              {f.path.slice(prefix.length)}
            </span>
            <span className="text-xs text-zinc-500">{formatBytes(f.size)}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

export function FileView({ file }: { file: SnapshotFileContent }) {
  return (
    <div className="flex flex-col gap-2">
      <p className="text-xs text-zinc-500">
        {formatBytes(file.size)} · SHA-256 <code className="break-all">{file.sha256}</code>
      </p>
      {file.content_status === 'stored' && file.content !== null ? (
        <pre tabIndex={0} aria-label={`Contents of ${file.path}`} className="max-h-[32rem] overflow-auto rounded-md bg-zinc-100 p-3 text-xs dark:bg-zinc-900">
          {file.content}
        </pre>
      ) : (
        <p className="text-sm text-zinc-500">
          {file.content_status === 'binary' ? 'Binary file: content is not stored or displayed.' : 'File is larger than the ingestion size limit: only its metadata and hash are stored.'}
        </p>
      )}
    </div>
  );
}

// ---- containers -----------------------------------------------------------------------------------------

export function GitHubCallbackNotice() {
  const params = useSearchParams();
  const message = callbackMessage(params.get('github'), params.get('reason'));
  if (!message) return null;
  return (
    <p role="status" className={message.tone === 'green' ? 'rounded-md bg-green-50 px-3 py-2 text-sm text-green-800 dark:bg-green-950 dark:text-green-200' : 'rounded-md bg-red-50 px-3 py-2 text-sm text-red-800 dark:bg-red-950 dark:text-red-200'}>
      {message.text}
    </p>
  );
}

export function GitHubConnectionsCard({ workspaceId, role }: { workspaceId: string; role: Role }) {
  const status = useApiData((signal) => githubApi.status(signal), []);
  const connections = useApiData((signal) => githubApi.connections(workspaceId, signal), [workspaceId]);
  const { pending, run } = useMutation();
  const [pendingId, setPendingId] = useState<string>();
  const [error, setError] = useState<string>();
  const canManage = canManageConnections(role);

  async function connect() {
    setError(undefined);
    const result = await run(() => githubApi.startConnect(workspaceId));
    if (!result.ok) return setError(actionErrorMessage(result.error));
    if (!isSafeAuthorizeUrl(result.data.authorize_url, window.location.origin)) return setError('Unexpected authorization address; not following it.');
    window.location.assign(result.data.authorize_url);
  }

  async function disconnect(c: GitHubConnection) {
    if (!window.confirm(`Disconnect ${c.account_login}? Linked projects keep their snapshots but cannot ingest until GitHub is reconnected.`)) return;
    setError(undefined);
    setPendingId(c.id);
    const result = await run(() => githubApi.disconnect(workspaceId, c.id));
    setPendingId(undefined);
    if (result.ok) connections.reload();
    else setError(actionErrorMessage(result.error));
  }

  return (
    <Card title="GitHub">
      <div className="flex flex-col gap-3">
        <GitHubCallbackNotice />
        {(status.status === 'loading' || connections.status === 'loading') && <LoadingState />}
        {status.status === 'error' && <ErrorState message={status.error.message} onRetry={status.reload} />}
        {connections.status === 'error' && <ErrorState message={connections.error.message} onRetry={connections.reload} />}
        {status.status === 'ready' && !status.data.enabled && <GitHubDisabledNotice status={status.data} />}
        {status.status === 'ready' && status.data.enabled && connections.status === 'ready' && (
          <>
            {status.data.simulated && <SimulatedBadge simulated />}
            <ConnectionList connections={connections.data} canManage={canManage} pendingId={pendingId} onDisconnect={disconnect} />
            <FormError message={error} />
            {canManage && (
              <div className="flex flex-col gap-1">
                <Button onClick={connect} pending={pending && !pendingId}>
                  Connect GitHub
                </Button>
                <p className="text-xs text-zinc-500">
                  ForgeOS requests read-only access ({Object.entries(status.data.permissions).map(([k, v]) => `${k}: ${v}`).join(', ')}).
                </p>
              </div>
            )}
          </>
        )}
      </div>
    </Card>
  );
}

function RepositoryPicker({ workspaceId, projectId, onLinked }: { workspaceId: string; projectId: string; onLinked: () => void }) {
  const connections = useApiData((signal) => githubApi.connections(workspaceId, signal), [workspaceId]);
  const active = connections.status === 'ready' ? connections.data.filter((c) => c.status === 'active') : [];
  const [connectionId, setConnectionId] = useState<string>();
  const chosen = connectionId ?? active[0]?.id;
  const [page, setPage] = useState(1);
  const repos = useApiData(
    (signal) => (chosen ? githubApi.repositories(workspaceId, chosen, page, 30, signal) : Promise.resolve(null)),
    [workspaceId, chosen, page],
  );
  const [selected, setSelected] = useState<number>();
  const { pending, run } = useMutation();
  const [error, setError] = useState<string>();

  async function link() {
    if (!chosen || selected === undefined) return;
    const repo = repos.status === 'ready' ? repos.data?.repositories.find((r) => r.id === selected) : undefined;
    if (!window.confirm(`Link ${repo?.full_name ?? 'this repository'} to this project? A project's repository cannot be changed later in this version.`)) return;
    setError(undefined);
    const result = await run(() => githubApi.linkRepository(projectId, { connection_id: chosen, repository_id: selected }));
    if (result.ok) onLinked();
    else setError(actionErrorMessage(result.error));
  }

  if (connections.status === 'loading') return <LoadingState />;
  if (connections.status === 'error') return <ErrorState message={connections.error.message} onRetry={connections.reload} />;
  if (active.length === 0) {
    return (
      <EmptyState title="GitHub is not connected">
        A workspace owner can connect GitHub on the <Link href={`/workspaces/${workspaceId}`} className="text-indigo-600 hover:underline">workspace page</Link>.
      </EmptyState>
    );
  }
  return (
    <div className="flex flex-col gap-3">
      {active.length > 1 && (
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium">GitHub connection</span>
          <select className="rounded-md border border-zinc-300 bg-white px-3 py-2 dark:border-zinc-700 dark:bg-zinc-900" value={chosen} onChange={(e) => { setConnectionId(e.target.value); setPage(1); setSelected(undefined); }}>
            {active.map((c) => (
              <option key={c.id} value={c.id}>{c.account_login}</option>
            ))}
          </select>
        </label>
      )}
      {repos.status === 'loading' && <LoadingState label="Loading repositories…" />}
      {repos.status === 'error' && <ErrorState message={repos.error.message} onRetry={repos.reload} />}
      {repos.status === 'ready' && repos.data && (
        <>
          <RepositoryChoices repositories={repos.data.repositories} selectedId={selected} onSelect={setSelected} />
          <div className="flex items-center gap-2">
            <Button variant="ghost" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Previous</Button>
            <span className="text-xs text-zinc-500">Page {page}</span>
            <Button variant="ghost" disabled={!repos.data.has_more} onClick={() => setPage((p) => p + 1)}>Next</Button>
          </div>
        </>
      )}
      <FormError message={error} />
      <Button onClick={link} pending={pending} disabled={selected === undefined}>
        Link repository
      </Button>
    </div>
  );
}

export function ProjectRepositoryCard({ projectId, workspaceId, role, projectStatus }: { projectId: string; workspaceId: string; role: Role; projectStatus: 'active' | 'archived' }) {
  const status = useApiData((signal) => githubApi.status(signal), []);
  const linked = useApiData((signal) => githubApi.projectRepository(projectId, signal), [projectId]);
  const snapshots = useApiData((signal) => githubApi.snapshots(projectId, signal), [projectId]);
  const pollMs = snapshotPollInterval(snapshots.status === 'ready' ? snapshots.data : undefined);
  useInterval(snapshots.reload, pollMs ?? 0, pollMs !== null);
  const { pending, run } = useMutation();
  const [pendingId, setPendingId] = useState<string>();
  const [branch, setBranch] = useState('');
  const [error, setError] = useState<string>();
  const canUse = canUseRepository(role, projectStatus);

  async function ingest() {
    setError(undefined);
    const result = await run(() => githubApi.requestSnapshot(projectId, branch.trim() || undefined));
    if (result.ok) snapshots.reload();
    else setError(actionErrorMessage(result.error));
  }

  async function retry(s: Snapshot) {
    setError(undefined);
    setPendingId(s.id);
    const result = await run(() => githubApi.retrySnapshot(s.id));
    setPendingId(undefined);
    if (result.ok) snapshots.reload();
    else setError(actionErrorMessage(result.error));
  }

  const enabled = status.status === 'ready' && status.data.enabled;
  return (
    <Card title="Repository">
      <div className="flex flex-col gap-4">
        {(status.status === 'loading' || linked.status === 'loading') && <LoadingState />}
        {linked.status === 'error' && <ErrorState message={linked.error.message} onRetry={linked.reload} />}
        {linked.status === 'ready' && linked.data === null && (
          <>
            {status.status === 'ready' && !status.data.enabled && <GitHubDisabledNotice status={status.data} />}
            {enabled && !canUse && <EmptyState title="No repository linked">An editor can link a GitHub repository to this project.</EmptyState>}
            {enabled && canUse && <RepositoryPicker workspaceId={workspaceId} projectId={projectId} onLinked={() => { linked.reload(); snapshots.reload(); }} />}
          </>
        )}
        {linked.status === 'ready' && linked.data && (
          <>
            <LinkedRepositorySummary repo={linked.data} />
            {canUse && enabled && linked.data.connection_status === 'active' && (
              <div className="flex flex-wrap items-end gap-2">
                <div className="min-w-48 flex-1">
                  <Field id="snapshot-branch" label="Branch" value={branch} onChange={(e) => setBranch(e.target.value)} placeholder={linked.data.default_branch} hint="Leave empty for the default branch." />
                </div>
                <Button onClick={ingest} pending={pending && !pendingId}>
                  Ingest snapshot
                </Button>
              </div>
            )}
            <FormError message={error} />
            <div>
              <h3 className="mb-1 text-sm font-medium">Snapshots</h3>
              {snapshots.status === 'loading' && <LoadingState />}
              {snapshots.status === 'error' && <ErrorState message={snapshots.error.message} onRetry={snapshots.reload} />}
              {snapshots.status === 'ready' && <SnapshotList snapshots={snapshots.data} canRetry={canUse && enabled} pendingId={pendingId} onRetry={retry} />}
            </div>
            <p className="text-xs text-zinc-500">Snapshots are read-only copies of the repository at one commit. Nothing from the repository is executed.</p>
          </>
        )}
      </div>
    </Card>
  );
}
