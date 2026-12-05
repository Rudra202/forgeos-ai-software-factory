import { ApiStatus } from '@/components/ApiStatus';

export default function HomePage() {
  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-6 px-6 py-16">
      <header>
        <h1 className="text-3xl font-semibold tracking-tight">ForgeOS</h1>
        <p className="mt-2 text-zinc-600 dark:text-zinc-400">
          Modular AI software factory. Foundation build: sign-in, workspaces and projects arrive in Phase 2.
        </p>
      </header>
      <ApiStatus />
    </main>
  );
}
