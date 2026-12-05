'use client';

import { useRouter } from 'next/navigation';
import { useEffect } from 'react';

import { LoadingState } from '@/components/ui';
import { useAuth } from '@/features/auth/AuthProvider';

export default function HomePage() {
  const { status } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (status !== 'loading') router.replace(status === 'authenticated' ? '/dashboard' : '/login');
  }, [status, router]);

  return (
    <main className="mx-auto max-w-md px-6 py-24">
      <LoadingState label="Opening ForgeOS…" />
    </main>
  );
}
