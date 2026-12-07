'use client';

/** Visual building blocks of the builder workspace. Presentational only. */

import { useRef, type ButtonHTMLAttributes, type KeyboardEvent, type ReactNode } from 'react';

import { Icon } from '@/features/appbuilder/icons';
import { statusLabel, type BuildStatus, type BuilderStatus } from '@/lib/appbuilder';

export function cx(...classes: (string | false | null | undefined)[]): string {
  return classes.filter(Boolean).join(' ');
}

export const FOCUS_RING = 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-1 dark:focus-visible:ring-offset-zinc-900';

export function Panel({ children, className, label }: { children: ReactNode; className?: string; label?: string }) {
  return (
    <section
      aria-label={label}
      className={cx(
        'flex min-h-0 min-w-0 flex-col overflow-hidden rounded-xl border border-zinc-200/80 bg-white shadow-sm shadow-zinc-900/[0.03] dark:border-zinc-800 dark:bg-zinc-900/70 dark:shadow-none',
        className,
      )}
    >
      {children}
    </section>
  );
}

export function PanelHeader({ title, icon, children }: { title: ReactNode; icon?: ReactNode; children?: ReactNode }) {
  return (
    <header className="flex min-h-11 shrink-0 items-center gap-2 border-b border-zinc-200/80 px-3 dark:border-zinc-800">
      {icon && <span className="text-zinc-400">{icon}</span>}
      <h2 className="truncate text-xs font-semibold tracking-wide text-zinc-500 uppercase dark:text-zinc-400">{title}</h2>
      <div className="ml-auto flex items-center gap-1">{children}</div>
    </header>
  );
}

type BtnVariant = 'primary' | 'secondary' | 'ghost' | 'danger';
const BTN: Record<BtnVariant, string> = {
  primary:
    'bg-indigo-600 text-white shadow-sm shadow-indigo-600/20 hover:bg-indigo-500 active:bg-indigo-700 disabled:bg-indigo-300 disabled:shadow-none dark:disabled:bg-indigo-900 dark:disabled:text-indigo-300',
  secondary:
    'border border-zinc-200 bg-white text-zinc-800 shadow-sm hover:border-zinc-300 hover:bg-zinc-50 active:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800',
  ghost: 'text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 active:bg-zinc-200 disabled:opacity-40 dark:text-zinc-300 dark:hover:bg-zinc-800 dark:hover:text-zinc-100',
  danger:
    'border border-red-200 bg-white text-red-700 hover:bg-red-50 active:bg-red-100 disabled:opacity-50 dark:border-red-900 dark:bg-zinc-900 dark:text-red-300 dark:hover:bg-red-950',
};

export function Btn({
  variant = 'secondary',
  size = 'md',
  pending,
  className,
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: BtnVariant; size?: 'sm' | 'md' | 'lg'; pending?: boolean }) {
  return (
    <button
      type="button"
      {...props}
      disabled={props.disabled || pending}
      aria-busy={pending || undefined}
      className={cx(
        'inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg font-medium whitespace-nowrap transition-[background-color,border-color,color,transform,box-shadow] duration-150 motion-safe:active:scale-[0.97] disabled:cursor-not-allowed motion-safe:disabled:active:scale-100',
        size === 'sm' ? 'h-7 px-2 text-xs' : size === 'lg' ? 'h-10 px-4 text-sm' : 'h-8 px-3 text-sm',
        BTN[variant],
        FOCUS_RING,
        className,
      )}
    >
      {pending && <span aria-hidden className="inline-block h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-r-transparent motion-reduce:animate-none" />}
      {children}
    </button>
  );
}

/** Icon-only button with an accessible name and a native tooltip. */
export function IconBtn({ label, children, className, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      {...props}
      className={cx(
        'inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-zinc-500 transition-colors hover:bg-zinc-100 hover:text-zinc-900 active:bg-zinc-200 disabled:cursor-not-allowed disabled:opacity-40 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100',
        FOCUS_RING,
        className,
      )}
    >
      {children}
    </button>
  );
}

const PILL = {
  neutral: 'bg-zinc-100 text-zinc-700 ring-zinc-200 dark:bg-zinc-800 dark:text-zinc-300 dark:ring-zinc-700',
  indigo: 'bg-indigo-50 text-indigo-700 ring-indigo-200 dark:bg-indigo-950/60 dark:text-indigo-300 dark:ring-indigo-900',
  green: 'bg-emerald-50 text-emerald-700 ring-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:ring-emerald-900',
  amber: 'bg-amber-50 text-amber-800 ring-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:ring-amber-900',
  red: 'bg-red-50 text-red-700 ring-red-200 dark:bg-red-950/60 dark:text-red-300 dark:ring-red-900',
} as const;
export type PillTone = keyof typeof PILL;

export function Pill({ tone = 'neutral', children, className, title }: { tone?: PillTone; children: ReactNode; className?: string; title?: string }) {
  return (
    <span title={title} className={cx('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset whitespace-nowrap', PILL[tone], className)}>
      {children}
    </span>
  );
}

/** A dot that pulses while something is in progress (static under reduced motion). */
export function LiveDot({ tone = 'indigo' }: { tone?: 'indigo' | 'green' | 'amber' | 'red' | 'zinc' }) {
  const c = { indigo: 'bg-indigo-500', green: 'bg-emerald-500', amber: 'bg-amber-500', red: 'bg-red-500', zinc: 'bg-zinc-400' }[tone];
  return (
    <span aria-hidden className="relative inline-flex h-2 w-2">
      {tone === 'indigo' && <span className={cx('absolute inset-0 rounded-full motion-safe:animate-fb-ping-soft', c)} />}
      <span className={cx('relative inline-flex h-2 w-2 rounded-full', c)} />
    </span>
  );
}

export function BuildStatusPill({ status }: { status: BuildStatus }) {
  const tone: PillTone = status === 'succeeded' ? 'green' : status === 'failed' ? 'red' : status === 'cancelled' ? 'neutral' : status === 'running' ? 'indigo' : 'amber';
  const dot = status === 'succeeded' ? 'green' : status === 'failed' ? 'red' : status === 'cancelled' ? 'zinc' : status === 'running' ? 'indigo' : 'amber';
  return (
    <Pill tone={tone}>
      <LiveDot tone={dot} />
      {statusLabel(status)}
    </Pill>
  );
}

/** AI vs DEMO, always explicit. */
export function ModeBadge({ status }: { status: BuilderStatus }) {
  if (status.mode === 'ai') {
    return (
      <Pill tone="indigo" title={`Generated by ${status.provider}${status.model ? ` / ${status.model}` : ''}. Each request is a real, billed model call.`}>
        <Icon.Sparkles className="h-3 w-3" /> AI · {status.provider}
        {status.model ? ` / ${status.model}` : ''}
      </Pill>
    );
  }
  return (
    <Pill tone="amber" title={status.configuration_message ?? 'No AI provider is configured.'}>
      DEMO · not AI
    </Pill>
  );
}

/** Determinate when the API reports progress; indeterminate (animated) otherwise. */
export function ProgressBar({ percent, label, tone = 'indigo' }: { percent: number | null; label: string; tone?: 'indigo' | 'green' | 'red' | 'zinc' }) {
  const bar = { indigo: 'bg-indigo-500', green: 'bg-emerald-500', red: 'bg-red-500', zinc: 'bg-zinc-400' }[tone];
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent ?? undefined}
      className="relative h-1.5 w-full overflow-hidden rounded-full bg-zinc-100 dark:bg-zinc-800"
    >
      {percent === null ? (
        <span className={cx('absolute inset-y-0 left-0 w-2/5 rounded-full motion-safe:animate-fb-indeterminate motion-reduce:w-full motion-reduce:opacity-40', bar)} />
      ) : (
        <span className={cx('absolute inset-y-0 left-0 rounded-full transition-[width] duration-500 ease-out', bar)} style={{ width: `${percent}%` }} />
      )}
    </div>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <span aria-hidden className={cx('fb-skeleton block rounded-md motion-safe:animate-fb-shimmer', className)} />;
}

/** Loading placeholder announcing itself once. */
export function SkeletonBlock({ lines = 6, label = 'Loading' }: { lines?: number; label?: string }) {
  return (
    <div role="status" aria-label={label} className="flex flex-col gap-2 p-3">
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton key={i} className={cx('h-3', ['w-3/4', 'w-1/2', 'w-5/6', 'w-2/3', 'w-1/3', 'w-4/5'][i % 6])} />
      ))}
    </div>
  );
}

export function EmptyHint({ icon, title, children }: { icon?: ReactNode; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 py-10 text-center motion-safe:animate-fb-fade-in">
      {icon && <span className="rounded-full bg-zinc-100 p-3 text-zinc-400 dark:bg-zinc-800">{icon}</span>}
      <p className="text-sm font-medium text-zinc-800 dark:text-zinc-200">{title}</p>
      {children && <div className="max-w-sm text-sm text-zinc-500 dark:text-zinc-400">{children}</div>}
    </div>
  );
}

export function InlineError({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="m-3 flex items-start gap-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/60 dark:text-red-200">
      <Icon.XCircle className="mt-0.5 h-4 w-4 shrink-0" />
      <span className="flex-1 break-words">{message}</span>
      {onRetry && (
        <Btn size="sm" variant="ghost" onClick={onRetry}>
          Retry
        </Btn>
      )}
    </div>
  );
}

export interface TabDef<K extends string> {
  key: K;
  label: string;
  icon?: ReactNode;
  badge?: ReactNode;
}

/** WAI-ARIA tabs: arrow keys move between tabs; panels are labelled by their tab. */
export function Tabs<K extends string>({
  tabs,
  value,
  onChange,
  idPrefix,
  label,
  className,
}: {
  tabs: TabDef<K>[];
  value: K;
  onChange: (k: K) => void;
  idPrefix: string;
  label: string;
  className?: string;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const onKey = (e: KeyboardEvent, i: number) => {
    let n = -1;
    if (e.key === 'ArrowRight') n = (i + 1) % tabs.length;
    else if (e.key === 'ArrowLeft') n = (i - 1 + tabs.length) % tabs.length;
    else if (e.key === 'Home') n = 0;
    else if (e.key === 'End') n = tabs.length - 1;
    if (n < 0) return;
    e.preventDefault();
    onChange(tabs[n]!.key);
    refs.current[n]?.focus();
  };
  return (
    <div role="tablist" aria-label={label} className={cx('flex min-w-0 items-center gap-0.5 overflow-x-auto', className)}>
      {tabs.map((t, i) => {
        const selected = t.key === value;
        return (
          <button
            key={t.key}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="tab"
            id={`${idPrefix}-tab-${t.key}`}
            aria-selected={selected}
            aria-controls={`${idPrefix}-panel-${t.key}`}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(t.key)}
            onKeyDown={(e) => onKey(e, i)}
            className={cx(
              'relative inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium transition-colors',
              FOCUS_RING,
              selected
                ? 'bg-zinc-100 text-zinc-900 dark:bg-zinc-800 dark:text-zinc-100'
                : 'text-zinc-500 hover:bg-zinc-50 hover:text-zinc-800 dark:text-zinc-400 dark:hover:bg-zinc-800/60 dark:hover:text-zinc-200',
            )}
          >
            {t.icon}
            {t.label}
            {t.badge}
          </button>
        );
      })}
    </div>
  );
}

export function TabPanel({ idPrefix, tab, active, children, className }: { idPrefix: string; tab: string; active: boolean; children: ReactNode; className?: string }) {
  if (!active) return null;
  return (
    <div
      role="tabpanel"
      id={`${idPrefix}-panel-${tab}`}
      aria-labelledby={`${idPrefix}-tab-${tab}`}
      className={cx('flex min-h-0 flex-1 flex-col motion-safe:animate-fb-fade-in', className)}
    >
      {children}
    </div>
  );
}
