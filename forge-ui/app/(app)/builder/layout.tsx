'use client';

import type { ReactNode } from 'react';

import { ToastProvider } from '@/features/appbuilder/toast';

/** Builder routes share one toast region. */
export default function BuilderLayout({ children }: { children: ReactNode }) {
  return <ToastProvider>{children}</ToastProvider>;
}
