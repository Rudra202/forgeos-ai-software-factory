'use client';

/**
 * App Builder building blocks, now a thin layer over the shared design system (components/ui, components/tabs and
 * the tokens in app/globals.css). The exported names stay so the builder's files and tests keep working; nothing here
 * defines its own palette: neutrals for structure, the one accent for primary/selected/running, and success/warning/
 * danger only where they carry meaning.
 */

import type { ButtonHTMLAttributes, ReactNode } from 'react';

import { Tabs as SharedTabs } from '@/components/tabs';
import { Button, FOCUS_RING, IconButton, cx } from '@/components/ui';
import { Icon } from '@/features/appbuilder/icons';
import { statusLabel, type BuildStatus, type BuilderStatus } from '@/lib/appbuilder';

export { cx, FOCUS_RING };

/** A framed panel (used on the builder list and in dialogs; the workspace uses one connected workbench frame). */
export function Panel({ children, className, label }: { children: ReactNode; className?: string; label?: string }) {
  return (
    <section aria-label={label} className={cx('flex min-h-0 min-w-0 flex-col overflow-hidden rounded-card border border-line bg-surface shadow-card', className)}>
      {children}
    </section>
  );
}

export function PanelHeader({ title, icon, children }: { title: ReactNode; icon?: ReactNode; children?: ReactNode }) {
  return (
    <header className="flex min-h-10 shrink-0 items-center gap-2 border-b border-line px-3">
      {icon && <span className="text-fg-subtle">{icon}</span>}
      <h2 className="truncate text-xs font-semibold text-fg-muted">{title}</h2>
      <div className="ml-auto flex items-center gap-1">{children}</div>
    </header>
  );
}

type BtnVariant = 'primary' | 'secondary' | 'ghost' | 'danger';

/** The shared Button. `danger` here is the outlined destructive style (e.g. Cancel build), not a filled alarm. */
export function Btn({
  variant = 'secondary',
  size = 'md',
  className,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: BtnVariant; size?: 'sm' | 'md' | 'lg'; pending?: boolean }) {
  return (
    <Button
      type="button"
      {...props}
      variant={variant === 'danger' ? 'secondary' : variant}
      size={size === 'sm' ? 'sm' : 'md'}
      className={cx('shrink-0 whitespace-nowrap', size === 'lg' && 'px-4 py-2.5', variant === 'danger' && 'text-danger hover:bg-danger-soft', className)}
    />
  );
}

export function IconBtn({ label, children, className, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return (
    <IconButton label={label} {...props} className={cx('h-7 w-7', className)}>
      {children}
    </IconButton>
  );
}

const PILL = {
  neutral: 'bg-surface-muted text-fg-muted ring-line',
  indigo: 'bg-accent-soft text-accent-soft-fg ring-accent/20',
  green: 'bg-success-soft text-success ring-success/20',
  amber: 'bg-warning-soft text-warning ring-warning/25',
  red: 'bg-danger-soft text-danger ring-danger/20',
} as const;
export type PillTone = keyof typeof PILL;

export function Pill({ tone = 'neutral', children, className, title }: { tone?: PillTone; children: ReactNode; className?: string; title?: string }) {
  return (
    <span title={title} className={cx('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium whitespace-nowrap ring-1 ring-inset', PILL[tone], className)}>
      {children}
    </span>
  );
}

const DOT = { indigo: 'bg-accent', green: 'bg-success', amber: 'bg-warning', red: 'bg-danger', zinc: 'bg-fg-subtle' } as const;

/** A dot that pulses while something is in progress (static under reduced motion). */
export function LiveDot({ tone = 'indigo' }: { tone?: keyof typeof DOT }) {
  return (
    <span aria-hidden className="relative inline-flex h-2 w-2">
      {tone === 'indigo' && <span className={cx('absolute inset-0 rounded-full motion-safe:animate-fb-ping-soft', DOT[tone])} />}
      <span className={cx('relative inline-flex h-2 w-2 rounded-full', DOT[tone])} />
    </span>
  );
}

export function BuildStatusPill({ status }: { status: BuildStatus }) {
  const tone: PillTone = status === 'succeeded' ? 'green' : status === 'failed' ? 'red' : status === 'running' ? 'indigo' : 'neutral';
  const dot = status === 'succeeded' ? 'green' : status === 'failed' ? 'red' : status === 'running' ? 'indigo' : 'zinc';
  return (
    <Pill tone={tone}>
      <LiveDot tone={dot} />
      {statusLabel(status)}
    </Pill>
  );
}

/** AI vs DEMO, always explicit. AI is neutral (it is the normal case); demo is a warning (it is not AI). */
export function ModeBadge({ status }: { status: BuilderStatus }) {
  if (status.mode === 'ai') {
    return (
      <Pill tone="neutral" title={`Server default: ${status.provider}${status.model ? ` / ${status.model}` : ''}. Each request is a real model call to this provider.`}>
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
  const bar = DOT[tone];
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent ?? undefined}
      className="relative h-1.5 w-full overflow-hidden rounded-full bg-surface-muted"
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
  return <span aria-hidden className={cx('fb-skeleton block rounded-control motion-safe:animate-fb-shimmer', className)} />;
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
      {icon && <span className="rounded-full bg-surface-muted p-3 text-fg-subtle">{icon}</span>}
      <p className="text-sm font-medium text-fg">{title}</p>
      {children && <div className="max-w-sm text-sm text-fg-muted">{children}</div>}
    </div>
  );
}

export function InlineError({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="m-3 flex items-start gap-2 rounded-control border border-danger/30 bg-danger-soft px-3 py-2 text-sm text-danger">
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

/** The shared WAI-ARIA tabs (components/tabs) with the builder's `{key,label,icon,badge}` items. */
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
  return (
    <SharedTabs
      idBase={idPrefix}
      label={label}
      value={value}
      onChange={(id) => onChange(id as K)}
      className={cx('[scrollbar-width:none] [&::-webkit-scrollbar]:hidden', className)}
      items={tabs.map((t) => ({
        id: t.key,
        label: (
          <span className="inline-flex items-center gap-1.5 text-xs">
            {t.icon}
            {t.label}
          </span>
        ),
        badge: t.badge,
      }))}
    />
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
