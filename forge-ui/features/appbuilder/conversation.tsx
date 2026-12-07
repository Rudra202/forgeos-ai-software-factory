'use client';

/** The conversation: each request and the agent's answer, plus the change form. */

import { useEffect, useRef, useState } from 'react';

import { appBuilderApi } from '@/features/appbuilder/api';
import { ModelNote } from '@/features/appbuilder/model';
import { Icon } from '@/features/appbuilder/icons';
import { BuildStatusPill, Btn, cx, FOCUS_RING, Pill } from '@/features/appbuilder/primitives';
import { useMutation } from '@/hooks/useApiData';
import { selectionBody } from '@/lib/aiProviders';
import { selectionBlocker, useAiSelection } from '@/lib/aiSelection';
import { actionErrorMessage } from '@/lib/api';
import {
  CHANGE_MIN,
  EXAMPLE_CHANGES,
  isActive,
  kindLabel,
  PROMPT_MAX,
  sourceLabel,
  splitError,
  stageLabel,
  timeAgo,
  type BuilderStatus,
  type VersionSummary,
} from '@/lib/appbuilder';

export function ChatHistory({
  versions,
  now = Date.now(),
  onOpenVersion,
  onOpenFile,
}: {
  versions: VersionSummary[];
  now?: number;
  onOpenVersion?: (v: number) => void;
  onOpenFile?: (version: number, path: string) => void;
}) {
  const ordered = [...versions].sort((a, b) => a.version - b.version);
  const endRef = useRef<HTMLLIElement>(null);
  const last = ordered[ordered.length - 1];
  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: 'nearest' });
  }, [ordered.length, last?.status]);
  if (ordered.length === 0) {
    return <p className="p-4 text-sm text-fg-subtle">No requests yet.</p>;
  }
  return (
    <ol aria-label="Conversation" className="flex flex-col gap-4 p-3">
      {ordered.map((v) => {
        const label = sourceLabel(v);
        return (
          <li key={v.version} className="flex flex-col gap-2 motion-safe:animate-fb-slide-up">
            <div className="ml-6 self-end rounded-card rounded-br-sm bg-surface-muted px-3.5 py-2 text-sm text-fg">
              <span className="mb-0.5 block text-[11px] text-fg-subtle">
                You · {kindLabel(v.kind).toLowerCase()} · v{v.version}
                {v.source_version ? ` (from v${v.source_version})` : ''} · {timeAgo(v.created_at, now)}
              </span>
              <span className="whitespace-pre-line break-words">{v.prompt}</span>
            </div>
            <div className="mr-6 flex gap-2">
              <span aria-hidden className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-accent to-accent text-white">
                <Icon.Sparkles className="h-3.5 w-3.5" />
              </span>
              <div className="min-w-0 flex-1 rounded-2xl rounded-tl-md border border-line bg-surface px-3.5 py-2 text-sm shadow-sm">
                <span className="mb-1 flex flex-wrap items-center gap-1">
                  <BuildStatusPill status={v.status} />
                  {label && <Pill tone={v.simulated ? 'amber' : 'indigo'}>{label}</Pill>}
                </span>
                {isActive(v.status) && (
                  <span className="text-fg-subtle">
                    {v.status === 'queued' ? 'Queued, waiting for a worker…' : `${stageLabel(v.stage) || 'Working'}…`}
                  </span>
                )}
                {v.status === 'succeeded' && (
                  <>
                    {v.summary && <span className="block whitespace-pre-line break-words text-fg">{v.summary}</span>}
                    <ChangedFiles v={v} onOpenFile={onOpenFile} />
                    {onOpenVersion && (
                      <button type="button" onClick={() => onOpenVersion(v.version)} className={cx('mt-1 text-xs text-accent hover:underline', FOCUS_RING)}>
                        View v{v.version}
                      </button>
                    )}
                  </>
                )}
                {v.status === 'failed' && <span className="block break-words text-danger">{splitError(v.error).headline}</span>}
                {v.status === 'cancelled' && <span className="block text-fg-subtle">Cancelled. No files were changed.</span>}
              </div>
            </div>
          </li>
        );
      })}
      <li ref={endRef} aria-hidden />
    </ol>
  );
}

function ChangedFiles({ v, onOpenFile }: { v: VersionSummary; onOpenFile?: (version: number, path: string) => void }) {
  const [open, setOpen] = useState(false);
  const n = v.changed_paths.length;
  const d = v.deleted_paths.length;
  if (n === 0 && d === 0) return <span className="mt-1 block text-xs text-fg-subtle">No files changed.</span>;
  return (
    <div className="mt-1.5">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className={cx('inline-flex items-center gap-1 text-xs text-fg-subtle hover:text-fg', FOCUS_RING)}
      >
        <Icon.ChevronRight className={cx('h-3 w-3 transition-transform duration-150', open && 'rotate-90')} />
        {n} file{n === 1 ? '' : 's'} added/changed{d ? `, ${d} deleted` : ''}
      </button>
      {open && (
        <ul className="mt-1 flex flex-col gap-0.5 pl-4 font-mono text-[11px] motion-safe:animate-fb-fade-in">
          {v.changed_paths.map((p) => (
            <li key={p}>
              {onOpenFile ? (
                <button type="button" onClick={() => onOpenFile(v.version, p)} className={cx('text-accent hover:underline', FOCUS_RING)}>
                  {p}
                </button>
              ) : (
                p
              )}
            </li>
          ))}
          {v.deleted_paths.map((p) => (
            <li key={p} className="text-danger line-through">
              {p}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function ChangeForm({
  projectId,
  baseVersion,
  fromVersion = null,
  disabledReason = null,
  status = null,
  onQueued,
}: {
  projectId: string;
  /** The app's current version (null before the first success). */
  baseVersion: number | null;
  /** An older succeeded version the user is viewing; offered as "Improve this version". */
  fromVersion?: number | null;
  /** When set, the form is disabled and this explains why. */
  disabledReason?: string | null;
  status?: BuilderStatus | null;
  onQueued: (v: VersionSummary) => void;
}) {
  const [prompt, setPrompt] = useState('');
  const [error, setError] = useState<string>();
  const [useFrom, setUseFrom] = useState(true);
  const ai = useAiSelection();
  const selection = ai.selection;
  const { pending, run } = useMutation();
  const isNew = baseVersion === null;
  const from = fromVersion !== null && fromVersion !== baseVersion && useFrom ? fromVersion : null;
  const disabled = disabledReason !== null;
  const tooShort = prompt.trim().length < CHANGE_MIN;
  const blocker = selectionBlocker(ai);

  const submit = async () => {
    if (disabled || pending || tooShort || blocker) return;
    setError(undefined);
    const body: { prompt: string; base_version: number | null; from_version?: number; provider?: string; model?: string } = {
      prompt: prompt.trim(),
      base_version: baseVersion,
      ...selectionBody(selection),
    };
    if (from !== null) body.from_version = from;
    const res = await run(() => appBuilderApi.requestChange(projectId, body));
    if (res.ok) {
      setPrompt('');
      onQueued(res.data);
    } else setError(actionErrorMessage(res.error));
  };

  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      {fromVersion !== null && fromVersion !== baseVersion && !isNew && (
        <label className="flex items-center gap-2 rounded-lg bg-accent-soft px-2.5 py-1.5 text-xs text-accent-soft-fg">
          <input type="checkbox" checked={useFrom} onChange={(e) => setUseFrom(e.target.checked)} className="accent-accent" />
          Improve this version (v{fromVersion}) instead of the current v{baseVersion}
        </label>
      )}
      <div
        className={cx(
          'rounded-xl border bg-surface shadow-sm transition-[border-color,box-shadow] focus-within:border-accent focus-within:ring-4 focus-within:ring-accent',
          error ? 'border-danger' : 'border-line',
          disabled && 'opacity-70',
        )}
      >
        <label htmlFor="change-prompt" className="sr-only">
          {isNew ? 'Describe the app to generate' : from !== null ? `Request a change to version ${from}` : `Request a change to version ${baseVersion}`}
        </label>
        <textarea
          id="change-prompt"
          value={prompt}
          maxLength={PROMPT_MAX}
          rows={3}
          disabled={disabled}
          aria-invalid={Boolean(error)}
          aria-describedby="change-prompt-help"
          placeholder={isNew ? 'Describe the app to generate…' : 'Ask for a change, e.g. “Add a dark mode toggle to the header”'}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
              e.preventDefault();
              void submit();
            }
          }}
          className="block w-full resize-none rounded-t-xl bg-transparent px-3 pt-2.5 text-sm text-fg outline-none placeholder:text-fg-subtle disabled:cursor-not-allowed"
        />
        <div className="flex items-center gap-2 px-2 pb-2">
          <span id="change-prompt-help" className="min-w-0 flex-1 truncate text-[11px] text-fg-subtle">
            {disabledReason ?? blocker ?? `${prompt.trim().length}/${PROMPT_MAX} · Ctrl+Enter to send`}
          </span>
          <Btn type="submit" variant="primary" size="sm" pending={pending} disabled={disabled || tooShort || blocker !== null}>
            <Icon.Send className="h-3.5 w-3.5" />
            {isNew ? 'Generate' : 'Send'}
          </Btn>
        </div>
      </div>
      {!disabled && prompt.length === 0 && !isNew && (
        <div className="flex flex-wrap gap-1.5" aria-label="Example change requests">
          {EXAMPLE_CHANGES.map((ex) => (
            <button
              key={ex}
              type="button"
              onClick={() => setPrompt(ex)}
              className={cx('rounded-full border border-line px-2.5 py-1 text-[11px] text-fg-muted transition-colors hover:border-accent hover:bg-accent-soft hover:text-accent', FOCUS_RING)}
            >
              {ex}
            </button>
          ))}
        </div>
      )}
      {error && (
        <p role="alert" className="rounded-lg bg-danger-soft px-3 py-2 text-xs text-danger">
          {error}
        </p>
      )}
      {!disabled && <ModelNote />}
      {status?.mode === 'demo' && !selection && (
        <p className="text-[11px] text-warning">Demo mode: no AI call is made. The result is the labelled demo template, not an implementation of your request.</p>
      )}
    </form>
  );
}
