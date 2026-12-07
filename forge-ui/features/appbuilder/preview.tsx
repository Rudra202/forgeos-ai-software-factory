'use client';

/**
 * Live preview lifecycle. The UI shows a running preview only when the API reports one `running` with a URL;
 * otherwise it shows the API's state and reason (on this host: blocked, with the missing prerequisites).
 */

import { useState } from 'react';

import { appBuilderApi } from '@/features/appbuilder/api';
import { Icon } from '@/features/appbuilder/icons';
import { Btn, cx, IconBtn, InlineError, Pill, SkeletonBlock, type PillTone } from '@/features/appbuilder/primitives';
import { useToast } from '@/features/appbuilder/toast';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { actionErrorMessage } from '@/lib/api';
import {
  formatTime,
  PREVIEW_STATUS_LABEL,
  previewIsLive,
  safePreviewUrl,
  type BuilderStatus,
  type PreviewOut,
  type PreviewStatus,
} from '@/lib/appbuilder';

const TONE: Record<PreviewStatus, PillTone> = {
  blocked: 'amber',
  queued: 'indigo',
  starting: 'indigo',
  running: 'green',
  stopped: 'neutral',
  failed: 'red',
  expired: 'neutral',
};

/** Pure view of a preview state (exported for tests). */
export function PreviewBody({
  status,
  preview,
  frameKey = 0,
}: {
  status: BuilderStatus | null;
  preview: PreviewOut | null;
  frameKey?: number;
}) {
  const url = safePreviewUrl(preview);
  const capability = status?.preview;
  if (url && preview) {
    return (
      <div className="flex min-h-0 flex-1 flex-col motion-safe:animate-fb-fade-in">
        <div className="flex items-center gap-2 border-b border-zinc-200/80 px-3 py-1.5 text-xs dark:border-zinc-800">
          <span className="min-w-0 flex-1 truncate rounded-md bg-zinc-100 px-2 py-1 font-mono text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">{url}</span>
          <a href={url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-indigo-600 hover:underline dark:text-indigo-400">
            Open <Icon.External className="h-3 w-3" />
          </a>
        </div>
        <iframe key={frameKey} title={`Preview of version ${preview.version}`} src={url} sandbox="allow-scripts allow-forms" className="min-h-80 w-full flex-1 bg-white" />
      </div>
    );
  }

  const blocked = preview?.status === 'blocked' || (!preview && capability && !capability.available);
  const reason = preview?.reason ?? (preview ? null : (capability?.reason ?? status?.preview_message ?? null));
  const missing = preview?.missing?.length ? preview.missing : !preview ? (capability?.missing ?? []) : [];
  const live = previewIsLive(preview);

  return (
    <div className="flex flex-col gap-4 p-4 motion-safe:animate-fb-fade-in">
      <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed border-zinc-300 bg-zinc-50/60 px-4 py-8 text-center dark:border-zinc-700 dark:bg-zinc-950/40">
        <span
          className={cx(
            'flex h-10 w-10 items-center justify-center rounded-full',
            blocked ? 'bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-300' : 'bg-zinc-100 text-zinc-500 dark:bg-zinc-800',
          )}
        >
          {live ? (
            <span aria-hidden className="h-4 w-4 animate-spin rounded-full border-2 border-current border-r-transparent motion-reduce:animate-none" />
          ) : blocked ? (
            <Icon.Lock className="h-5 w-5" />
          ) : (
            <Icon.Monitor className="h-5 w-5" />
          )}
        </span>
        <div>
          <p className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
            {live
              ? preview!.status === 'running'
                ? 'Preview running, but no viewable URL was reported'
                : `Preview ${PREVIEW_STATUS_LABEL[preview!.status].toLowerCase()}…`
              : blocked
                ? 'Live preview is blocked on this server'
                : preview?.status === 'failed'
                  ? 'Preview failed'
                  : preview?.status === 'expired'
                    ? 'Preview expired'
                    : preview?.status === 'stopped'
                      ? 'Preview stopped'
                      : 'No preview running'}
          </p>
          {reason && <p className="mt-1 max-w-md text-sm text-zinc-600 dark:text-zinc-400">{reason}</p>}
          {!reason && !blocked && !live && (
            <p className="mt-1 max-w-md text-sm text-zinc-500">Start a preview to ask the server for an isolated runtime. Generated code never runs outside one.</p>
          )}
        </div>
      </div>
      {missing.length > 0 && (
        <div>
          <h3 className="mb-1.5 text-[11px] font-semibold tracking-wide text-zinc-500 uppercase">Missing prerequisites</h3>
          <ul aria-label="Missing preview prerequisites" className="flex flex-col gap-1">
            {missing.map((m) => (
              <li key={m} className="flex items-start gap-2 text-sm text-zinc-700 dark:text-zinc-300">
                <Icon.XCircle className="mt-0.5 h-4 w-4 shrink-0 text-amber-500" />
                {m}
              </li>
            ))}
          </ul>
        </div>
      )}
      <p className="text-xs text-zinc-500">
        ForgeOS never runs generated code on this host or in the API. You can always download the ZIP and run it locally with{' '}
        <code className="rounded bg-zinc-100 px-1 font-mono dark:bg-zinc-800">npm install && npm run dev</code>.
      </p>
    </div>
  );
}

export function PreviewPanel({
  projectId,
  status,
  version,
  canEdit,
}: {
  projectId: string;
  status: BuilderStatus | null;
  /** The succeeded version to preview, or null. */
  version: number | null;
  canEdit: boolean;
}) {
  const toast = useToast();
  const state = useApiData((signal) => appBuilderApi.preview(projectId, signal), [projectId]);
  const start = useMutation();
  const stop = useMutation();
  const [override, setOverride] = useState<PreviewOut | null | undefined>(undefined);
  const [frameKey, setFrameKey] = useState(0);
  const [actionError, setActionError] = useState<string>();
  const preview = override !== undefined ? override : state.status === 'ready' ? state.data : null;
  const live = previewIsLive(preview);
  // While the API reports the preview queued or starting, follow it until it settles.
  const settling = live && preview?.status !== 'running';
  useInterval(
    () => {
      setOverride(undefined);
      state.reload();
    },
    2000,
    settling,
  );

  const startDisabled = !canEdit ? 'Only editors and owners can start a preview.' : version === null ? 'No successful version to preview yet.' : live ? 'A preview is already active.' : null;
  const stopDisabled = !canEdit ? 'Only editors and owners can stop a preview.' : !live ? 'No preview is running.' : null;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-center gap-2 border-b border-zinc-200/80 px-3 py-2 dark:border-zinc-800">
        {preview ? <Pill tone={TONE[preview.status]}>{PREVIEW_STATUS_LABEL[preview.status]}</Pill> : <Pill>Not started</Pill>}
        {preview && <span className="text-[11px] text-zinc-500">v{preview.version} · {formatTime(preview.created_at)}</span>}
        <span className="ml-auto flex items-center gap-1">
          <IconBtn
            label="Refresh preview status"
            onClick={() => {
              setOverride(undefined);
              setFrameKey((k) => k + 1);
              state.reload();
            }}
          >
            <Icon.Refresh className="h-3.5 w-3.5" />
          </IconBtn>
          <Btn
            size="sm"
            variant="secondary"
            pending={stop.pending}
            disabled={stopDisabled !== null}
            title={stopDisabled ?? 'Stop the preview'}
            onClick={async () => {
              setActionError(undefined);
              const res = await stop.run(() => appBuilderApi.stopPreview(projectId));
              if (res.ok) {
                setOverride(res.data);
                toast.push('info', 'Preview stopped');
              } else setActionError(actionErrorMessage(res.error));
            }}
          >
            <Icon.Stop className="h-3 w-3" /> Stop
          </Btn>
          <Btn
            size="sm"
            variant="primary"
            pending={start.pending}
            disabled={startDisabled !== null}
            title={startDisabled ?? `Request a preview of v${version}`}
            onClick={async () => {
              if (version === null) return;
              setActionError(undefined);
              const res = await start.run(() => appBuilderApi.startPreview(projectId, version));
              if (res.ok) {
                setOverride(res.data);
                if (res.data.status === 'blocked') toast.push('info', 'Preview is blocked', res.data.reason ?? 'No validated isolated runtime is available.');
                else toast.push('success', `Preview ${PREVIEW_STATUS_LABEL[res.data.status].toLowerCase()}`);
              } else setActionError(actionErrorMessage(res.error));
            }}
          >
            <Icon.Play className="h-3 w-3" /> Start
          </Btn>
        </span>
      </div>
      {actionError && <InlineError message={actionError} />}
      {state.status === 'loading' && override === undefined ? (
        <SkeletonBlock lines={4} label="Loading preview status" />
      ) : state.status === 'error' && override === undefined ? (
        <InlineError message={state.error.message} onRetry={state.reload} />
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <PreviewBody status={status} preview={preview} frameKey={frameKey} />
        </div>
      )}
    </div>
  );
}
