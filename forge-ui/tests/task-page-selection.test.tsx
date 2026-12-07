/**
 * Engineering task page: model work (plan / patch / re-run review) must not start while the user's chosen model is
 * still unconfirmed, or it would silently run on the server default. Static render with mocked data hooks.
 */
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Task } from '../lib/engineering';

const ai = vi.hoisted(() => ({ unconfirmed: false, status: 'ready' as 'loading' | 'ready' | 'error' }));
const data = vi.hoisted(() => ({ task: null as unknown, calls: 0 }));

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn(), user: null }) }));
vi.mock('next/navigation', () => ({
  useParams: () => ({ id: 't1' }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/hooks/useApiData', () => ({
  // First call is the task itself; every other query (project, plan, patch, history, ...) stays loading.
  useApiData: () => (data.calls++ === 0 ? { status: 'ready', data: data.task, reload: vi.fn() } : { status: 'loading', reload: vi.fn() }),
  useMutation: () => ({ pending: false, run: vi.fn() }),
}));
vi.mock('@/lib/aiSelection', async (orig) => {
  const real = await orig<typeof import('../lib/aiSelection')>();
  return {
    ...real,
    useAiSelection: () => ({ selection: null, setSelection: vi.fn(), providers: undefined, status: ai.status,
      refresh: vi.fn(), unconfirmed: ai.unconfirmed }),
  };
});

const { default: TaskPage } = await import('../app/(app)/tasks/[id]/page');

const task = (o: Partial<Task> = {}): Task => ({
  id: 't1', project_id: 'p1', title: 'Fix login', status: 'awaiting_approval', version: 3, current_plan_version: 1,
  current_patch_version: 1, created_by: 'u', created_at: '', updated_at: '', description: 'd', cancelled_at: null,
  role: 'editor', project_status: 'active', active_job: null, latest_job: null, decision: null, ...o,
});

/** The opening <button ...> tag whose text is `label`. */
function buttonTag(html: string, label: string): string {
  const end = html.indexOf(`>${label}</button>`);
  expect(end, `button "${label}" rendered`).toBeGreaterThan(-1);
  return html.slice(html.lastIndexOf('<button', end), end + 1);
}

function render(): string {
  data.calls = 0;
  return renderToStaticMarkup(<TaskPage />);
}

describe('task page waits for the chosen model', () => {
  beforeEach(() => {
    data.task = task();
  });

  it('enables model actions when the selection is confirmed', () => {
    Object.assign(ai, { unconfirmed: false, status: 'ready' });
    const html = render();
    for (const label of ['Re-plan', 'Regenerate patch', 'Re-run review']) expect(buttonTag(html, label)).not.toMatch(/ disabled=""/);
    expect(html).not.toContain('Loading your chosen model');
  });

  it('disables plan, patch and review while the chosen model is loading, and says why', () => {
    Object.assign(ai, { unconfirmed: true, status: 'loading' });
    const html = render();
    for (const label of ['Re-plan', 'Regenerate patch', 'Re-run review']) expect(buttonTag(html, label)).toMatch(/ disabled=""/);
    expect(html).toContain('Loading your chosen model');
  });

  it('explains when the chosen model cannot be confirmed', () => {
    Object.assign(ai, { unconfirmed: true, status: 'error' });
    expect(render()).toContain('cannot be confirmed');
  });

  it('keeps Cancel available (not model work)', () => {
    Object.assign(ai, { unconfirmed: true, status: 'loading' });
    expect(buttonTag(render(), 'Cancel task')).not.toMatch(/ disabled=""/);
  });
});
