'use client';

/** /builder landing: the prompt-first create form and the app cards. */

import Link from 'next/link';
import { useState } from 'react';

import { appBuilderApi } from '@/features/appbuilder/api';
import { Icon } from '@/features/appbuilder/icons';
import { BuildStatusPill, Btn, cx, FOCUS_RING, Pill, ProgressBar, Skeleton } from '@/features/appbuilder/primitives';
import { useMutation } from '@/hooks/useApiData';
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
  const [error, setError] = useState<string>();
  const [fields, setFields] = useState<Record<string, string>>({});
  const { pending, run } = useMutation();
  if (editable.length === 0) {
    return (
      <p className="rounded-xl border border-dashed border-zinc-300 px-4 py-6 text-center text-sm text-zinc-500 dark:border-zinc-700">
        You need the editor role in a workspace to create apps. You can still open apps shared with you below.
      </p>
    );
  }
  const len = prompt.trim().length;
  const missing = !workspaceId ? 'Choose a workspace.' : !name.trim() ? 'Name your app.' : len < PROMPT_MIN ? `Describe your app (at least ${PROMPT_MIN} characters).` : null;
  const submit = async () => {
    if (missing || pending) return;
    setError(undefined);
    setFields({});
    const res = await run(() => appBuilderApi.create({ workspace_id: workspaceId, name: name.trim(), prompt: prompt.trim() }));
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
          'rounded-2xl border bg-white shadow-lg shadow-indigo-950/[0.04] transition-[border-color,box-shadow] focus-within:border-indigo-400 focus-within:ring-4 focus-within:ring-indigo-500/10 dark:bg-zinc-900 dark:shadow-black/20',
          fields.prompt ? 'border-red-400' : 'border-zinc-200 dark:border-zinc-700',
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
          className="block w-full resize-y rounded-t-2xl bg-transparent px-4 pt-4 text-[15px] leading-relaxed text-zinc-900 outline-none placeholder:text-zinc-400 dark:text-zinc-100"
        />
        <div className="flex flex-col gap-2 border-t border-zinc-100 px-3 py-2.5 sm:flex-row sm:items-center dark:border-zinc-800">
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
                'h-8 w-40 rounded-lg border bg-zinc-50 px-2.5 text-sm outline-none focus:border-indigo-400 focus:bg-white dark:bg-zinc-950 dark:focus:bg-zinc-900',
                fields.name ? 'border-red-400' : 'border-zinc-200 dark:border-zinc-700',
              )}
            />
            <label htmlFor="app-workspace" className="sr-only">
              Workspace
            </label>
            <select
              id="app-workspace"
              value={workspaceId}
              onChange={(e) => setWorkspaceId(e.target.value)}
              className={cx('h-8 max-w-48 rounded-lg border border-zinc-200 bg-zinc-50 px-2 text-sm dark:border-zinc-700 dark:bg-zinc-950', FOCUS_RING)}
            >
              {editable.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                </option>
              ))}
            </select>
            <span id="app-prompt-help" className="text-[11px] text-zinc-400">
              {len}/{PROMPT_MAX} · Next.js + React + TypeScript
            </span>
          </div>
          <Btn type="submit" variant="primary" size="lg" pending={pending} disabled={missing !== null} title={missing ?? 'Generate app'}>
            <Icon.Sparkles className="h-4 w-4" />
            {status?.mode === 'demo' ? 'Generate demo app' : 'Generate app'}
          </Btn>
        </div>
      </div>
      {(fields.name || fields.prompt) && (
        <p role="alert" className="text-xs text-red-600 dark:text-red-400">
          {[fields.name && `Name: ${fields.name}`, fields.prompt && `Description: ${fields.prompt}`].filter(Boolean).join(' · ')}
        </p>
      )}
      {error && !fields.name && !fields.prompt && (
        <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950/60 dark:text-red-300">
          {error}
        </p>
      )}
      <div className="flex flex-col gap-1.5">
        <p className="text-xs font-medium text-zinc-500">Try an example</p>
        <div className="flex flex-wrap gap-2">
          {EXAMPLE_PROMPTS.map((ex) => (
            <button
              key={ex}
              type="button"
              onClick={() => setPrompt(ex)}
              className={cx(
                'max-w-full truncate rounded-full border border-zinc-200 bg-white/70 px-3 py-1.5 text-xs text-zinc-600 transition-colors hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-700 sm:max-w-xs dark:border-zinc-700 dark:bg-zinc-900/70 dark:text-zinc-400 dark:hover:border-indigo-800 dark:hover:bg-indigo-950/50 dark:hover:text-indigo-300',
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
          'group flex h-full flex-col gap-3 rounded-xl border border-zinc-200/80 bg-white p-4 shadow-sm transition-[border-color,box-shadow,transform] duration-200 hover:-translate-y-0.5 hover:border-indigo-300 hover:shadow-md motion-reduce:hover:translate-y-0 dark:border-zinc-800 dark:bg-zinc-900 dark:hover:border-indigo-800',
          FOCUS_RING,
        )}
      >
        <div className="flex items-start gap-3">
          <span aria-hidden className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-violet-500 text-sm font-semibold text-white">
            {project.name.slice(0, 1).toUpperCase()}
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate font-semibold text-zinc-900 group-hover:text-indigo-700 dark:text-zinc-100 dark:group-hover:text-indigo-300">{project.name}</p>
            <p className="text-xs text-zinc-500">
              v{latest.version} · {timeAgo(latest.created_at, now)} · {project.role}
            </p>
          </div>
          <Icon.ChevronRight className="h-4 w-4 text-zinc-300 transition-transform group-hover:translate-x-0.5 group-hover:text-indigo-500 motion-reduce:group-hover:translate-x-0" />
        </div>
        <p className="line-clamp-2 text-sm text-zinc-600 dark:text-zinc-400">{latest.prompt}</p>
        <div className="mt-auto flex flex-col gap-2">
          {active && <ProgressBar percent={typeof latest.progress === 'number' ? latest.progress : null} label={`Build progress of ${project.name}`} />}
          <div className="flex flex-wrap items-center gap-1.5">
            <BuildStatusPill status={latest.status} />
            {active && latest.stage && <span className="text-[11px] text-zinc-500">{stageLabel(latest.stage)}</span>}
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
        <li key={i} className="flex flex-col gap-3 rounded-xl border border-zinc-200/80 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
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
