/** Phase 6: team role management and the workspace activity feed (helpers, panel rendering, API calls). */

import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  activityHref,
  activityQuery,
  activityTone,
  describeActivity,
  type ActivityItem,
  type ActivityPage,
} from '../features/workspaces/activity';
import type { Member, Workspace } from '../lib/api';

type Fx<T> = T | 'loading' | Error;
const fx: { activity: Fx<ActivityPage>; members: Fx<Member[]> } = { activity: 'loading', members: [] };
const resolve = <T,>(v: Fx<T>) => (v === 'loading' ? new Promise(() => undefined) : v instanceof Error ? { __error: v } : v);

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => '/workspaces/w1' }));
vi.mock('@/hooks/useApiData', () => ({
  useApiData: (loader: (s: AbortSignal) => unknown) => {
    const out = loader(new AbortController().signal);
    const reload = () => undefined;
    if (out instanceof Promise) return { status: 'loading', reload };
    if (out && typeof out === 'object' && '__error' in out) {
      return { status: 'error', error: { message: (out as { __error: Error }).__error.message, status: 500 }, reload };
    }
    return { status: 'ready', data: out, reload };
  },
  useMutation: () => ({ pending: false, run: vi.fn() }),
}));
vi.mock('@/features/workspaces/api', () => ({
  workspacesApi: { activity: () => resolve(fx.activity), members: () => resolve(fx.members) },
}));

const { ActivityPanel, ActivityRow } = await import('../features/workspaces/activity-panel');
const { MembersPanel } = await import('../features/workspaces/components');

const NOW = Date.parse('2026-12-07T23:30:00Z');
function item(over: Partial<ActivityItem>): ActivityItem {
  return {
    id: 'audit:1', source: 'audit', kind: 'workspace.create', status: null, label: null, created_at: '2026-12-07T23:20:00Z',
    project: null, actor: { id: 'u1', display_name: 'Alice' }, target_type: null, target_id: null, details: {}, ...over,
  };
}

afterEach(() => {
  fx.activity = 'loading';
  fx.members = [];
});

describe('activity helpers', () => {
  it('describes each source from its own fields only', () => {
    expect(describeActivity(item({ kind: 'workspace.member_role_change', details: { from: 'viewer', to: 'editor' } }))).toBe(
      'changed a member’s role: viewer → editor',
    );
    expect(describeActivity(item({ kind: 'workspace.member_add', details: { role: 'viewer' } }))).toBe('added a member (viewer)');
    expect(describeActivity(item({ kind: 'appbuilder.approval', details: { decision: 'changes_requested', version: 3 } }))).toBe(
      'recorded an App Builder review: changes requested for v3',
    );
    expect(describeActivity(item({ source: 'run', kind: 'run', label: 'code-review' }))).toBe('ran workflow code-review');
    expect(describeActivity(item({ source: 'engineering', kind: 'plan_created' }))).toBe('plan ready');
    expect(describeActivity(item({ source: 'app', kind: 'generate', label: 'v2', details: { simulated: true } }))).toBe(
      'generated an app (v2) · demo',
    );
    // Unknown kinds are named, never invented.
    expect(describeActivity(item({ kind: 'github.connection_add' }))).toBe('github connection add');
  });

  it('maps statuses to tones and items to their pages', () => {
    expect(activityTone(item({ status: 'completed' }))).toBe('success');
    expect(activityTone(item({ status: 'failed' }))).toBe('danger');
    expect(activityTone(item({ status: 'running' }))).toBe('running');
    expect(activityTone(item({}))).toBeNull();
    expect(activityHref(item({ source: 'run', target_id: 'r1' }))).toBe('/runs/r1');
    expect(activityHref(item({ source: 'engineering', target_id: 't1' }))).toBe('/tasks/t1');
    expect(activityHref(item({ source: 'app', project: { id: 'p1', name: 'P' } }))).toBe('/builder/p1');
    expect(activityHref(item({ kind: 'project.update', target_type: 'project', target_id: 'p1' }))).toBe('/projects/p1');
    expect(activityHref(item({ kind: 'project.delete', target_type: 'project', target_id: 'p1' }))).toBeNull();
  });

  it('builds the query with repeated sources and an encoded cursor', () => {
    expect(activityQuery({})).toBe('');
    expect(activityQuery({ limit: 25, cursor: 'a+b', sources: ['run', 'app'] })).toBe('?limit=25&cursor=a%2Bb&source=run&source=app');
  });
});

describe('ActivityPanel', () => {
  it('lists items with actor, project, status and a link, and offers older pages', () => {
    fx.activity = {
      items: [item({ id: 'run:r1', source: 'run', kind: 'run', status: 'failed', label: 'deploy-check', target_id: 'r1',
                     project: { id: 'p1', name: 'Payments' } })],
      next_cursor: 'c1',
    };
    const html = renderToStaticMarkup(<ActivityPanel workspaceId="w1" />);
    expect(html).toContain('aria-label="Workspace activity"');
    expect(html).toContain('Alice');
    expect(html).toContain('href="/runs/r1"');
    expect(html).toContain('Payments');
    expect(html).toContain('failed');
    expect(html).toContain('Load older');
    expect(html).toMatch(/aria-pressed="true"[^>]*>All</);
  });

  it('has explicit empty, loading and error states', () => {
    fx.activity = { items: [], next_cursor: null };
    let html = renderToStaticMarkup(<ActivityPanel workspaceId="w1" />);
    expect(html).toContain('No activity yet');
    expect(html).not.toContain('Load older');
    fx.activity = 'loading';
    expect(renderToStaticMarkup(<ActivityPanel workspaceId="w1" />)).toContain('Loading activity');
    fx.activity = new Error('Workspace not found');
    html = renderToStaticMarkup(<ActivityPanel workspaceId="w1" />);
    expect(html).toContain('role="alert"');
    expect(html).toContain('Workspace not found');
  });

  it('shows "System" for events without a person and a relative time with the full date as title', () => {
    const html = renderToStaticMarkup(<ul><ActivityRow item={item({ actor: null, source: 'engineering', kind: 'job_failed' })} now={NOW} /></ul>);
    expect(html).toContain('System');
    expect(html).toContain('10 min ago');
    expect(html).toContain('dateTime="2026-12-07T23:20:00Z"');
  });
});

describe('MembersPanel role management', () => {
  const members: Member[] = [
    { user_id: 'u1', email: 'alice@example.com', display_name: 'Alice', role: 'owner' },
    { user_id: 'u2', email: 'bob@example.com', display_name: 'Bob', role: 'viewer' },
  ];
  const ws = (role: Workspace['role']) => ({ id: 'w1', name: 'Team', role }) as Workspace;

  it('lets an owner change other members’ roles but never their own or an owner’s', () => {
    fx.members = members;
    const html = renderToStaticMarkup(<MembersPanel workspace={ws('owner')} currentUserId="u1" />);
    expect(html).toContain('aria-label="Role for Bob"');
    expect(html).not.toContain('aria-label="Role for Alice"');
    expect(html).not.toMatch(/<option value="owner"/);
  });

  it('shows read-only roles to editors and viewers', () => {
    fx.members = members;
    const html = renderToStaticMarkup(<MembersPanel workspace={ws('viewer')} currentUserId="u2" />);
    expect(html).not.toContain('Role for');
    expect(html).toContain('Leave');
  });
});
