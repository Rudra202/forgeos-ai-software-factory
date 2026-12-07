'use client';

/** The IDE-style builder workspace for one app (`/builder/[id]`). All state comes from the API. */

import Link from 'next/link';
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';

import { AgentActivity } from '@/features/appbuilder/agent';
import { appBuilderApi } from '@/features/appbuilder/api';
import { ApprovalBar } from '@/features/appbuilder/approval';
import { RebuildBar } from '@/features/appbuilder/rebuild';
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
  AGENT_STAGES,
  buildPollInterval,
  defaultFile,
  findingCounts,
  isActive,
  restoreMessage,
  reviewOutcome,
  splitError,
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
  const [explorerOpen, setExplorerOpen] = useState(true);
  const [sideWidth, setSideWidth] = useSideWidth();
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
    // Headline only: the full error and the rebuild action are shown once, above the workbench.
    else if (done.status === 'failed') toast.push('error', `v${done.version} failed`, splitError(done.error).headline);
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
  const latest = [...versions].sort((a, b) => b.version - a.version)[0] ?? null;
  const rebuildable = canEdit && activeVersion === null && latest !== null && latest.kind !== 'restore' && (latest.status === 'failed' || latest.status === 'cancelled') ? latest : null;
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
    <div
      className="fb-motion flex flex-col gap-2 lg:h-[calc(100dvh-7rem)] lg:min-h-[640px]"
      style={{ '--ab-explorer': explorerOpen ? '15rem' : '0rem', '--ab-side': `${sideWidth}rem` } as CSSProperties}
    >
      {/* Header: identity, state and the version-level actions */}
      <header className="flex shrink-0 flex-col gap-2 rounded-xl border border-line bg-surface px-3 py-2 sm:flex-row sm:items-center">
        <div className="flex min-w-0 items-center gap-2">
          <BackLink />
          <div className="min-w-0">
            <h1 className="truncate text-base font-semibold tracking-tight">{project.name}</h1>
            <p className="flex flex-wrap items-center gap-1.5 text-[11px] text-fg-subtle">
              <span
                aria-live="polite"
                className={cx(
                  'inline-flex items-center gap-1',
                  save.tone === 'green' && 'text-success',
                  save.tone === 'indigo' && 'text-accent',
                  save.tone === 'red' && 'text-danger',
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
            <label className="flex items-center gap-1 text-xs text-fg-subtle">
              <span className="sr-only">Version shown</span>
              <Icon.History className="h-3.5 w-3.5" />
              <select
                value={shown ?? ''}
                onChange={(e) => setViewing(Number(e.target.value) === current ? null : Number(e.target.value))}
                className={cx('h-8 rounded-lg border border-line bg-surface px-2 text-xs text-fg', FOCUS_RING)}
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
          <Link href={`/projects/${project.id}`} className={cx('hidden h-8 items-center rounded-lg px-2 text-xs text-fg-subtle hover:bg-surface-muted hover:text-fg md:inline-flex', FOCUS_RING)}>
            Project
          </Link>
          <IconBtn label="Refresh" onClick={() => { app.reload(); version.reload(); status.reload(); }}>
            <Icon.Refresh className="h-3.5 w-3.5" />
          </IconBtn>
          <ExportButton projectId={project.id} version={shownSummary?.status === 'succeeded' ? shown : null} appName={project.name} />
        </div>
      </header>

      {/* Notices: at most one line each, stated once. */}
      {status.status === 'error' && <InlineError message={`Builder status unavailable: ${status.error.message}`} onRetry={status.reload} />}
      {builderStatus?.mode === 'demo' && (
        <p role="status" className="shrink-0 rounded-lg border border-warning/30 bg-warning-soft px-3 py-1.5 text-xs text-warning">
          <strong>Demo mode:</strong> AI is not configured. {builderStatus.configuration_message} Every result is a labelled demo template, not AI.
        </p>
      )}
      {rebuildable && <RebuildBar projectId={project.id} version={rebuildable} onQueued={onQueued} />}
      {restoreNote && (
        <p role="status" className="flex shrink-0 items-center gap-2 rounded-lg border border-success/30 bg-success-soft px-3 py-1.5 text-xs text-success motion-safe:animate-fb-slide-up">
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
            { key: 'side', label: 'Chat & agent', icon: <Icon.Chat className="h-3.5 w-3.5" /> },
          ]}
        />
      </div>

      {/* Workbench: one connected frame; explorer | editor | assistant, divided by rules, not separate cards. */}
      <div
        data-testid="workbench"
        className="grid min-h-0 flex-1 overflow-hidden rounded-xl border border-line bg-surface lg:grid-cols-[min(var(--ab-explorer),13rem)_minmax(0,1fr)_min(var(--ab-side),22rem)] xl:grid-cols-[var(--ab-explorer)_minmax(0,1fr)_var(--ab-side)]"
      >
        {/* Left: explorer */}
        <section
          aria-label="Explorer"
          className={cx('flex min-h-[50vh] min-w-0 flex-col overflow-hidden lg:min-h-0 lg:border-r lg:border-line', mobileView !== 'files' && 'hidden', explorerOpen ? 'lg:flex' : 'lg:hidden')}
        >
          <PanelHeader title={`Files${shown !== null ? ` · v${shown}` : ''}`} icon={<Icon.Folder className="h-3.5 w-3.5" />}>
            {files.length > 0 && <span className="text-[11px] text-fg-subtle">{files.length}</span>}
            <IconBtn label="Hide files" className="hidden lg:inline-flex" onClick={() => setExplorerOpen(false)}>
              <Icon.ChevronLeft className="h-3.5 w-3.5" />
            </IconBtn>
          </PanelHeader>
          {files.length > 0 && (
            <div className="border-b border-line p-2">
              <label htmlFor="file-filter" className="sr-only">
                Filter files
              </label>
              <input
                id="file-filter"
                type="search"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="Filter files…"
                className="h-7 w-full rounded-md border border-line bg-surface-muted px-2 text-xs outline-none focus:border-accent focus:bg-surface"
              />
            </div>
          )}
          <div className="min-h-0 flex-1 overflow-y-auto">
            {shown === null ? (
              <p className="px-3 py-3 text-xs text-fg-subtle">
                {activeVersion !== null ? 'Files appear when the first build completes.' : 'No files yet: no build has succeeded.'}
              </p>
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
            <p className="border-t border-line px-3 py-2 text-[11px] text-fg-subtle">
              Deleted in v{detail.version}: <span className="font-mono">{detail.deleted_paths.join(', ')}</span>
            </p>
          )}
        </section>

        {/* Center: generated code / proposed changes / plan / review findings, with the approval decision underneath */}
        <section aria-label="Editor" className={cx('flex min-h-[60vh] min-w-0 flex-col overflow-hidden lg:col-start-2 lg:min-h-0', mobileView !== 'main' && 'hidden lg:flex')}>
          <div className="flex min-h-11 shrink-0 items-center gap-1 border-b border-line px-2">
            {!explorerOpen && (
              <IconBtn label="Show files" className="hidden lg:inline-flex" onClick={() => setExplorerOpen(true)}>
                <Icon.Folder className="h-3.5 w-3.5" />
              </IconBtn>
            )}
            <Tabs<CenterTab>
              idPrefix="center"
              label="Editor views"
              value={centerTab}
              onChange={setCenterTab}
              tabs={[
                { key: 'code', label: 'Generated code', icon: <Icon.Code className="h-3.5 w-3.5" /> },
                { key: 'diff', label: baseNum ? `Changes vs v${baseNum}` : 'Changes', icon: <Icon.Diff className="h-3.5 w-3.5" /> },
                { key: 'plan', label: 'Plan', icon: <Icon.List className="h-3.5 w-3.5" /> },
                {
                  key: 'review',
                  label: 'Review',
                  icon: <Icon.Shield className="h-3.5 w-3.5" />,
                  badge: counts.error + counts.warning > 0 ? counts.error + counts.warning : undefined,
                },
              ]}
            />
          </div>
          <div className="flex min-h-0 flex-1 flex-col">
            {shown === null ? (
              <FirstBuild
                active={activeSummary}
                failed={rebuildable}
                canEdit={canEdit}
                onShowAgent={() => { setSideTab('agent'); setMobileView('side'); }}
                onDescribe={() => {
                  setSideTab('chat');
                  setMobileView('side');
                  window.setTimeout(() => document.getElementById('change-prompt')?.focus(), 0);
                }}
              />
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
          </div>
          {detail && detail.status === 'succeeded' && (
            <div className="shrink-0 border-t border-line p-2">
              <ApprovalBar projectId={project.id} version={detail} canEdit={canEdit} onDecided={version.reload} onShowReview={() => setCenterTab('review')} />
            </div>
          )}
        </section>

        {/* Right: chat / agent / versions / preview (resizable on desktop) */}
        <section
          aria-label="Assistant"
          className={cx('relative flex min-h-[70vh] min-w-0 flex-col overflow-hidden lg:col-start-3 lg:min-h-0 lg:border-l lg:border-line', mobileView !== 'side' && 'hidden lg:flex')}
        >
          <ResizeHandle width={sideWidth} min={SIDE_MIN} max={SIDE_MAX} onChange={setSideWidth} label="Resize the assistant panel" />
          <div className="flex min-h-11 shrink-0 items-center border-b border-line px-2">
            <Tabs<SideTab>
              idPrefix="side"
              label="Assistant panels"
              value={sideTab}
              onChange={setSideTab}
              tabs={[
                { key: 'chat', label: 'Chat', icon: <Icon.Chat className="h-3.5 w-3.5" /> },
                {
                  key: 'agent',
                  label: 'Agent',
                  icon: activeVersion !== null ? <span aria-hidden className="h-2 w-2 rounded-full bg-accent motion-safe:animate-pulse" /> : <Icon.Activity className="h-3.5 w-3.5" />,
                },
                { key: 'versions', label: 'Versions', icon: <Icon.History className="h-3.5 w-3.5" />, badge: versions.length },
                { key: 'preview', label: 'Preview', icon: <Icon.Monitor className="h-3.5 w-3.5" /> },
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
            <div className="shrink-0 border-t border-line p-3">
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
                <details className="group rounded-lg border border-line">
                  <summary className={cx('flex cursor-pointer list-none items-center gap-2 px-3 py-2 text-sm font-medium', FOCUS_RING)}>
                    <Icon.ChevronRight className="h-3.5 w-3.5 transition-transform duration-150 group-open:rotate-90" />
                    Compare versions
                  </summary>
                  <div className="border-t border-line p-3 motion-safe:animate-fb-fade-in">
                    <CompareVersions versions={versions} />
                  </div>
                </details>
              )}
            </div>
          </TabPanel>
        </section>
      </div>
    </div>
  );
}

const SIDE_MIN = 20;
const SIDE_MAX = 40;
const SIDE_DEFAULT = 26;
const SIDE_KEY = 'forgeos.builder.sideWidth';

/** Assistant panel width in rem, remembered per browser. */
function useSideWidth(): [number, (w: number) => void] {
  const [width, setWidth] = useState(SIDE_DEFAULT);
  useEffect(() => {
    try {
      const saved = Number(window.localStorage.getItem(SIDE_KEY));
      if (saved >= SIDE_MIN && saved <= SIDE_MAX) setWidth(saved);
    } catch {
      // storage unavailable: keep the default
    }
  }, []);
  const set = useCallback((w: number) => {
    const next = Math.round(Math.min(SIDE_MAX, Math.max(SIDE_MIN, w)) * 2) / 2;
    setWidth(next);
    try {
      window.localStorage.setItem(SIDE_KEY, String(next));
    } catch {
      // ignore
    }
  }, []);
  return [width, set];
}

/** Vertical splitter on the panel's left edge: drag with the pointer, or focus it and use the arrow keys. */
function ResizeHandle({ width, min, max, onChange, label }: { width: number; min: number; max: number; onChange: (w: number) => void; label: string }) {
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={width}
      aria-valuemin={min}
      aria-valuemax={max}
      tabIndex={0}
      title="Drag to resize (or focus and use ← →)"
      onKeyDown={(e) => {
        if (e.key === 'ArrowLeft') onChange(width + 1);
        else if (e.key === 'ArrowRight') onChange(width - 1);
        else if (e.key === 'Home') onChange(max);
        else if (e.key === 'End') onChange(min);
        else return;
        e.preventDefault();
      }}
      onPointerDown={(e) => {
        const startX = e.clientX;
        const startWidth = width;
        const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
        const target = e.currentTarget;
        target.setPointerCapture(e.pointerId);
        const move = (ev: PointerEvent) => onChange(startWidth + (startX - ev.clientX) / rem);
        const up = () => {
          target.removeEventListener('pointermove', move);
          target.removeEventListener('pointerup', up);
        };
        target.addEventListener('pointermove', move);
        target.addEventListener('pointerup', up);
      }}
      className={cx(
        'absolute inset-y-0 left-0 z-10 hidden w-1.5 -translate-x-1/2 cursor-col-resize touch-none bg-transparent transition-colors hover:bg-accent focus-visible:bg-accent lg:block',
        FOCUS_RING,
      )}
    />
  );
}

function BackLink() {
  return (
    <Link href="/builder" aria-label="All apps" title="All apps" className={cx('inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-fg-subtle hover:bg-surface-muted hover:text-fg', FOCUS_RING)}>
      <Icon.ChevronLeft className="h-4 w-4" />
    </Link>
  );
}

function FirstBuild({ active, failed, canEdit, onShowAgent, onDescribe }: {
  active: VersionSummary | null;
  failed: VersionSummary | null;
  canEdit: boolean;
  onShowAgent: () => void;
  onDescribe: () => void;
}) {
  if (active && isActive(active.status)) {
    return (
      <EmptyHint icon={<span aria-hidden className="block h-5 w-5 animate-spin rounded-full border-2 border-accent border-r-transparent motion-reduce:animate-none" />} title={`Building v${active.version}…`}>
        <p>{active.stage ? `${stageLabel(active.stage)}.` : active.status === 'queued' ? 'Waiting for a worker.' : 'The agent is working.'} Files appear here when the build completes.</p>
        <Btn size="sm" variant="secondary" className="mt-3" onClick={onShowAgent}>
          Watch agent activity
        </Btn>
      </EmptyHint>
    );
  }
  // No version yet: explain the pipeline instead of leaving a large blank area.
  return (
    <div className="flex flex-1 flex-col justify-center gap-4 overflow-y-auto px-6 py-8">
      <div>
        <p className="text-sm font-medium text-fg">
          {failed ? `v${failed.version} produced no files` : 'No generated code yet'}
        </p>
        <p className="mt-1 max-w-prose text-sm text-fg-subtle">
          {failed
            ? 'Nothing was saved. Rebuild it above (optionally with another provider), or describe a smaller app in Chat.'
            : canEdit
              ? 'Describe the app in Chat. The agent plans it, generates the files, inspects and reviews them; you then review the result here and decide.'
              : 'Nothing has been built yet.'}
        </p>
      </div>
      <ol aria-label="Build pipeline" className="grid max-w-xl gap-1.5 text-xs text-fg-muted sm:grid-cols-2">
        {AGENT_STAGES.map((st, i) => (
          <li key={st.key} className="flex items-center gap-2 rounded-md border border-line px-2 py-1.5">
            <span className="w-4 text-right font-mono text-[10px] text-fg-subtle">{i + 1}</span>
            {st.label}
          </li>
        ))}
      </ol>
      {canEdit && !failed && (
        <div>
          <Btn size="sm" variant="secondary" onClick={onDescribe}>
            <Icon.Chat className="h-3.5 w-3.5" /> Describe the app
          </Btn>
        </div>
      )}
    </div>
  );
}

export function WorkspaceSkeleton() {
  return (
    <div role="status" aria-label="Loading app" className="flex flex-col gap-3 lg:h-[calc(100dvh-8rem)]">
      <div className="flex items-center gap-3 rounded-xl border border-line bg-surface px-3 py-3">
        <Skeleton className="h-8 w-8 rounded-lg" />
        <div className="flex flex-1 flex-col gap-1.5">
          <Skeleton className="h-3.5 w-40" />
          <Skeleton className="h-2.5 w-24" />
        </div>
        <Skeleton className="h-8 w-28 rounded-lg" />
      </div>
      <div className="grid flex-1 gap-3 lg:grid-cols-[15rem_minmax(0,1fr)_22rem] xl:grid-cols-[16rem_minmax(0,1fr)_26rem]">
        {[8, 14, 10].map((n, i) => (
          <div key={i} className={cx('rounded-xl border border-line bg-surface', i !== 1 && 'hidden lg:block')}>
            <SkeletonBlock lines={n} label={['Loading files', 'Loading code', 'Loading agent'][i]} />
          </div>
        ))}
      </div>
    </div>
  );
}
