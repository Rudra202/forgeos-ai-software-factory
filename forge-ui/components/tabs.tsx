'use client';

/** Accessible tabs on the design tokens (client component: keyboard focus management). */

import { useRef, type KeyboardEvent, type ReactNode } from 'react';

import { FOCUS_RING, cx } from './ui';

export interface TabItem {
  id: string;
  label: ReactNode;
  /** Optional count/badge shown after the label. */
  badge?: ReactNode;
  disabled?: boolean;
}

/**
 * Accessible tab list (WAI-ARIA tabs, manual activation with arrow/Home/End keys). Controlled: the parent renders the
 * panel for `value` with `id={tabPanelId(idBase, value)}` and `aria-labelledby={tabId(idBase, value)}`.
 */
export function Tabs({
  items,
  value,
  onChange,
  label,
  idBase,
  className,
}: {
  items: TabItem[];
  value: string;
  onChange: (id: string) => void;
  label: string;
  idBase: string;
  className?: string;
}) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const enabled = items.filter((t) => !t.disabled);
  function onKeyDown(e: KeyboardEvent<HTMLButtonElement>) {
    const i = enabled.findIndex((t) => t.id === value);
    let next: TabItem | undefined;
    if (e.key === 'ArrowRight') next = enabled[(i + 1) % enabled.length];
    else if (e.key === 'ArrowLeft') next = enabled[(i - 1 + enabled.length) % enabled.length];
    else if (e.key === 'Home') next = enabled[0];
    else if (e.key === 'End') next = enabled[enabled.length - 1];
    if (!next) return;
    e.preventDefault();
    onChange(next.id);
    refs.current[next.id]?.focus();
  }
  return (
    <div role="tablist" aria-label={label} className={cx('flex min-w-0 items-center gap-1 overflow-x-auto', className)}>
      {items.map((t) => {
        const selected = t.id === value;
        return (
          <button
            key={t.id}
            ref={(el) => {
              refs.current[t.id] = el;
            }}
            type="button"
            role="tab"
            id={tabId(idBase, t.id)}
            aria-selected={selected}
            aria-controls={tabPanelId(idBase, t.id)}
            tabIndex={selected ? 0 : -1}
            disabled={t.disabled}
            onClick={() => onChange(t.id)}
            onKeyDown={onKeyDown}
            className={cx(
              'inline-flex shrink-0 items-center gap-1.5 rounded-control px-2.5 py-1.5 text-sm whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-50',
              FOCUS_RING,
              selected ? 'bg-surface-muted font-medium text-fg' : 'text-fg-muted hover:bg-surface-muted/60 hover:text-fg',
            )}
          >
            {t.label}
            {t.badge !== undefined && t.badge !== null && (
              <span className="rounded-full bg-surface px-1.5 text-xs text-fg-subtle tabular-nums ring-1 ring-line">{t.badge}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}

export const tabId = (base: string, id: string) => `${base}-tab-${id}`;
export const tabPanelId = (base: string, id: string) => `${base}-panel-${id}`;
