/** Small presentational primitives. No data fetching or business rules here. */

import Link from 'next/link';
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode, TextareaHTMLAttributes } from 'react';

function cx(...classes: (string | false | null | undefined)[]): string {
  return classes.filter(Boolean).join(' ');
}

type Variant = 'primary' | 'secondary' | 'danger' | 'ghost';

const VARIANTS: Record<Variant, string> = {
  primary: 'bg-indigo-600 text-white hover:bg-indigo-500 disabled:bg-indigo-400',
  secondary:
    'border border-zinc-300 bg-white text-zinc-800 hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50 disabled:hover:bg-white dark:disabled:hover:bg-zinc-900',
  danger: 'bg-red-600 text-white hover:bg-red-500 disabled:bg-red-400',
  ghost: 'text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800 disabled:opacity-50 disabled:hover:bg-transparent',
};

export function Button({
  variant = 'primary',
  pending,
  className,
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; pending?: boolean }) {
  return (
    <button
      {...props}
      disabled={props.disabled || pending}
      aria-busy={pending || undefined}
      className={cx(
        'inline-flex items-center justify-center gap-2 rounded-md px-3 py-2 text-sm font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 disabled:cursor-not-allowed',
        VARIANTS[variant],
        className,
      )}
    >
      {/* Decorative: the busy state is aria-busy, so the button's accessible name stays its label. */}
      {pending && <Spinner className="h-3.5 w-3.5" decorative />}
      {children}
    </button>
  );
}

export function Field({
  label,
  error,
  hint,
  id,
  ...props
}: InputHTMLAttributes<HTMLInputElement> & { label: string; error?: string; hint?: string; id: string }) {
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-medium text-zinc-700 dark:text-zinc-300">
        {label}
      </label>
      <input
        id={id}
        {...props}
        aria-invalid={Boolean(error)}
        aria-describedby={error ? `${id}-error` : undefined}
        className={cx(
          'rounded-md border bg-white px-3 py-2 text-sm text-zinc-900 shadow-sm outline-none focus:ring-2 focus:ring-indigo-500 dark:bg-zinc-900 dark:text-zinc-100',
          error ? 'border-red-500' : 'border-zinc-300 dark:border-zinc-700',
        )}
      />
      {error ? (
        <p id={`${id}-error`} className="text-xs text-red-600 dark:text-red-400">
          {error}
        </p>
      ) : (
        hint && <p className="text-xs text-zinc-500">{hint}</p>
      )}
    </div>
  );
}

export function TextArea({
  label,
  error,
  id,
  ...props
}: TextareaHTMLAttributes<HTMLTextAreaElement> & { label: string; error?: string; id: string }) {
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-medium text-zinc-700 dark:text-zinc-300">
        {label}
      </label>
      <textarea
        id={id}
        rows={3}
        {...props}
        aria-invalid={Boolean(error)}
        aria-describedby={error ? [props['aria-describedby'], `${id}-error`].filter(Boolean).join(' ') : props['aria-describedby']}
        className={cx(
          'rounded-md border bg-white px-3 py-2 text-sm text-zinc-900 shadow-sm outline-none focus:ring-2 focus:ring-indigo-500 dark:bg-zinc-900 dark:text-zinc-100',
          error ? 'border-red-500' : 'border-zinc-300 dark:border-zinc-700',
        )}
      />
      {error && (
        <p id={`${id}-error`} role="alert" className="text-xs text-red-600 dark:text-red-400">
          {error}
        </p>
      )}
    </div>
  );
}

export function Card({ title, actions, children, className }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cx('rounded-lg border border-zinc-200 bg-white p-5 shadow-sm dark:border-zinc-800 dark:bg-zinc-900', className)}>
      {(title || actions) && (
        <header className="mb-4 flex flex-wrap items-center justify-between gap-2">
          {title && <h2 className="text-base font-semibold">{title}</h2>}
          {actions}
        </header>
      )}
      {children}
    </section>
  );
}

const BADGE_TONES = {
  neutral: 'bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300',
  indigo: 'bg-indigo-100 text-indigo-800 dark:bg-indigo-950 dark:text-indigo-300',
  green: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300',
  amber: 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300',
  red: 'bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300',
} as const;

export function Badge({ tone = 'neutral', children }: { tone?: keyof typeof BADGE_TONES; children: ReactNode }) {
  return <span className={cx('inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium', BADGE_TONES[tone])}>{children}</span>;
}

export function Spinner({ className = 'h-5 w-5', decorative = false }: { className?: string; decorative?: boolean }) {
  if (decorative) {
    return <span aria-hidden className={cx('inline-block animate-spin rounded-full border-2 border-current border-r-transparent', className)} />;
  }
  return (
    <span
      role="status"
      aria-label="Loading"
      className={cx('inline-block animate-spin rounded-full border-2 border-current border-r-transparent', className)}
    />
  );
}

export function LoadingState({ label = 'Loading…' }: { label?: string }) {
  return (
    <div className="flex items-center gap-3 py-8 text-sm text-zinc-500">
      <Spinner /> {label}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-md border border-dashed border-zinc-300 px-4 py-8 text-center dark:border-zinc-700">
      <p className="text-sm font-medium">{title}</p>
      {children && <div className="mt-1 text-sm text-zinc-500">{children}</div>}
    </div>
  );
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
      <span>{message}</span>
      {onRetry && (
        <Button variant="secondary" onClick={onRetry}>
          Retry
        </Button>
      )}
    </div>
  );
}

export function FormError({ message }: { message?: string }) {
  if (!message) return null;
  return (
    <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950 dark:text-red-300">
      {message}
    </p>
  );
}

export function Breadcrumbs({ items }: { items: { label: string; href?: string }[] }) {
  return (
    <nav aria-label="Breadcrumb" className="mb-4 flex flex-wrap items-center gap-1 text-sm text-zinc-500">
      {items.map((item, i) => (
        <span key={i} className="flex items-center gap-1">
          {i > 0 && <span aria-hidden>/</span>}
          {item.href ? (
            <Link href={item.href} className="hover:text-zinc-900 hover:underline dark:hover:text-zinc-100">
              {item.label}
            </Link>
          ) : (
            <span className="text-zinc-800 dark:text-zinc-200">{item.label}</span>
          )}
        </span>
      ))}
    </nav>
  );
}

export function RoleBadge({ role }: { role: string }) {
  return <Badge tone={role === 'owner' ? 'indigo' : role === 'editor' ? 'green' : 'neutral'}>{role}</Badge>;
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

// ---- Shared primitives (UI sprint §3). Additive: the components above are unchanged. ----------------------------

/**
 * A machine identifier (agent_key, workflow_key, UUID): monospace, truncated with the full value in `title`.
 * `wrap` breaks it anywhere instead (detail views), so long keys never overflow their container.
 */
export function Identifier({ value, className, wrap = false }: { value: string; className?: string; wrap?: boolean }) {
  return (
    <span
      title={value}
      className={cx(
        'min-w-0 font-mono text-xs text-zinc-600 dark:text-zinc-400',
        wrap ? 'break-all' : 'block truncate',
        className,
      )}
    >
      {value}
    </span>
  );
}

/** Loading placeholder block (decorative; wrap a group in an element with role="status" and a label). */
export function Skeleton({ className }: { className?: string }) {
  return <span aria-hidden className={cx('block rounded bg-zinc-200/70 motion-safe:animate-pulse dark:bg-zinc-800', className ?? 'h-4 w-full')} />;
}

export type StatusTone = 'neutral' | 'accent' | 'success' | 'running' | 'warning' | 'danger';

const STATUS_TONES: Record<StatusTone, { pill: string; dot: string }> = {
  neutral: { pill: 'bg-zinc-100 text-zinc-700 ring-zinc-200 dark:bg-zinc-800 dark:text-zinc-300 dark:ring-zinc-700', dot: 'bg-zinc-400' },
  accent: { pill: 'bg-indigo-50 text-indigo-700 ring-indigo-200 dark:bg-indigo-950 dark:text-indigo-300 dark:ring-indigo-900', dot: 'bg-indigo-500' },
  success: { pill: 'bg-emerald-50 text-emerald-700 ring-emerald-200 dark:bg-emerald-950 dark:text-emerald-300 dark:ring-emerald-900', dot: 'bg-emerald-500' },
  running: { pill: 'bg-sky-50 text-sky-700 ring-sky-200 dark:bg-sky-950 dark:text-sky-300 dark:ring-sky-900', dot: 'bg-sky-500' },
  warning: { pill: 'bg-amber-50 text-amber-800 ring-amber-200 dark:bg-amber-950 dark:text-amber-300 dark:ring-amber-900', dot: 'bg-amber-500' },
  danger: { pill: 'bg-red-50 text-red-700 ring-red-200 dark:bg-red-950 dark:text-red-300 dark:ring-red-900', dot: 'bg-red-500' },
};

/** A status label with a coloured dot. Colour is never the only signal: the text says the status. */
export function StatusPill({ tone, children, className }: { tone: StatusTone; children: ReactNode; className?: string }) {
  const t = STATUS_TONES[tone] ?? STATUS_TONES.neutral;
  return (
    <span className={cx('inline-flex max-w-full shrink-0 items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset', t.pill, className)}>
      <span aria-hidden className={cx('h-1.5 w-1.5 shrink-0 rounded-full', t.dot, tone === 'running' && 'motion-safe:animate-pulse')} />
      <span className="min-w-0 truncate">{children}</span>
    </span>
  );
}

/** Page title block: one h1, optional description and actions (actions wrap below on small screens). */
export function PageHeader({ title, description, actions }: { title: ReactNode; description?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0">
        <h1 className="text-xl font-semibold tracking-tight break-words">{title}</h1>
        {description && <p className="mt-1 text-sm break-words text-zinc-500 dark:text-zinc-400">{description}</p>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}

/** Section heading (h2) with an optional count and actions. */
export function SectionHeader({ title, count, actions, id }: { title: ReactNode; count?: number; actions?: ReactNode; id?: string }) {
  return (
    <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
      <h2 id={id} className="min-w-0 text-sm font-semibold break-words">
        {title}
        {count !== undefined && <span className="ml-1.5 font-normal text-zinc-500">{count}</span>}
      </h2>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

/** Data that does not exist (or is not tracked) — says so explicitly instead of looking empty or idle. */
export function Unavailable({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex items-start gap-2 rounded-md border border-dashed border-zinc-300 px-3 py-3 text-sm dark:border-zinc-700">
      <svg aria-hidden viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={1.5} className="mt-0.5 h-4 w-4 shrink-0 text-zinc-400">
        <circle cx="8" cy="8" r="6.25" />
        <path d="M8 7.25v4M8 5h.01" strokeLinecap="round" />
      </svg>
      <div className="min-w-0">
        <p className="font-medium text-zinc-700 dark:text-zinc-300">{title}</p>
        {children && <div className="mt-0.5 break-words text-zinc-500 dark:text-zinc-400">{children}</div>}
      </div>
    </div>
  );
}

/** Label/value pairs as a description list; values wrap. */
export function KeyValue({ items, className }: { items: { label: ReactNode; value: ReactNode }[]; className?: string }) {
  return (
    <dl className={cx('grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm', className)}>
      {items.map((item, i) => (
        <div key={i} className="contents">
          <dt className="min-w-0 text-zinc-500 dark:text-zinc-400">{item.label}</dt>
          <dd className="min-w-0 break-words text-zinc-900 dark:text-zinc-100">{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}
