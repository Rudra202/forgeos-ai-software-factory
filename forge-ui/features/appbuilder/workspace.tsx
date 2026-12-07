'use client';

/** The IDE-style builder workspace for one app (`/builder/[id]`). All state comes from the API. */

import Link from 'next/link';
import { useEffect, useMemo, useRef, useState } from 'react';

import { AgentActivity } from '@/features/appbuilder/agent';
import { appBuilderApi } from '@/features/appbuilder/api';
import { CodeViewer, DiffViewer, FileExplorer, FileHeader } from '@/features/appbuilder/code';
import { ChangeForm, ChatHistory } from '@/features/appbuilder/conversation';
import { Icon } from '@/features/appbuilder/icons';
import { PlanView, ReviewView } from '@/features/appbuilder/insights';
import { PreviewPanel } from '@/features/appbuilder/preview';
import {
  BuildStatusPill,
  Btn,
  cx,
  EmptyHint,
  FOCUS_RING,
  IconBtn,
  InlineError,
  ModeBadge,
  Panel,
  PanelHeader,
  Pill,
  Skeleton,
  SkeletonBlock,
  TabPanel,
  Tabs,
} from '@/features/appbuilder/primitives';
import { useToast } from '@/features/appbuilder/toast';
import { useBuildEvents } from '@/features/appbuilder/useBuildEvents';
import { CompareVersions, ExportButton, VersionHistory } from '@/features/appbuilder/versions';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { actionErrorMessage } from '@/lib/api';
import {
  buildPollInterval,
  defaultFile,
  findingCounts,
  isActive,
  restoreMessage,
  reviewOutcome,
  stageLabel,
  type AppState,
  type VersionSummary,
} from '@/lib/appbuilder';

type CenterTab = 'code' | 'diff' | 'plan' | 'review';
type SideTab = 'agent' | 'chat' | 'preview' | 'versions';
type MobileView = 'files' | 'main' | 'side';

function useNow(intervalMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return now;
}

/** "Saved" state for the header, from the API's version list. */
export function saveState(app: Pick<AppState, 'current_version' | 'active_version' | 'versions'>): { text: string; tone: 'green' | 'indigo' | 'red' | 'neutral' } {
  const latest = [...app.versions].sort((a, b) => b.version - a.version)[0];
  if (app.active_version !== null) {
    const v = app.versions.find((x) => x.version === app.active_version);
    return { text: `Building v${app.active_version}${v?.stage ? ` · ${stageLabel(v.stage)}` : ''}`, tone: 'indigo' };
  }
  if (latest && latest.status === 'failed') {
    return { text: `v${latest.version} failed${app.current_version ? ` · v${app.current_version} is current` : ''}`, tone: 'red' };
  }
  if (latest && latest.status === 'cancelled') {
    return { text: `v${latest.version} cancelled${app.current_version ? ` · v${app.current_version} is current` : ''}`, tone: 'neutral' };
  }
  if (app.current_version !== null) return { text: `Saved · v${app.current_version}`, tone: 'green' };
  return { text: 'Nothing built yet', tone: 'neutral' };
}

export function BuilderWorkspace({ projectId }: { projectId: string }) {
  const toast = useToast();
  const status = useApiData((signal) => appBuilderApi.status(signal), []);
  const app = useApiData((signal) => appBuilderApi.get(projectId, signal), [projectId]);
  const appData = app.status === 'ready' ? app.data : undefined;
  const current = appData?.current_version ?? null;
  const activeVersion = appData?.active_version ?? null;
  const [viewing, setViewing] = useState<number | null>(null);
  const shown = viewing ?? current;
  const version = useApiData(
    (signal) => (shown === null ? Promise.resolve(null) : appBuilderApi.version(projectId, shown, signal)),
    [projectId, shown],
  );
  const detail = version.status === 'ready' ? version.data : null;

  const [selected, setSelected] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const [wrap, setWrap] = useState(false);
  const [centerTab, setCenterTab] = useState<CenterTab>('code');
  const [sideTab, setSideTab] = useState<SideTab>('chat');
  const [mobileView, setMobileView] = useState<MobileView>('main');
  const [restoreNote, setRestoreNote] = useState<string | null>(null);
  const restore = useMutation();
  const cancel = useMutation();
  const now = useNow(activeVersion !== null ? 1000 : 30_000);

  // Poll the app while a build is queued/running.
  const pollMs = buildPollInterval(appData);
  useInterval(app.reload, pollMs ?? 0, pollMs !== null);

  // Follow the new current version when it changes.
  useEffect(() => setViewing(null), [current]);

  // Announce finished builds.
  const prevActive = useRef<number | null>(null);
  useEffect(() => {
    const prev = prevActive.current;
    prevActive.current = activeVersion;
    if (prev === null || activeVersion === prev || !appData) return;
    const done = appData.versions.find((v) => v.version === prev);
    if (!done) return;
    if (done.status === 'succeeded') toast.push('success', `v${done.version} is ready`, done.simulated ? 'Demo template output (not AI).' : (done.summary ?? undefined));
    else if (done.status === 'failed') toast.push('error', `v${done.version} failed`, done.error ?? undefined);
    else if (done.status === 'cancelled') toast.push('info', `v${done.version} was cancelled`);
  }, [activeVersion, appData, toast]);

  const files = useMemo(() => detail?.files ?? [], [detail]);
  const paths = useMemo(() => files.map((f) => f.path), [files]);
  const existing = useMemo(() => new Set(paths), [paths]);
  // The selected file, falling back to a sensible default when nothing (valid) is selected.
  const activePath = selected !== null && existing.has(selected) ? selected : defaultFile(paths);

  // The base this version was built from, for the diff.
  const baseNum = detail ? (detail.source_version ?? detail.base_version ?? null) : null;
  const base = useApiData(
    (signal) => (baseNum === null || centerTab !== 'diff' ? Promise.resolve(null) : appBuilderApi.version(projectId, baseNum, signal)),
    [projectId, baseNum, centerTab === 'diff'],
  );

  const agentNum = activeVersion ?? shown ?? (appData ? ([...appData.versions].sort((a, b) => b.version - a.version)[0]?.version ?? null) : null);
  const agentSummary = appData?.versions.find((v) => v.version === agentNum) ?? null;
  const events = useBuildEvents(projectId, agentNum, agentSummary?.status);
  // The Review tab needs the shown version's review events; reuse the agent's when they are the same version.
  const shownStatus = appData?.versions.find((v) => v.version === shown)?.status;
  const shownEvents = useBuildEvents(projectId, shown !== agentNum ? shown : null, shownStatus);
  const reviewEvents = shown === agentNum ? events.events : shownEvents.events;

  if (app.status === 'loading') return <WorkspaceSkeleton />;
  if (app.status === 'error') {
    return (
      <div className="flex flex-col gap-4">
        <BackLink />
        <InlineError message={app.error.status === 404 ? 'App not found, or you do not have access to it.' : app.error.message} onRetry={app.error.status === 404 ? undefined : app.reload} />
      </div>
    );
  }

  const { project, versions } = app.data;
  const builderStatus = status.status === 'ready' ? status.data : null;
  const archived = project.status !== 'active';
  const canEdit = (project.role === 'owner' || project.role === 'editor') && !archived;
  const shownSummary = versions.find((v) => v.version === shown) ?? null;
  const activeSummary = activeVersion !== null ? (versions.find((v) => v.version === activeVersion) ?? null) : null;
  const succeeded = [...versions].filter((v) => v.status === 'succeeded').sort((a, b) => b.version - a.version);
  const save = saveState(app.data);
  const selectedFile = files.find((f) => f.path === activePath) ?? null;
  const changedSet = new Set(detail?.changed_paths ?? []);
  const reviewFindings = [...(detail?.inspection ?? []), ...(detail?.review ?? [])];
  const counts = findingCounts(reviewFindings);
  const addedPaths =
    base.status === 'ready' && base.data ? (detail?.changed_paths ?? []).filter((p) => !base.data!.files.some((f) => f.path === p)) : detail?.kind === 'generate' ? (detail?.changed_paths ?? []) : [];

  const changeDisabled = !canEdit
    ? archived
      ? 'This project is archived: read-only.'
      : 'You can view and download this app, but not change it (viewer role).'
    : activeVersion !== null
      ? `Wait for v${activeVersion} to finish (or cancel it).`
      : null;

  const openFile = (path: string, tab: CenterTab = 'code') => {
    setSelected(path);
    setCenterTab(tab);
    setMobileView('main');
  };

  const onQueued = (v: VersionSummary) => {
    toast.push('info', `v${v.version} queued`, v.source_version ? `Building on v${v.source_version}.` : 'The agent will start shortly.');
    setSideTab('agent');
    setMobileView('side');
    app.reload();
  };

  return (
    <div className="fb-motion flex flex-col gap-3 lg:mx-[min(0px,calc(36rem-50vw+0.5rem))] lg:h-[calc(100dvh-8rem)] lg:min-h-[640px]">
      {/* Header */}
      <header className="flex shrink-0 flex-col gap-2 rounded-xl border border-zinc-200/80 bg-white/80 px-3 py-2.5 shadow-sm backdrop-blur sm:flex-row sm:items-center dark:border-zinc-800 dark:bg-zinc-900/70">
        <div className="flex min-w-0 items-center gap-2.5">
          <BackLink />
          <span aria-hidden className="hidden h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-violet-500 text-sm font-semibold text-white sm:flex">
            {project.name.slice(0, 1).toUpperCase()}
          </span>
          <div className="min-w-0">
            <h1 className="truncate text-base font-semibold tracking-tight">{project.name}</h1>
            <p className="flex flex-wrap items-center gap-1.5 text-[11px] text-zinc-500">
              <span
                aria-live="polite"
                className={cx(
                  'inline-flex items-center gap-1',
                  save.tone === 'green' && 'text-emerald-600 dark:text-emerald-400',
                  save.tone === 'indigo' && 'text-indigo-600 dark:text-indigo-400',
                  save.tone === 'red' && 'text-red-600 dark:text-red-400',
                )}
              >
                {save.tone === 'green' && <Icon.Check className="h-3 w-3" />}
                {save.text}
              </span>
              <span aria-hidden>·</span>
              <span>{project.role}</span>
              {archived && <Pill tone="amber">archived</Pill>}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 sm:ml-auto">
          {builderStatus ? <ModeBadge status={builderStatus} /> : status.status === 'loading' ? <Skeleton className="h-5 w-20 rounded-full" /> : null}
          {shownSummary && <BuildStatusPill status={shownSummary.status} />}
          {succeeded.length > 0 && (
            <label className="flex items-center gap-1 text-xs text-zinc-500">
              <span className="sr-only">Version shown</span>
              <Icon.History className="h-3.5 w-3.5" />
              <select
                value={shown ?? ''}
                onChange={(e) => setViewing(Number(e.target.value) === current ? null : Number(e.target.value))}
                className={cx('h-8 rounded-lg border border-zinc-200 bg-white px-2 text-xs text-zinc-800 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100', FOCUS_RING)}
              >
                {succeeded.map((v) => (
                  <option key={v.version} value={v.version}>
                    v{v.version}
                    {v.version === current ? ' (current)' : ''}
                    {v.simulated ? ' · demo' : ''}
                  </option>
                ))}
              </select>
            </label>
          )}
          {activeSummary && canEdit && (
            <Btn
              variant="danger"
              pending={cancel.pending}
              title={`Cancel the build of v${activeSummary.version}`}
              onClick={async () => {
                const res = await cancel.run(() => appBuilderApi.cancel(project.id, activeSummary.version));
                if (res.ok) {
                  toast.push('info', `Cancelling v${activeSummary.version}`, 'The agent stops at the next stage boundary.');
                  app.reload();
                } else toast.push('error', 'Could not cancel', actionErrorMessage(res.error));
              }}
            >
              <Icon.Stop className="h-3 w-3" /> Cancel build
            </Btn>
          )}
          <Link href={`/projects/${project.id}`} className={cx('hidden h-8 items-center rounded-lg px-2 text-xs text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 md:inline-flex dark:hover:bg-zinc-800 dark:hover:text-zinc-100', FOCUS_RING)}>
            Project
          </Link>
          <IconBtn label="Refresh" onClick={() => { app.reload(); version.reload(); status.reload(); }}>
            <Icon.Refresh className="h-3.5 w-3.5" />
          </IconBtn>
          <ExportButton projectId={project.id} version={shownSummary?.status === 'succeeded' ? shown : null} appName={project.name} />
        </div>
      </header>

      {status.status === 'error' && <InlineError message={`Builder status unavailable: ${status.error.message}`} onRetry={status.reload} />}
      {builderStatus?.mode === 'demo' && (
        <p role="status" className="shrink-0 rounded-lg border border-amber-200 bg-amber-50/80 px-3 py-1.5 text-xs text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
          <strong>Demo mode:</strong> AI is not configured. {builderStatus.configuration_message} Every result is a labelled demo template, not AI.
        </p>
      )}
      {restoreNote && (
        <p role="status" className="flex shrink-0 items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs text-emerald-900 motion-safe:animate-fb-slide-up dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-200">
          <Icon.Restore className="h-3.5 w-3.5" />
          <span className="flex-1">{restoreNote}</span>
          <IconBtn label="Dismiss" onClick={() => setRestoreNote(null)}>
            <Icon.X className="h-3 w-3" />
          </IconBtn>
        </p>
      )}

      {/* Small screens: one panel at a time. */}
      <div className="shrink-0 lg:hidden">
        <Tabs<MobileView>
          idPrefix="mobile"
          label="Workspace panels"
          value={mobileView}
          onChange={setMobileView}
          tabs={[
            { key: 'files', label: 'Files', icon: <Icon.Folder className="h-3.5 w-3.5" /> },
            { key: 'main', label: 'Code', icon: <Icon.Code className="h-3.5 w-3.5" /> },
            { key: 'side', label: 'Agent & chat', icon: <Icon.Chat className="h-3.5 w-3.5" /> },
          ]}
        />
      </div>

      <div className="grid min-h-0 flex-1 gap-3 lg:grid-cols-[15rem_minmax(0,1fr)_22rem] xl:grid-cols-[16rem_minmax(0,1fr)_26rem]">
        {/* Left: explorer */}
        <Panel label="Explorer" className={cx('min-h-[50vh] lg:min-h-0', mobileView !== 'files' && 'hidden lg:flex')}>
          <PanelHeader title={`Explorer${shown !== null ? ` · v${shown}` : ''}`} icon={<Icon.Folder className="h-3.5 w-3.5" />}>
            {files.length > 0 && <span className="text-[11px] text-zinc-400">{files.length} files</span>}
          </PanelHeader>
          {files.length > 0 && (
            <div className="border-b border-zinc-200/80 p-2 dark:border-zinc-800">
              <label htmlFor="file-filter" className="sr-only">
                Filter files
              </label>
              <input
                id="file-filter"
                type="search"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="Filter files…"
                className="h-7 w-full rounded-md border border-zinc-200 bg-zinc-50 px-2 text-xs outline-none focus:border-indigo-400 focus:bg-white dark:border-zinc-700 dark:bg-zinc-950 dark:focus:bg-zinc-900"
              />
            </div>
          )}
          <div className="min-h-0 flex-1 overflow-y-auto">
            {shown === null ? (
              <EmptyHint icon={<Icon.Folder className="h-5 w-5" />} title="No files yet">
                {activeVersion !== null ? 'Files appear when the first build completes.' : 'No build has succeeded yet.'}
              </EmptyHint>
            ) : version.status === 'loading' ? (
              <SkeletonBlock lines={8} label="Loading files" />
            ) : version.status === 'error' ? (
              <InlineError message={version.error.message} onRetry={version.reload} />
            ) : (
              <FileExplorer
                files={files}
                selected={activePath}
                changed={detail?.changed_paths ?? []}
                added={addedPaths}
                filter={filter}
                onSelect={(p) => openFile(p, centerTab === 'diff' ? 'diff' : 'code')}
              />
            )}
          </div>
          {detail && detail.deleted_paths.length > 0 && (
            <p className="border-t border-zinc-200/80 px-3 py-2 text-[11px] text-zinc-500 dark:border-zinc-800">
              Deleted in v{detail.version}: <span className="font-mono">{detail.deleted_paths.join(', ')}</span>
            </p>
          )}
        </Panel>

        {/* Center: code / diff / plan / review */}
        <Panel label="Editor" className={cx('min-h-[60vh] lg:min-h-0', mobileView !== 'main' && 'hidden lg:flex')}>
          <div className="flex min-h-11 shrink-0 items-center gap-2 border-b border-zinc-200/80 px-2 dark:border-zinc-800">
            <Tabs<CenterTab>
              idPrefix="center"
              label="Editor views"
              value={centerTab}
              onChange={setCenterTab}
              tabs={[
                { key: 'code', label: 'Code', icon: <Icon.Code className="h-3.5 w-3.5" /> },
                { key: 'diff', label: baseNum ? `Diff vs v${baseNum}` : 'Diff', icon: <Icon.Diff className="h-3.5 w-3.5" /> },
                { key: 'plan', label: 'Plan', icon: <Icon.List className="h-3.5 w-3.5" /> },
                {
                  key: 'review',
                  label: 'Review',
                  icon: <Icon.Shield className="h-3.5 w-3.5" />,
                  badge:
                    counts.error + counts.warning > 0 ? (
                      <span className={cx('rounded-full px-1.5 text-[10px] font-semibold', counts.error ? 'bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300' : 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300')}>
                        {counts.error + counts.warning}
                      </span>
                    ) : undefined,
                },
              ]}
            />
          </div>
          {shown === null ? (
            <FirstBuild active={activeSummary} canEdit={canEdit} onShowAgent={() => { setSideTab('agent'); setMobileView('side'); }} />
          ) : version.status === 'loading' ? (
            <SkeletonBlock lines={12} label="Loading version" />
          ) : version.status === 'error' ? (
            <InlineError message={version.error.message} onRetry={version.reload} />
          ) : detail ? (
            <>
              <TabPanel idPrefix="center" tab="code" active={centerTab === 'code'}>
                {selectedFile && (
                  <FileHeader
                    file={selectedFile}
                    changed={changedSet.has(selectedFile.path)}
                    wrap={wrap}
                    onToggleWrap={() => setWrap((w) => !w)}
                    onCopy={async () => {
                      try {
                        await navigator.clipboard.writeText(selectedFile.content);
                        toast.push('success', 'Copied to clipboard', selectedFile.path);
                      } catch {
                        toast.push('error', 'Copy failed', 'The browser did not allow clipboard access.');
                      }
                    }}
                  />
                )}
                <CodeViewer key={selectedFile?.path} file={selectedFile} wrap={wrap} />
              </TabPanel>
              <TabPanel idPrefix="center" tab="diff" active={centerTab === 'diff'}>
                {baseNum === null ? (
                  <EmptyHint icon={<Icon.Diff className="h-5 w-5" />} title="Nothing to compare">
                    v{detail.version} is the first version: there is no base to compare with.
                  </EmptyHint>
                ) : base.status === 'loading' ? (
                  <SkeletonBlock lines={10} label={`Loading v${baseNum}`} />
                ) : base.status === 'error' ? (
                  <InlineError message={base.error.message} onRetry={base.reload} />
                ) : !activePath ? (
                  <EmptyHint title="Select a file">Pick a file to see what changed since v{baseNum}.</EmptyHint>
                ) : (
                  <DiffViewer
                    key={`${activePath}:${baseNum}`}
                    path={activePath}
                    baseLabel={`v${baseNum}`}
                    oldContent={base.data?.files.find((f) => f.path === activePath)?.content ?? null}
                    newContent={selectedFile?.content ?? null}
                  />
                )}
              </TabPanel>
              <TabPanel idPrefix="center" tab="plan" active={centerTab === 'plan'}>
                <PlanView version={detail} existing={existing} onOpenFile={(p) => openFile(p)} />
              </TabPanel>
              <TabPanel idPrefix="center" tab="review" active={centerTab === 'review'}>
                <ReviewView version={detail} existing={existing} aiReviewEnabled={builderStatus?.agent?.ai_review} reviewed={reviewOutcome(reviewEvents)} onOpenFile={(p) => openFile(p)} />
              </TabPanel>
            </>
          ) : null}
        </Panel>

        {/* Right: agent / chat / preview / versions */}
        <Panel label="Agent" className={cx('min-h-[70vh] lg:min-h-0', mobileView !== 'side' && 'hidden lg:flex')}>
          <div className="flex min-h-11 shrink-0 items-center border-b border-zinc-200/80 px-2 dark:border-zinc-800">
            <Tabs<SideTab>
              idPrefix="side"
              label="Assistant panels"
              value={sideTab}
              onChange={setSideTab}
              tabs={[
                {
                  key: 'agent',
                  label: 'Agent',
                  icon: activeVersion !== null ? <span aria-hidden className="h-2 w-2 rounded-full bg-indigo-500 motion-safe:animate-pulse" /> : <Icon.Activity className="h-3.5 w-3.5" />,
                },
                { key: 'chat', label: 'Chat', icon: <Icon.Chat className="h-3.5 w-3.5" /> },
                { key: 'preview', label: 'Preview', icon: <Icon.Monitor className="h-3.5 w-3.5" /> },
                { key: 'versions', label: 'Versions', icon: <Icon.History className="h-3.5 w-3.5" />, badge: <span className="text-[10px] text-zinc-400">{versions.length}</span> },
              ]}
            />
          </div>
          <TabPanel idPrefix="side" tab="agent" active={sideTab === 'agent'} className="overflow-y-auto">
            <AgentActivity version={agentSummary} events={events.events} loading={events.loading} error={events.error} now={now} />
          </TabPanel>
          <TabPanel idPrefix="side" tab="chat" active={sideTab === 'chat'}>
            <div className="min-h-0 flex-1 overflow-y-auto">
              <ChatHistory
                versions={versions}
                now={now}
                onOpenVersion={(v) => setViewing(v === current ? null : v)}
                onOpenFile={(v, p) => {
                  setViewing(v === current ? null : v);
                  openFile(p);
                }}
              />
            </div>
            <div className="shrink-0 border-t border-zinc-200/80 p-3 dark:border-zinc-800">
              <ChangeForm
                projectId={project.id}
                baseVersion={current}
                fromVersion={shownSummary?.status === 'succeeded' && shown !== current ? shown : null}
                disabledReason={changeDisabled}
                status={builderStatus}
                onQueued={onQueued}
              />
            </div>
          </TabPanel>
          <TabPanel idPrefix="side" tab="preview" active={sideTab === 'preview'}>
            <PreviewPanel projectId={project.id} status={builderStatus} version={shownSummary?.status === 'succeeded' ? shown : null} canEdit={canEdit} />
          </TabPanel>
          <TabPanel idPrefix="side" tab="versions" active={sideTab === 'versions'} className="overflow-y-auto">
            <div className="flex flex-col gap-5 p-3">
              <VersionHistory
                versions={versions}
                current={current}
                viewing={shown}
                canEdit={canEdit}
                busy={restore.pending || activeVersion !== null}
                now={now}
                onView={(v) => {
                  setViewing(v === current ? null : v);
                  setMobileView('main');
                }}
                onRestore={async (v) => {
                  if (current === null) return;
                  setRestoreNote(null);
                  const res = await restore.run(() => appBuilderApi.restore(project.id, v, current));
                  if (res.ok) {
                    const msg = restoreMessage(v, res.data);
                    setRestoreNote(msg);
                    toast.push(res.data.status === 'failed' ? 'error' : 'success', `Restore of v${v}`, msg);
                    app.reload();
                  } else toast.push('error', `Could not restore v${v}`, actionErrorMessage(res.error));
                }}
              />
              {versions.length >= 2 && (
                <details className="group rounded-lg border border-zinc-200/80 dark:border-zinc-800">
                  <summary className={cx('flex cursor-pointer list-none items-center gap-2 px-3 py-2 text-sm font-medium', FOCUS_RING)}>
                    <Icon.ChevronRight className="h-3.5 w-3.5 transition-transform duration-150 group-open:rotate-90" />
                    Compare versions
                  </summary>
                  <div className="border-t border-zinc-200/80 p-3 motion-safe:animate-fb-fade-in dark:border-zinc-800">
                    <CompareVersions versions={versions} />
                  </div>
                </details>
              )}
            </div>
          </TabPanel>
        </Panel>
      </div>
    </div>
  );
}

function BackLink() {
  return (
    <Link href="/builder" aria-label="All apps" title="All apps" className={cx('inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 dark:hover:bg-zinc-800 dark:hover:text-zinc-100', FOCUS_RING)}>
      <Icon.ChevronLeft className="h-4 w-4" />
    </Link>
  );
}

function FirstBuild({ active, canEdit, onShowAgent }: { active: VersionSummary | null; canEdit: boolean; onShowAgent: () => void }) {
  if (active && isActive(active.status)) {
    return (
      <EmptyHint icon={<span aria-hidden className="block h-5 w-5 animate-spin rounded-full border-2 border-indigo-500 border-r-transparent motion-reduce:animate-none" />} title={`Building v${active.version}…`}>
        <p>{active.stage ? `${stageLabel(active.stage)}.` : active.status === 'queued' ? 'Waiting for a worker.' : 'The agent is working.'} Files appear here when the build completes.</p>
        <Btn size="sm" variant="secondary" className="mt-3" onClick={onShowAgent}>
          Watch agent activity
        </Btn>
      </EmptyHint>
    );
  }
  return (
    <EmptyHint icon={<Icon.Sparkles className="h-5 w-5" />} title="No successful build yet">
      {canEdit ? 'Describe the app in the chat panel to generate it.' : 'Nothing has been built yet.'}
    </EmptyHint>
  );
}

export function WorkspaceSkeleton() {
  return (
    <div role="status" aria-label="Loading app" className="flex flex-col gap-3 lg:mx-[min(0px,calc(36rem-50vw+0.5rem))] lg:h-[calc(100dvh-8rem)]">
      <div className="flex items-center gap-3 rounded-xl border border-zinc-200/80 bg-white px-3 py-3 dark:border-zinc-800 dark:bg-zinc-900">
        <Skeleton className="h-8 w-8 rounded-lg" />
        <div className="flex flex-1 flex-col gap-1.5">
          <Skeleton className="h-3.5 w-40" />
          <Skeleton className="h-2.5 w-24" />
        </div>
        <Skeleton className="h-8 w-28 rounded-lg" />
      </div>
      <div className="grid flex-1 gap-3 lg:grid-cols-[15rem_minmax(0,1fr)_22rem] xl:grid-cols-[16rem_minmax(0,1fr)_26rem]">
        {[8, 14, 10].map((n, i) => (
          <div key={i} className={cx('rounded-xl border border-zinc-200/80 bg-white dark:border-zinc-800 dark:bg-zinc-900', i !== 1 && 'hidden lg:block')}>
            <SkeletonBlock lines={n} label={['Loading files', 'Loading code', 'Loading agent'][i]} />
          </div>
        ))}
      </div>
    </div>
  );
}
