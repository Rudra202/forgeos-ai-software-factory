'use client';

/** Agent activity: the stage timeline and the live event feed, both drawn only from API data. */

import { useEffect, useRef, useState } from 'react';

import { Icon } from '@/features/appbuilder/icons';
import { BuildStatusPill, cx, EmptyHint, InlineError, LiveDot, Pill, ProgressBar, SkeletonBlock } from '@/features/appbuilder/primitives';
import {
  buildDuration,
  formatTime,
  isActive,
  stageLabel,
  stageTimeline,
  type BuildEvent,
  type StageStep,
  type StepState,
  type VersionSummary,
} from '@/lib/appbuilder';

const STATE_TEXT: Record<StepState, string> = {
  pending: 'Pending',
  active: 'In progress',
  done: 'Done',
  skipped: 'Skipped',
  failed: 'Failed',
  stopped: 'Stopped',
  not_reviewed: 'Not reviewed',
};

function StepMarker({ state }: { state: StepState }) {
  const base = 'relative z-10 flex h-6 w-6 shrink-0 items-center justify-center rounded-full ring-4 ring-white transition-colors duration-300 dark:ring-zinc-900';
  if (state === 'done') {
    return (
      <span className={cx(base, 'bg-emerald-500 text-white motion-safe:animate-fb-fade-in')}>
        <Icon.Check className="h-3.5 w-3.5" />
      </span>
    );
  }
  if (state === 'active') {
    return (
      <span className={cx(base, 'bg-indigo-50 text-indigo-600 dark:bg-indigo-950')}>
        <span aria-hidden className="absolute inset-0 rounded-full bg-indigo-400/40 motion-safe:animate-fb-ping-soft" />
        <span aria-hidden className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-indigo-500 border-r-transparent motion-reduce:animate-none" />
      </span>
    );
  }
  if (state === 'failed') {
    return (
      <span className={cx(base, 'bg-red-500 text-white')}>
        <Icon.X className="h-3.5 w-3.5" />
      </span>
    );
  }
  if (state === 'not_reviewed') {
    return (
      <span className={cx(base, 'bg-amber-400 text-white dark:bg-amber-500')}>
        <Icon.Alert className="h-3 w-3" />
      </span>
    );
  }
  if (state === 'skipped' || state === 'stopped') {
    return (
      <span className={cx(base, 'border border-dashed border-zinc-300 bg-white text-zinc-400 dark:border-zinc-600 dark:bg-zinc-900')}>
        <Icon.Minus className="h-3 w-3" />
      </span>
    );
  }
  return <span className={cx(base, 'border border-zinc-200 bg-white dark:border-zinc-700 dark:bg-zinc-900')} />;
}

export function StageTimeline({ steps }: { steps: StageStep[] }) {
  return (
    <ol aria-label="Agent stages" className="relative flex flex-col">
      {steps.map((s, i) => {
        const last = i === steps.length - 1;
        return (
          <li key={s.key} className="relative flex gap-3 pb-3 last:pb-0" aria-current={s.state === 'active' ? 'step' : undefined}>
            {!last && (
              <span
                aria-hidden
                className={cx(
                  'absolute top-6 left-3 -ml-px h-[calc(100%-1.5rem)] w-0.5 transition-colors duration-500',
                  s.state === 'done' ? 'bg-emerald-400/70' : 'bg-zinc-200 dark:bg-zinc-700',
                )}
              />
            )}
            <StepMarker state={s.state} />
            <div className="min-w-0 flex-1 pt-0.5">
              <p className="flex flex-wrap items-baseline gap-x-2 text-sm">
                <span
                  className={cx(
                    'font-medium',
                    s.state === 'pending' || s.state === 'skipped' ? 'text-zinc-400 dark:text-zinc-500' : 'text-zinc-900 dark:text-zinc-100',
                    s.state === 'active' && 'text-indigo-700 dark:text-indigo-300',
                    s.state === 'failed' && 'text-red-700 dark:text-red-300',
                  )}
                >
                  {s.label}
                </span>
                <span className={cx('text-[11px]', s.state === 'not_reviewed' ? 'font-medium text-amber-600 dark:text-amber-400' : 'text-zinc-400')}>{STATE_TEXT[s.state]}</span>
                {(s.endedAt ?? s.startedAt) && (
                  <time dateTime={(s.endedAt ?? s.startedAt)!} className="ml-auto font-mono text-[11px] text-zinc-400">
                    {formatTime(s.endedAt ?? s.startedAt)}
                  </time>
                )}
              </p>
              {s.message && s.state !== 'pending' && (
                <p className="mt-0.5 line-clamp-2 text-xs text-zinc-500 dark:text-zinc-400">{s.message}</p>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

const KIND_GLYPH: Partial<Record<BuildEvent['kind'], (p: { className?: string }) => React.ReactElement>> = {
  stage_started: Icon.ChevronRight,
  stage_completed: Icon.Check,
  stage_skipped: Icon.Minus,
  stage_failed: Icon.XCircle,
  decision: Icon.Layers,
  file_written: Icon.File,
  finding: Icon.Shield,
  message: Icon.Info,
};

export function EventFeed({ events, live }: { events: BuildEvent[]; live: boolean }) {
  const listRef = useRef<HTMLOListElement>(null);
  const [stick, setStick] = useState(true);
  useEffect(() => {
    const el = listRef.current;
    if (el && stick && live) el.scrollTop = el.scrollHeight;
  }, [events.length, stick, live]);
  if (events.length === 0) {
    return <p className="px-1 py-3 text-xs text-zinc-500">{live ? 'Waiting for the first activity from the agent…' : 'No activity was recorded for this version.'}</p>;
  }
  return (
    <ol
      ref={listRef}
      aria-label="Agent activity log"
      aria-live={live ? 'polite' : undefined}
      aria-relevant="additions"
      onScroll={(e) => {
        const el = e.currentTarget;
        setStick(el.scrollHeight - el.scrollTop - el.clientHeight < 24);
      }}
      className="flex max-h-72 flex-col gap-0.5 overflow-y-auto pr-1"
    >
      {events.map((e) => {
        const Glyph = KIND_GLYPH[e.kind] ?? Icon.Info;
        const path = typeof e.data?.path === 'string' ? e.data.path : null;
        return (
          <li
            key={e.seq}
            className={cx(
              'flex items-start gap-2 rounded-md px-1.5 py-1 text-xs motion-safe:animate-fb-slide-up',
              e.level === 'error' && 'bg-red-50 text-red-800 dark:bg-red-950/50 dark:text-red-200',
              e.level === 'warning' && 'bg-amber-50 text-amber-900 dark:bg-amber-950/40 dark:text-amber-200',
              e.level === 'info' && 'text-zinc-700 dark:text-zinc-300',
            )}
          >
            <Glyph className="mt-0.5 h-3.5 w-3.5 shrink-0 opacity-70" />
            <span className="min-w-0 flex-1 break-words">
              <span className="mr-1 text-[10px] font-semibold tracking-wide text-zinc-400 uppercase">{stageLabel(e.stage) || e.stage}</span>
              {e.message}
              {path && <span className="ml-1 font-mono text-[11px] text-zinc-500">{path}</span>}
              {e.simulated && <span className="ml-1 rounded bg-amber-100 px-1 text-[10px] font-semibold text-amber-800 dark:bg-amber-900/60 dark:text-amber-200">DEMO</span>}
            </span>
            <time dateTime={e.created_at} className="shrink-0 font-mono text-[10px] text-zinc-400">
              {formatTime(e.created_at)}
            </time>
          </li>
        );
      })}
    </ol>
  );
}

/** The whole agent panel for one version: header, progress, stages and log. */
export function AgentActivity({
  version,
  events,
  loading,
  error,
  now,
}: {
  version: VersionSummary | null;
  events: BuildEvent[];
  loading: boolean;
  error: string | null;
  now: number;
}) {
  if (!version) {
    return (
      <EmptyHint icon={<Icon.Activity className="h-5 w-5" />} title="No builds yet">
        Agent activity appears here once a build starts.
      </EmptyHint>
    );
  }
  const tl = stageTimeline(version, events);
  const active = isActive(version.status);
  const duration = buildDuration(version, now);
  return (
    <div className="flex flex-col gap-4 p-3">
      <div className="flex flex-col gap-2 rounded-lg border border-zinc-200/80 bg-zinc-50/60 p-3 dark:border-zinc-800 dark:bg-zinc-950/40">
        <div className="flex flex-wrap items-center gap-2">
          {active && <LiveDot />}
          <p className="text-sm font-semibold text-zinc-900 dark:text-zinc-100" aria-live="polite">
            {tl.headline}
          </p>
          <span className="ml-auto flex items-center gap-1.5">
            <Pill>v{version.version}</Pill>
            <BuildStatusPill status={version.status} />
          </span>
        </div>
        <ProgressBar
          percent={tl.percent}
          label={`Build progress for version ${version.version}`}
          tone={version.status === 'failed' ? 'red' : version.status === 'cancelled' ? 'zinc' : version.status === 'succeeded' ? 'green' : 'indigo'}
        />
        <p className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-zinc-500">
          {tl.percent !== null && <span>{tl.percent}%</span>}
          {duration && (
            <span className="inline-flex items-center gap-1">
              <Icon.Clock className="h-3 w-3" />
              {active ? `${duration} elapsed` : `took ${duration}`}
            </span>
          )}
          {typeof version.model_calls === 'number' && (
            <span>
              {version.model_calls} model call{version.model_calls === 1 ? '' : 's'}
            </span>
          )}
          {version.simulated && <span className="font-medium text-amber-700 dark:text-amber-400">Demo template, not AI</span>}
        </p>
        {version.status === 'failed' && version.error && (
          <p role="alert" className="rounded-md bg-red-50 px-2 py-1.5 text-xs text-red-800 dark:bg-red-950/60 dark:text-red-200">
            {version.error}
          </p>
        )}
      </div>

      {error && <InlineError message={error} />}

      <div>
        <h3 className="mb-2 text-[11px] font-semibold tracking-wide text-zinc-500 uppercase">Stages</h3>
        {loading && events.length === 0 ? (
          <SkeletonBlock lines={5} label="Loading agent stages" />
        ) : (
          <>
            <StageTimeline steps={tl.steps} />
            {!tl.recorded && !active && (
              <p className="mt-2 text-xs text-zinc-500">Stage details were not recorded for this version.</p>
            )}
          </>
        )}
      </div>

      <div>
        <h3 className="mb-2 text-[11px] font-semibold tracking-wide text-zinc-500 uppercase">Activity log</h3>
        {loading && events.length === 0 ? <SkeletonBlock lines={3} label="Loading activity" /> : <EventFeed events={events} live={active} />}
      </div>
    </div>
  );
}
