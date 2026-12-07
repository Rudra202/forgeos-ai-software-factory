'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { Icon, type IconName } from '@/components/icons';
import { Button, FOCUS_RING, cx } from '@/components/ui';
import type { User } from '@/lib/api';

export const NAV: { href: string; label: string; icon: IconName; also?: string[] }[] = [
  { href: '/dashboard', label: 'Dashboard', icon: 'Dashboard' },
  { href: '/builder', label: 'App builder', icon: 'Builder' },
  { href: '/agents', label: 'Agents', icon: 'Agent' },
  // Run pages belong to the workflows area.
  { href: '/workflows', label: 'Workflows', icon: 'Workflow', also: ['/runs'] },
];

export function isNavActive(pathname: string, item: (typeof NAV)[number]): boolean {
  return [item.href, ...(item.also ?? [])].some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

const FOCUS = FOCUS_RING;

/** Routes that need the full viewport width (the App Builder workspace: explorer + editor + side panel). */
export function isWideRoute(pathname: string): boolean {
  return /^\/builder\/[^/]+/.test(pathname);
}

function NavLinks({ pathname, onNavigate, vertical = false }: { pathname: string; onNavigate?: () => void; vertical?: boolean }) {
  return (
    <>
      {NAV.map((item) => {
        const active = isNavActive(pathname, item);
        const Glyph = Icon[item.icon];
        return (
          <Link
            key={item.href}
            href={item.href}
            onClick={onNavigate}
            aria-current={active ? 'page' : undefined}
            className={cx(
              'flex shrink-0 items-center gap-2 rounded-control px-3 py-1.5 text-sm whitespace-nowrap transition-colors',
              FOCUS,
              vertical && 'py-2',
              active ? 'bg-surface-muted font-medium text-fg' : 'text-fg-muted hover:bg-surface-muted hover:text-fg',
            )}
          >
            {vertical && <Glyph className={cx('h-4 w-4', active ? 'text-accent' : 'text-fg-subtle')} />}
            {item.label}
          </Link>
        );
      })}
    </>
  );
}

export function AppShell({
  user,
  onLogout,
  children,
  headerSlot,
}: {
  user: User;
  onLogout: () => Promise<void>;
  children: ReactNode;
  /** Global controls shown in the header (e.g. the AI model selector). Hidden below md; pages still offer their own. */
  headerSlot?: ReactNode;
}) {
  const pathname = usePathname();
  const [loggingOut, setLoggingOut] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const toggleRef = useRef<HTMLButtonElement>(null);

  // Close the small-screen menu on navigation and on Escape (focus returns to the toggle).
  useEffect(() => setMenuOpen(false), [pathname]);
  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setMenuOpen(false);
        toggleRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [menuOpen]);

  const signOut = async () => {
    setLoggingOut(true);
    try {
      await onLogout();
    } finally {
      setLoggingOut(false);
    }
  };

  const wide = isWideRoute(pathname);
  return (
    <div className="min-h-screen bg-canvas text-fg">
      <a
        href="#main"
        className="sr-only z-30 rounded-control bg-surface px-3 py-2 text-sm font-medium shadow-overlay focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
      >
        Skip to content
      </a>
      <header className="sticky top-0 z-20 border-b border-line bg-surface/95 backdrop-blur supports-[backdrop-filter]:bg-surface/85">
        <div className={cx('mx-auto flex items-center gap-4 px-4 py-2', wide ? 'max-w-none' : 'max-w-6xl')}>
          <Link href="/dashboard" className={`flex shrink-0 items-center gap-2 rounded-md font-semibold ${FOCUS}`}>
            <span aria-hidden className="flex h-7 w-7 items-center justify-center rounded-control bg-accent text-sm font-bold text-accent-fg">
              F
            </span>
            ForgeOS
          </Link>
          <nav aria-label="Main" className="hidden shrink-0 items-center gap-1 sm:flex">
            <NavLinks pathname={pathname} />
          </nav>
          <div className="ml-auto flex min-w-0 items-center gap-3">
            {headerSlot && <div className="hidden min-w-0 md:block">{headerSlot}</div>}
            {/* Shown only where there is room; it truncates rather than pushing the nav or button to wrap. */}
            <div className="hidden max-w-[14rem] min-w-0 text-right xl:block">
              <p className="truncate text-sm leading-tight font-medium" title={user.display_name}>
                {user.display_name}
              </p>
              <p className="truncate text-xs leading-tight text-fg-subtle" title={user.email}>
                {user.email}
              </p>
            </div>
            <Button variant="secondary" pending={loggingOut} onClick={signOut} className="hidden shrink-0 whitespace-nowrap sm:inline-flex">
              Sign out
            </Button>
            <button
              ref={toggleRef}
              type="button"
              aria-expanded={menuOpen}
              aria-controls="mobile-nav"
              aria-label={menuOpen ? 'Close menu' : 'Open menu'}
              onClick={() => setMenuOpen((o) => !o)}
              className={cx('inline-flex h-8 w-8 items-center justify-center rounded-control text-fg-muted hover:bg-surface-muted hover:text-fg sm:hidden', FOCUS)}
            >
              {menuOpen ? <Icon.Close /> : <Icon.Menu />}
            </button>
          </div>
        </div>
        {menuOpen && (
          <div id="mobile-nav" className="border-t border-line px-4 py-3 motion-safe:animate-fb-fade-in sm:hidden">
            <nav aria-label="Main" className="flex flex-col gap-1">
              <NavLinks pathname={pathname} vertical onNavigate={() => setMenuOpen(false)} />
            </nav>
            {headerSlot && <div className="mt-3 border-t border-line pt-3">{headerSlot}</div>}
            <div className="mt-3 flex items-center justify-between gap-3 border-t border-line pt-3">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium">{user.display_name}</p>
                <p className="truncate text-xs text-fg-subtle">{user.email}</p>
              </div>
              <Button variant="secondary" pending={loggingOut} onClick={signOut}>
                Sign out
              </Button>
            </div>
          </div>
        )}
      </header>
      <main id="main" tabIndex={-1} className={cx('mx-auto px-4 outline-none', wide ? 'max-w-none py-4' : 'max-w-6xl py-8')}>
        {children}
      </main>
    </div>
  );
}
