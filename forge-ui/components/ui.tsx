/**
 * Small presentational primitives on the ForgeOS design tokens (app/globals.css). No data fetching or business rules.
 * Colour policy: neutrals + ONE accent; success/warning/danger only where they carry meaning. Use these primitives
 * (or the semantic utilities: bg-surface, text-fg-muted, border-line, bg-accent, ...) instead of raw hues.
 */

import Link from 'next/link';
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode, TextareaHTMLAttributes } from 'react';

export function cx(...classes: (string | false | null | undefined)[]): string {
  return classes.filter(Boolean).join(' ');
}

/** The one focus treatment: visible only for keyboard focus, accent-coloured, offset from the control. */
export const FOCUS_RING =
  'focus:outline-none focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-offset-1 focus-visible:ring-offset-surface';

type Variant = 'primary' | 'secondary' | 'danger' | 'ghost';
type Size = 'sm' | 'md';

const VARIANTS: Record<Variant, string> = {
  primary: 'bg-accent text-accent-fg hover:bg-accent-hover disabled:opacity-60 disabled:hover:bg-accent',
  secondary:
    'border border-line-strong bg-surface text-fg hover:bg-surface-muted disabled:opacity-50 disabled:hover:bg-surface',
  danger: 'bg-danger text-white hover:bg-danger-hover disabled:opacity-60 disabled:hover:bg-danger dark:text-zinc-950',
  ghost: 'text-fg-muted hover:bg-surface-muted hover:text-fg disabled:opacity-50 disabled:hover:bg-transparent',
};

const SIZES: Record<Size, string> = {
  sm: 'gap-1.5 px-2.5 py-1 text-xs',
  md: 'gap-2 px-3 py-2 text-sm',
};

export function Button({
  variant = 'primary',
  size = 'md',
  pending,
  className,
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: Size; pending?: boolean }) {
  return (
    <button
      {...props}
      disabled={props.disabled || pending}
      aria-busy={pending || undefined}
      className={cx(
        'inline-flex items-center justify-center rounded-control font-medium transition-colors disabled:cursor-not-allowed',
        FOCUS_RING,
        SIZES[size],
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

/** Icon-only button. `label` is required: it is the accessible name and the tooltip. */
export function IconButton({
  label,
  className,
  children,
  ...props
}: Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'aria-label'> & { label: string }) {
  return (
    <button
      type="button"
      {...props}
      aria-label={label}
      title={props.title ?? label}
      className={cx(
        'inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-control text-fg-muted transition-colors hover:bg-surface-muted hover:text-fg disabled:cursor-not-allowed disabled:opacity-50',
        FOCUS_RING,
        className,
      )}
    >
      {children}
    </button>
  );
}

const INPUT =
  'rounded-control border bg-surface px-3 py-2 text-sm text-fg shadow-card outline-none placeholder:text-fg-subtle focus:border-accent focus:ring-2 focus:ring-focus/30';

export function Field({
  label,
  error,
  hint,
  id,
  ...props
}: InputHTMLAttributes<HTMLInputElement> & { label: string; error?: string; hint?: string; id: string }) {
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-medium text-fg-muted">
        {label}
      </label>
      <input
        id={id}
        {...props}
        aria-invalid={Boolean(error)}
        aria-describedby={error ? `${id}-error` : undefined}
        className={cx(INPUT, error ? 'border-danger' : 'border-line-strong')}
      />
      {error ? (
        <p id={`${id}-error`} className="text-xs text-danger">
          {error}
        </p>
      ) : (
        hint && <p className="text-xs text-fg-subtle">{hint}</p>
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
      <label htmlFor={id} className="text-sm font-medium text-fg-muted">
        {label}
      </label>
      <textarea
        id={id}
        rows={3}
        {...props}
        aria-invalid={Boolean(error)}
        aria-describedby={error ? [props['aria-describedby'], `${id}-error`].filter(Boolean).join(' ') : props['aria-describedby']}
        className={cx(INPUT, error ? 'border-danger' : 'border-line-strong')}
      />
      {error && (
        <p id={`${id}-error`} role="alert" className="text-xs text-danger">
          {error}
        </p>
      )}
    </div>
  );
}

export function Card({ title, actions, children, className }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cx('rounded-card border border-line bg-surface p-5 shadow-card', className)}>
      {(title || actions) && (
        <header className="mb-4 flex flex-wrap items-center justify-between gap-2">
          {title && <h2 className="text-base font-semibold text-fg">{title}</h2>}
          {actions}
        </header>
      )}
      {children}
    </section>
  );
}

/**
 * A bordered region with a compact header bar (title + actions) and a scrollable body: for side panels, editors,
 * explorers. `bodyClassName` controls padding/overflow; the panel itself never scrolls, its body does.
 */
export function Panel({
  title,
  actions,
  children,
  className,
  bodyClassName,
  labelledBy,
}: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
  labelledBy?: string;
}) {
  const ariaLabel = !labelledBy && typeof title === 'string' ? title : undefined;
  return (
    <section aria-labelledby={labelledBy} aria-label={ariaLabel} className={cx('flex min-h-0 min-w-0 flex-col rounded-card border border-line bg-surface', className)}>
      {(title || actions) && (
        <header className="flex min-h-10 shrink-0 items-center justify-between gap-2 border-b border-line px-3 py-1.5">
          {title && (
            <h2 className="min-w-0 truncate text-xs font-semibold tracking-wide text-fg-muted uppercase">
              {title}
            </h2>
          )}
          {actions && <div className="flex shrink-0 items-center gap-1">{actions}</div>}
        </header>
      )}
      <div className={cx('min-h-0 flex-1 overflow-auto', bodyClassName ?? 'p-3')}>{children}</div>
    </section>
  );
}

/** Badge tones. `indigo` is the accent; `green`/`amber`/`red` are semantic (success/warning/danger). */
const BADGE_TONES = {
  neutral: 'bg-surface-muted text-fg-muted',
  indigo: 'bg-accent-soft text-accent-soft-fg',
  green: 'bg-success-soft text-success',
  amber: 'bg-warning-soft text-warning',
  red: 'bg-danger-soft text-danger',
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
    <div className="flex items-center gap-3 py-8 text-sm text-fg-subtle">
      <Spinner /> {label}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-card border border-dashed border-line-strong px-4 py-8 text-center">
      <p className="text-sm font-medium text-fg">{title}</p>
      {children && <div className="mt-1 text-sm text-fg-subtle">{children}</div>}
    </div>
  );
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-danger/30 bg-danger-soft px-4 py-3 text-sm text-danger">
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
    <p role="alert" className="rounded-control bg-danger-soft px-3 py-2 text-sm text-danger">
      {message}
    </p>
  );
}

export function Breadcrumbs({ items }: { items: { label: string; href?: string }[] }) {
  return (
    <nav aria-label="Breadcrumb" className="mb-4 flex flex-wrap items-center gap-1 text-sm text-fg-subtle">
      {items.map((item, i) => (
        <span key={i} className="flex items-center gap-1">
          {i > 0 && <span aria-hidden>/</span>}
          {item.href ? (
            <Link href={item.href} className={cx('rounded-sm hover:text-fg hover:underline', FOCUS_RING)}>
              {item.label}
            </Link>
          ) : (
            <span className="text-fg">{item.label}</span>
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

/**
 * A machine identifier (agent_key, workflow_key, UUID): monospace, truncated with the full value in `title`.
 * `wrap` breaks it anywhere instead (detail views), so long keys never overflow their container.
 */
export function Identifier({ value, className, wrap = false }: { value: string; className?: string; wrap?: boolean }) {
  return (
    <span title={value} className={cx('min-w-0 font-mono text-xs text-fg-muted', wrap ? 'break-all' : 'block truncate', className)}>
      {value}
    </span>
  );
}

/** Loading placeholder block (decorative; wrap a group in an element with role="status" and a label). */
export function Skeleton({ className }: { className?: string }) {
  return <span aria-hidden className={cx('block rounded bg-surface-muted motion-safe:animate-pulse', className ?? 'h-4 w-full')} />;
}

export type StatusTone = 'neutral' | 'accent' | 'success' | 'running' | 'warning' | 'danger';

/** `running` uses the accent (no extra hue); success/warning/danger are the only semantic colours. */
const STATUS_TONES: Record<StatusTone, { pill: string; dot: string }> = {
  neutral: { pill: 'bg-surface-muted text-fg-muted ring-line', dot: 'bg-fg-subtle' },
  accent: { pill: 'bg-accent-soft text-accent-soft-fg ring-accent/20', dot: 'bg-accent' },
  success: { pill: 'bg-success-soft text-success ring-success/20', dot: 'bg-success' },
  running: { pill: 'bg-accent-soft text-accent-soft-fg ring-accent/20', dot: 'bg-accent' },
  warning: { pill: 'bg-warning-soft text-warning ring-warning/25', dot: 'bg-warning' },
  danger: { pill: 'bg-danger-soft text-danger ring-danger/20', dot: 'bg-danger' },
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
        <h1 className="text-xl font-semibold tracking-tight break-words text-fg">{title}</h1>
        {description && <p className="mt-1 text-sm break-words text-fg-subtle">{description}</p>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}

/** Section heading (h2) with an optional count and actions. */
export function SectionHeader({ title, count, actions, id }: { title: ReactNode; count?: number; actions?: ReactNode; id?: string }) {
  return (
    <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
      <h2 id={id} className="min-w-0 text-sm font-semibold break-words text-fg">
        {title}
        {count !== undefined && <span className="ml-1.5 font-normal text-fg-subtle">{count}</span>}
      </h2>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

/** Data that does not exist (or is not tracked) — says so explicitly instead of looking empty or idle. */
export function Unavailable({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex items-start gap-2 rounded-card border border-dashed border-line-strong px-3 py-3 text-sm">
      <svg aria-hidden viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={1.5} className="mt-0.5 h-4 w-4 shrink-0 text-fg-subtle">
        <circle cx="8" cy="8" r="6.25" />
        <path d="M8 7.25v4M8 5h.01" strokeLinecap="round" />
      </svg>
      <div className="min-w-0">
        <p className="font-medium text-fg-muted">{title}</p>
        {children && <div className="mt-0.5 break-words text-fg-subtle">{children}</div>}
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
          <dt className="min-w-0 text-fg-subtle">{item.label}</dt>
          <dd className="min-w-0 break-words text-fg">{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}
