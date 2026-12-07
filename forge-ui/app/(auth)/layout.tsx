'use client';

import { useRouter } from 'next/navigation';
import { useEffect, type ReactNode } from 'react';

import { LoadingState } from '@/components/ui';
import { useAuth } from '@/features/auth/AuthProvider';

export default function AuthLayout({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (status === 'authenticated') router.replace('/dashboard');
  }, [status, router]);

  return (
    <main className="flex min-h-screen items-center justify-center px-4 py-12">
      <div className="w-full max-w-sm">
        <div className="mb-8 text-center">
          <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-accent font-bold text-white">F</div>
          <h1 className="text-2xl font-semibold tracking-tight">ForgeOS</h1>
          <p className="mt-1 text-sm text-fg-subtle">Modular AI software factory</p>
        </div>
        <div className="rounded-lg border border-line bg-surface p-6 shadow-sm">
          {status === 'anonymous' ? children : <LoadingState />}
        </div>
      </div>
    </main>
  );
}
