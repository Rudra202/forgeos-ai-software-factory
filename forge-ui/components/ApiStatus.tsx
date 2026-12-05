'use client';

import { useApiHealth } from '@/hooks/useApiHealth';

/** Presentational only: all fetching/state lives in the hook and lib layer. */
export function ApiStatus() {
  const state = useApiHealth();

  return (
    <section className="rounded-lg border border-zinc-200 p-4 text-sm dark:border-zinc-800">
      <h2 className="font-medium">API status</h2>
      {state.status === 'loading' && <p className="mt-1 text-zinc-500">Checking…</p>}
      {state.status === 'ok' && (
        <p className="mt-1 text-emerald-700 dark:text-emerald-400">
          Connected · api {state.data.api_version} · control {state.data.control_version}
        </p>
      )}
      {state.status === 'error' && (
        <p className="mt-1 text-amber-700 dark:text-amber-400">Unavailable: {state.message}</p>
      )}
    </section>
  );
}
