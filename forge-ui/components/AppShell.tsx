'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { Icon, type IconName } from '@/components/icons';
import { Button } from '@/components/ui';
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

const FOCUS = 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500';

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
            className={`flex shrink-0 items-center gap-2 rounded-md px-3 py-1.5 text-sm whitespace-nowrap transition-colors duration-150 ${FOCUS} ${vertical ? 'py-2' : ''} ${
              active
                ? 'bg-zinc-100 font-medium text-zinc-900 dark:bg-zinc-800 dark:text-zinc-100'
                : 'text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100'
            }`}
          >
            {vertical && <Glyph className={`h-4 w-4 ${active ? 'text-indigo-600 dark:text-indigo-400' : 'text-zinc-400'}`} />}
            {item.label}
          </Link>
        );
      })}
    </>
  );
}

export function AppShell({ user, onLogout, children }: { user: User; onLogout: () => Promise<void>; children: ReactNode }) {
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

  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-20 border-b border-zinc-200 bg-white/95 dark:border-zinc-800 dark:bg-zinc-950/95">
        <div className="mx-auto flex max-w-6xl items-center gap-4 px-4 py-2.5">
          <Link href="/dashboard" className={`flex shrink-0 items-center gap-2 rounded-md font-semibold ${FOCUS}`}>
            <span aria-hidden className="flex h-7 w-7 items-center justify-center rounded-md bg-indigo-600 text-sm font-bold text-white">
              F
            </span>
            ForgeOS
          </Link>
          <nav aria-label="Main" className="hidden shrink-0 items-center gap-1 sm:flex">
            <NavLinks pathname={pathname} />
          </nav>
          <div className="ml-auto flex min-w-0 items-center gap-3">
            {/* Shown only where there is room; it truncates rather than pushing the nav or button to wrap. */}
            <div className="hidden max-w-[14rem] min-w-0 text-right xl:block">
              <p className="truncate text-sm leading-tight font-medium" title={user.display_name}>
                {user.display_name}
              </p>
              <p className="truncate text-xs leading-tight text-zinc-500" title={user.email}>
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
              className={`inline-flex h-8 w-8 items-center justify-center rounded-md text-zinc-600 hover:bg-zinc-100 sm:hidden dark:text-zinc-300 dark:hover:bg-zinc-800 ${FOCUS}`}
            >
              {menuOpen ? <Icon.Close /> : <Icon.Menu />}
            </button>
          </div>
        </div>
        {menuOpen && (
          <div id="mobile-nav" className="border-t border-zinc-200 px-4 py-3 motion-safe:animate-fb-fade-in sm:hidden dark:border-zinc-800">
            <nav aria-label="Main" className="flex flex-col gap-1">
              <NavLinks pathname={pathname} vertical onNavigate={() => setMenuOpen(false)} />
            </nav>
            <div className="mt-3 flex items-center justify-between gap-3 border-t border-zinc-200 pt-3 dark:border-zinc-800">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium">{user.display_name}</p>
                <p className="truncate text-xs text-zinc-500">{user.email}</p>
              </div>
              <Button variant="secondary" pending={loggingOut} onClick={signOut}>
                Sign out
              </Button>
            </div>
          </div>
        )}
      </header>
      <main className="mx-auto max-w-6xl px-4 py-8">{children}</main>
    </div>
  );
}
