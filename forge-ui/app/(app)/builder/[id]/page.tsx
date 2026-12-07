'use client';

import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useEffect, useState } from 'react';

import { Breadcrumbs, Button, Card, EmptyState, ErrorState, FormError, LoadingState, RoleBadge } from '@/components/ui';
import { appBuilderApi } from '@/features/appbuilder/api';
import {
  ChangeForm,
  ChatHistory,
  CodeViewer,
  FileTreeView,
  ModeBanner,
  PreviewPanel,
  VersionHistory,
  VersionStatus,
} from '@/features/appbuilder/components';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { actionErrorMessage } from '@/lib/api';
import { buildPollInterval, defaultFile, downloadUrl } from '@/lib/appbuilder';

export default function AppBuilderProjectPage() {
  const { id } = useParams<{ id: string }>();
  const status = useApiData((signal) => appBuilderApi.status(signal), []);
  const app = useApiData((signal) => appBuilderApi.get(id, signal), [id]);
  const current = app.status === 'ready' ? app.data.current_version : null;
  const [viewing, setViewing] = useState<number | null>(null);
  const shown = viewing ?? current;
  const version = useApiData(
    (signal) => (shown === null ? Promise.resolve(null) : appBuilderApi.version(id, shown, signal)),
    [id, shown],
  );
  const [selected, setSelected] = useState<string | null>(null);
  const [restoreError, setRestoreError] = useState<string>();
  const restoreMutation = useMutation();

  const pollMs = buildPollInterval(app.status === 'ready' ? app.data : undefined);
  useInterval(app.reload, pollMs ?? 0, pollMs !== null);

  // When a new version becomes current, follow it.
  useEffect(() => setViewing(null), [current]);
  const files = version.status === 'ready' && version.data ? version.data.files : [];
  const paths = files.map((f) => f.path);
  useEffect(() => {
    if (selected === null || !paths.includes(selected)) setSelected(defaultFile(paths));
  }, [paths.join('\n')]);

  if (app.status === 'loading') return <LoadingState />;
  if (app.status === 'error') {
    return (
      <div className="flex flex-col gap-4">
        <Breadcrumbs items={[{ label: 'App builder', href: '/builder' }, { label: 'App' }]} />
        <ErrorState message={app.error.status === 404 ? 'App not found.' : app.error.message} onRetry={app.error.status === 404 ? undefined : app.reload} />
      </div>
    );
  }

  const { project, versions, active_version } = app.data;
  const canEdit = (project.role === 'owner' || project.role === 'editor') && project.status === 'active';
  const shownSummary = versions.find((v) => v.version === shown);

  return (
    <div className="flex flex-col gap-6">
      <div>
        <Breadcrumbs items={[{ label: 'App builder', href: '/builder' }, { label: project.name }]} />
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">{project.name}</h1>
          <RoleBadge role={project.role} />
          {shownSummary && <VersionStatus v={shownSummary} />}
          <span className="ml-auto flex items-center gap-2">
            <Link href={`/projects/${project.id}`} className="text-sm text-indigo-600 hover:underline">
              Project page
            </Link>
            {shown !== null && (
              <a
                href={downloadUrl(project.id, shown)}
                download
                className="inline-flex items-center rounded-md bg-indigo-600 px-3 py-2 text-sm font-medium text-white hover:bg-indigo-500"
              >
                Download ZIP (v{shown})
              </a>
            )}
          </span>
        </div>
        {project.status !== 'active' && <p className="mt-1 text-sm text-amber-700">This project is archived: read-only.</p>}
      </div>

      {status.status === 'ready' && <ModeBanner status={status.data} />}

      <div className="grid gap-6 lg:grid-cols-12">
        <Card title={`Files${shown !== null ? ` · v${shown}` : ''}`} className="lg:col-span-3">
          {shown === null && <EmptyState title="No files yet">{active_version !== null ? 'Generating…' : 'Generation has not succeeded yet.'}</EmptyState>}
          {version.status === 'loading' && shown !== null && <LoadingState />}
          {version.status === 'error' && <ErrorState message={version.error.message} onRetry={version.reload} />}
          {version.status === 'ready' && version.data && (
            <FileTreeView files={files} selected={selected} changed={version.data.changed_paths} onSelect={setSelected} />
          )}
          {version.status === 'ready' && version.data && version.data.deleted_paths.length > 0 && (
            <p className="mt-3 text-xs text-zinc-500">Deleted in this version: {version.data.deleted_paths.join(', ')}</p>
          )}
        </Card>
        <Card title="Code" className="lg:col-span-6">
          <CodeViewer file={files.find((f) => f.path === selected) ?? null} />
        </Card>
        <div className="flex flex-col gap-6 lg:col-span-3">
          <Card title="Conversation">
            <div className="flex flex-col gap-4">
              <div className="max-h-[28rem] overflow-auto">
                <ChatHistory versions={versions} />
              </div>
              {canEdit ? (
                <ChangeForm projectId={project.id} baseVersion={current} disabled={active_version !== null} onQueued={app.reload} />
              ) : (
                <p className="text-sm text-zinc-500">You can view and download this app, but not change it.</p>
              )}
            </div>
          </Card>
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        {status.status === 'ready' && <PreviewPanel status={status.data} />}
        <Card title="Versions" actions={<Button variant="ghost" onClick={app.reload}>Refresh</Button>}>
          <FormError message={restoreError} />
          <VersionHistory
            versions={versions}
            current={current}
            viewing={shown}
            canEdit={canEdit}
            busy={restoreMutation.pending || active_version !== null}
            onView={setViewing}
            onRestore={async (v) => {
              if (current === null) return;
              setRestoreError(undefined);
              const res = await restoreMutation.run(() => appBuilderApi.restore(project.id, v, current));
              if (res.ok) app.reload();
              else setRestoreError(actionErrorMessage(res.error));
            }}
          />
        </Card>
      </div>
    </div>
  );
}
