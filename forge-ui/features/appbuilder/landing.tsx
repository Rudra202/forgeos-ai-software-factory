'use client';

/** /builder landing: the prompt-first create form and the app cards. */

import Link from 'next/link';
import { useState } from 'react';

import { appBuilderApi } from '@/features/appbuilder/api';
import { ModelNote } from '@/features/appbuilder/model';
import { Icon } from '@/features/appbuilder/icons';
import { BuildStatusPill, Btn, cx, FOCUS_RING, Pill, ProgressBar, Skeleton } from '@/features/appbuilder/primitives';
import { useMutation } from '@/hooks/useApiData';
import { selectionBody } from '@/lib/aiProviders';
import { selectionBlocker, useAiSelection } from '@/lib/aiSelection';
import { actionErrorMessage, type Project, type Workspace } from '@/lib/api';
import {
  EXAMPLE_PROMPTS,
  isActive,
  PROMPT_MAX,
  PROMPT_MIN,
  sourceLabel,
  stageLabel,
  timeAgo,
  type AppListItem,
  type BuilderStatus,
} from '@/lib/appbuilder';

export function CreateAppForm({
  workspaces,
  status = null,
  onCreated,
}: {
  workspaces: Workspace[];
  status?: BuilderStatus | null;
  onCreated: (project: Project) => void;
}) {
  const editable = workspaces.filter((w) => w.role !== 'viewer');
  const [workspaceId, setWorkspaceId] = useState(editable[0]?.id ?? '');
  const [name, setName] = useState('');
  const [prompt, setPrompt] = useState('');
  const ai = useAiSelection();
  const selection = ai.selection;
  const [error, setError] = useState<string>();
  const [fields, setFields] = useState<Record<string, string>>({});
  const { pending, run } = useMutation();
  if (editable.length === 0) {
    return (
      <p className="rounded-xl border border-dashed border-line-strong px-4 py-6 text-center text-sm text-fg-subtle">
        You need the editor role in a workspace to create apps. You can still open apps shared with you below.
      </p>
    );
  }
  const len = prompt.trim().length;
  const missing = !workspaceId ? 'Choose a workspace.' : !name.trim() ? 'Name your app.' : len < PROMPT_MIN ? `Describe your app (at least ${PROMPT_MIN} characters).` : selectionBlocker(ai);
  const submit = async () => {
    if (missing || pending) return;
    setError(undefined);
    setFields({});
    const res = await run(() => appBuilderApi.create({ workspace_id: workspaceId, name: name.trim(), prompt: prompt.trim(), ...selectionBody(selection) }));
    if (res.ok) onCreated(res.data.project);
    else {
      setError(actionErrorMessage(res.error));
      setFields(res.error.fieldErrors);
    }
  };
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <div
        className={cx(
          'rounded-card border bg-surface shadow-card transition-[border-color,box-shadow] focus-within:border-accent focus-within:ring-2 focus-within:ring-focus/30',
          fields.prompt ? 'border-danger' : 'border-line',
        )}
      >
        <label htmlFor="app-prompt" className="sr-only">
          Describe your app
        </label>
        <textarea
          id="app-prompt"
          rows={5}
          value={prompt}
          maxLength={PROMPT_MAX}
          required
          aria-invalid={Boolean(fields.prompt)}
          aria-describedby="app-prompt-help"
          placeholder="Describe the app you want to build. What should people be able to do with it?"
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
              e.preventDefault();
              void submit();
            }
          }}
          className="block w-full resize-y rounded-t-2xl bg-transparent px-4 pt-4 text-[15px] leading-relaxed text-fg outline-none placeholder:text-fg-subtle"
        />
        <div className="flex flex-col gap-2 border-t border-line px-3 py-2.5 sm:flex-row sm:items-center">
          <div className="flex flex-1 flex-wrap items-center gap-2">
            <label htmlFor="app-name" className="sr-only">
              App name
            </label>
            <input
              id="app-name"
              value={name}
              maxLength={100}
              required
              placeholder="App name"
              aria-invalid={Boolean(fields.name)}
              onChange={(e) => setName(e.target.value)}
              className={cx(
                'h-8 w-40 rounded-lg border bg-surface-muted px-2.5 text-sm outline-none focus:border-accent focus:bg-surface',
                fields.name ? 'border-danger' : 'border-line',
              )}
            />
            <label htmlFor="app-workspace" className="sr-only">
              Workspace
            </label>
            <select
              id="app-workspace"
              value={workspaceId}
              onChange={(e) => setWorkspaceId(e.target.value)}
              className={cx('h-8 max-w-48 rounded-lg border border-line bg-surface-muted px-2 text-sm', FOCUS_RING)}
            >
              {editable.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                </option>
              ))}
            </select>
            <span id="app-prompt-help" className="text-[11px] text-fg-subtle">
              {len}/{PROMPT_MAX} · Next.js + React + TypeScript
            </span>
          </div>
          <Btn type="submit" variant="primary" size="lg" pending={pending} disabled={missing !== null} title={missing ?? 'Generate app'}>
            <Icon.Sparkles className="h-4 w-4" />
            {status?.mode === 'demo' && !selection ? 'Generate demo app' : 'Generate app'}
          </Btn>
        </div>
      </div>
      <ModelNote />
      {(fields.name || fields.prompt) && (
        <p role="alert" className="text-xs text-danger">
          {[fields.name && `Name: ${fields.name}`, fields.prompt && `Description: ${fields.prompt}`].filter(Boolean).join(' · ')}
        </p>
      )}
      {error && !fields.name && !fields.prompt && (
        <p role="alert" className="rounded-lg bg-danger-soft px-3 py-2 text-sm text-danger">
          {error}
        </p>
      )}
      <div className="flex flex-col gap-1.5">
        <p className="text-xs font-medium text-fg-subtle">Try an example</p>
        <div className="flex flex-wrap gap-2">
          {EXAMPLE_PROMPTS.map((ex) => (
            <button
              key={ex}
              type="button"
              onClick={() => setPrompt(ex)}
              className={cx(
                'max-w-full truncate rounded-full border border-line bg-surface px-3 py-1.5 text-xs text-fg-muted transition-colors hover:border-accent hover:bg-accent-soft hover:text-accent sm:max-w-xs',
                FOCUS_RING,
              )}
              title={ex}
            >
              {ex}
            </button>
          ))}
        </div>
      </div>
    </form>
  );
}

export function AppCard({ item, now = Date.now() }: { item: AppListItem; now?: number }) {
  const { project, latest } = item;
  const label = sourceLabel(latest);
  const active = isActive(latest.status);
  return (
    <li>
      <Link
        href={`/builder/${project.id}`}
        className={cx(
          'group flex h-full flex-col gap-3 rounded-card border border-line bg-surface p-4 shadow-card transition-[border-color,box-shadow,transform] duration-200 hover:border-line-strong hover:bg-surface-muted/40',
          FOCUS_RING,
        )}
      >
        <div className="flex items-start gap-3">
          <span aria-hidden className="flex h-9 w-9 shrink-0 items-center justify-center rounded-control bg-surface-muted text-sm font-semibold text-fg-muted">
            {project.name.slice(0, 1).toUpperCase()}
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate font-semibold text-fg group-hover:text-accent">{project.name}</p>
            <p className="text-xs text-fg-subtle">
              v{latest.version} · {timeAgo(latest.created_at, now)} · {project.role}
            </p>
          </div>
          <Icon.ChevronRight className="h-4 w-4 text-fg-subtle transition-transform group-hover:translate-x-0.5 group-hover:text-accent motion-reduce:group-hover:translate-x-0" />
        </div>
        <p className="line-clamp-2 text-sm text-fg-muted">{latest.prompt}</p>
        <div className="mt-auto flex flex-col gap-2">
          {active && <ProgressBar percent={typeof latest.progress === 'number' ? latest.progress : null} label={`Build progress of ${project.name}`} />}
          <div className="flex flex-wrap items-center gap-1.5">
            <BuildStatusPill status={latest.status} />
            {active && latest.stage && <span className="text-[11px] text-fg-subtle">{stageLabel(latest.stage)}</span>}
            {label && <Pill tone={latest.simulated ? 'amber' : 'indigo'}>{label}</Pill>}
            {project.status !== 'active' && <Pill>archived</Pill>}
          </div>
        </div>
      </Link>
    </li>
  );
}

export function AppCardSkeletons({ count = 3 }: { count?: number }) {
  return (
    <ul role="status" aria-label="Loading apps" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {Array.from({ length: count }, (_, i) => (
        <li key={i} className="flex flex-col gap-3 rounded-xl border border-line bg-surface p-4">
          <div className="flex items-center gap-3">
            <Skeleton className="h-9 w-9 rounded-lg" />
            <div className="flex flex-1 flex-col gap-1.5">
              <Skeleton className="h-3.5 w-1/2" />
              <Skeleton className="h-2.5 w-1/3" />
            </div>
          </div>
          <Skeleton className="h-3 w-full" />
          <Skeleton className="h-3 w-2/3" />
        </li>
      ))}
    </ul>
  );
}
