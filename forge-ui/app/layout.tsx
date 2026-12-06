import type { Metadata } from 'next';
import { connection } from 'next/server';
import type { ReactNode } from 'react';

import { AuthProvider } from '@/features/auth/AuthProvider';

import './globals.css';

export const metadata: Metadata = {
  title: 'ForgeOS',
  description: 'Modular AI software factory',
};

export default async function RootLayout({ children }: { children: ReactNode }) {
  // Render per request: the nonce-based CSP (proxy.ts) can only be applied to dynamically rendered pages.
  await connection();
  return (
    <html lang="en">
      <body className="min-h-screen bg-zinc-50 text-zinc-900 antialiased dark:bg-zinc-950 dark:text-zinc-100">
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
