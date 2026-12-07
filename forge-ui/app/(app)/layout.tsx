'use client';

import { usePathname, useRouter } from 'next/navigation';
import { useEffect, type ReactNode } from 'react';

import { AppShell } from '@/components/AppShell';
import { GlobalModelSelector } from '@/components/GlobalModelSelector';
import { LoadingState } from '@/components/ui';
import { useAuth } from '@/features/auth/AuthProvider';

/**
 * Client-side guard for UX only. Every API call is authorized server-side by forge-api;
 * hiding pages here is not a security control.
 */
export default function ProtectedLayout({ children }: { children: ReactNode }) {
  const { status, user, logout } = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (status === 'anonymous') router.replace(`/login?next=${encodeURIComponent(pathname)}`);
  }, [status, router, pathname]);

  if (status !== 'authenticated' || !user) {
    return (
      <main className="mx-auto max-w-md px-6 py-24">
        <LoadingState label="Checking your session…" />
      </main>
    );
  }
  return (
    <AppShell user={user} onLogout={logout} headerSlot={<GlobalModelSelector />}>
      {children}
    </AppShell>
  );
}
