import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));
vi.mock('next/navigation', () => ({ usePathname: () => '/runs/r1', useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }));

const { Button, Identifier, KeyValue, PageHeader, SectionHeader, Skeleton, StatusPill, TextArea, Unavailable } = await import('../components/ui');
const { Icon } = await import('../components/icons');
const { AppShell, NAV, isNavActive } = await import('../components/AppShell');
const { EventLog, RunStatusAnnouncer, RunTimeline, RunTitle } = await import('../features/runs/components');

const html = (node: React.ReactElement) => renderToStaticMarkup(node);

/** Rough accessible name: text content minus aria-hidden subtrees and markup. */
function accessibleText(markup: string): string {
  return markup
    .replace(/<([a-z]+)[^>]*aria-hidden="true"[^>]*>.*?<\/\1>/g, '')
    .replace(/<[^>]+>/g, '')
    .trim();
}

describe('Button (shared primitive)', () => {
  it('is unchanged when not pending: no aria-busy, no spinner', () => {
    const out = html(<Button>Approve and continue</Button>);
    expect(out).not.toContain('aria-busy');
    expect(out).not.toContain('animate-spin');
    expect(accessibleText(out)).toBe('Approve and continue');
  });

  it('marks pending with aria-busy and keeps its accessible name', () => {
    const out = html(<Button pending>Approve and continue</Button>);
    expect(out).toContain('aria-busy="true"');
    expect(out).toContain('disabled=""');
    expect(out).not.toContain('aria-label="Loading"');
    expect(out).not.toContain('role="status"');
    expect(accessibleText(out)).toBe('Approve and continue');
  });
});

describe('TextArea (shared primitive)', () => {
  it('is unchanged without an error: no describedby, no alert', () => {
    const out = html(<TextArea id="c" label="Comment" />);
    expect(out).not.toContain('aria-describedby');
    expect(out).not.toContain('role="alert"');
    expect(out).toContain('aria-invalid="false"');
  });

  it('links and announces an error', () => {
    const out = html(<TextArea id="c" label="Comment" error="Add a comment explaining the rejection" />);
    expect(out).toContain('aria-describedby="c-error"');
    expect(out).toContain('id="c-error" role="alert"');
    expect(out).toContain('aria-invalid="true"');
  });

  it('keeps a caller-supplied aria-describedby alongside the error', () => {
    expect(html(<TextArea id="c" label="Comment" aria-describedby="hint" />)).toContain('aria-describedby="hint"');
    expect(html(<TextArea id="c" label="Comment" aria-describedby="hint" error="x" />)).toContain('aria-describedby="hint c-error"');
  });
});

describe('run page', () => {
  it('announces the run status politely in a visually hidden live region', () => {
    const out = html(<RunStatusAnnouncer status="waiting_for_approval" />);
    expect(out).toBe('<p role="status" aria-live="polite" class="sr-only">Run status: Waiting for approval</p>');
  });

  it('has a programmatically focusable heading for focus after actions', () => {
    expect(html(<RunTitle>Feature planning</RunTitle>)).toMatch(/^<h1 tabindex="-1"[^>]*>Feature planning<\/h1>$/);
  });

  const step = {
    id: 's1',
    position: 0,
    step_key: 'plan',
    agent_key: 'planner',
    title: 'Plan',
    requires_approval: false,
    attempts: 1,
    summary: null,
    input: null,
    error: null,
    simulated: false,
    started_at: null,
    finished_at: null,
    output: { goal: 'x' },
  };
  const runWith = (status: 'succeeded' | 'failed') =>
    ({ id: 'r1', steps: [{ ...step, status }] }) as unknown as Parameters<typeof RunTimeline>[0]['run'];

  it('step detail toggle exposes expanded state and what it controls', () => {
    const collapsed = html(<RunTimeline run={runWith('succeeded')} agentNames={{}} />);
    expect(collapsed).toContain('aria-expanded="false"');
    expect(collapsed).toContain('aria-controls="step-s1-detail"');
    expect(collapsed).toContain('id="step-s1-detail"');
    expect(html(<RunTimeline run={runWith('failed')} agentNames={{}} />)).toContain('aria-expanded="true"');
  });

  it('event log is a keyboard-focusable, labelled region that is not a live region; times are <time>', () => {
    const out = html(
      <EventLog loading={false} events={[{ id: 1, step_key: null, level: 'info', message: 'Run started', created_at: '2026-12-05T10:00:00Z' }]} onRetry={() => {}} />,
    );
    expect(out).toContain('role="region" aria-label="Execution log events" tabindex="0"');
    expect(out).not.toContain('aria-live');
    expect(out).not.toContain('role="log"');
    expect(out).toContain('<time dateTime="2026-12-05T10:00:00Z"');
  });
});

describe('shared primitives (UI sprint)', () => {
  it('Identifier truncates with the full value as title, or wraps in detail views', () => {
    const out = html(<Identifier value="architecture_analyst_with_a_very_long_key" />);
    expect(out).toContain('title="architecture_analyst_with_a_very_long_key"');
    expect(out).toContain('truncate');
    expect(out).toContain('min-w-0');
    expect(out).toContain('font-mono');
    const wrapped = html(<Identifier value="k" wrap />);
    expect(wrapped).toContain('break-all');
    expect(wrapped).not.toContain('truncate');
  });

  it('StatusPill states the status in text, colour is secondary', () => {
    for (const tone of ['neutral', 'accent', 'success', 'running', 'warning', 'danger'] as const) {
      const out = html(<StatusPill tone={tone}>Waiting for approval</StatusPill>);
      expect(accessibleText(out)).toBe('Waiting for approval');
    }
    expect(html(<StatusPill tone="running">Running</StatusPill>)).toContain('motion-safe:animate-pulse');
  });

  it('PageHeader has one h1; SectionHeader is an h2 with an optional count', () => {
    const page = html(<PageHeader title="Dashboard" description="Your work" actions={<button>New</button>} />);
    expect(page.match(/<h1/g)).toHaveLength(1);
    expect(page).toContain('min-w-0');
    const sec = html(<SectionHeader title="Active runs" count={3} id="active" />);
    expect(sec).toContain('<h2 id="active"');
    expect(accessibleText(sec)).toBe('Active runs3');
  });

  it('Unavailable and KeyValue render explicit, wrapping text', () => {
    const u = html(<Unavailable title="No workflow-run activity recorded">Agents in analysis jobs are not tracked per agent.</Unavailable>);
    expect(u).toContain('No workflow-run activity recorded');
    expect(u).toContain('break-words');
    const kv = html(<KeyValue items={[{ label: 'Version', value: '1.0' }]} />);
    expect(kv).toContain('<dl');
    expect(kv).toContain('<dt');
    expect(kv).toContain('<dd');
  });

  it('Skeleton and icons are hidden from assistive technology', () => {
    expect(html(<Skeleton className="h-4 w-20" />)).toContain('aria-hidden="true"');
    for (const [name, Glyph] of Object.entries(Icon)) {
      const out = html(<Glyph />);
      expect(out, name).toContain('aria-hidden="true"');
      expect(out, name).toContain('focusable="false"');
    }
  });
});

describe('app shell navigation', () => {
  const user = { id: 'u', email: 'a@example.test', display_name: 'Ada', created_at: '' };

  it('lists Dashboard, App builder, Agents and Workflows', () => {
    expect(NAV.map((n) => n.label)).toEqual(['Dashboard', 'App builder', 'Agents', 'Workflows']);
    expect(NAV.map((n) => n.href)).toEqual(['/dashboard', '/builder', '/agents', '/workflows']);
  });

  it('marks the current section with aria-current, including run pages under Workflows', () => {
    const out = html(<AppShell user={user} onLogout={async () => undefined}><p>x</p></AppShell>);
    expect(out.match(/aria-current="page"/g)).toHaveLength(1);
    expect(out).toMatch(/<a[^>]*href="\/workflows"[^>]*aria-current="page"|<a[^>]*aria-current="page"[^>]*href="\/workflows"/);
    expect(isNavActive('/agents/architecture_analyst', NAV[2]!)).toBe(true);
    expect(isNavActive('/agentsx', NAV[2]!)).toBe(false);
    expect(isNavActive('/dashboard', NAV[3]!)).toBe(false);
  });

  it('has a labelled main nav and a labelled small-screen menu toggle', () => {
    const out = html(<AppShell user={user} onLogout={async () => undefined}><p>x</p></AppShell>);
    expect(out).toContain('aria-label="Main"');
    expect(out).toContain('aria-label="Open menu"');
    expect(out).toContain('aria-expanded="false"');
    expect(out).toContain('aria-controls="mobile-nav"');
  });

  it('never wraps nav labels or the sign-out button; the user block truncates and hides below xl', () => {
    const out = html(<AppShell user={{ ...user, display_name: 'A very long display name indeed' }} onLogout={async () => undefined}><p>x</p></AppShell>);
    const link = /<a[^>]*>App builder<\/a>/.exec(out)?.[0] ?? '';
    expect(link).toContain('whitespace-nowrap');
    expect(out).toMatch(/<button[^>]*class="[^"]*whitespace-nowrap[^"]*"[^>]*>Sign out<\/button>/);
    expect(out).toContain('hidden max-w-[14rem] min-w-0 text-right xl:block');
    expect(out).toContain('title="A very long display name indeed"');
  });
});

describe('app shell (Phase 3)', () => {
  it('has a skip link to the main landmark and renders the header slot', async () => {
    const { AppShell: Shell } = await import('../components/AppShell');
    const out = renderToStaticMarkup(
      <Shell user={{ id: 'u', email: 'a@example.com', display_name: 'A' } as never} onLogout={async () => undefined} headerSlot={<span>MODEL-SLOT</span>}>
        <p>x</p>
      </Shell>,
    );
    expect(out).toContain('href="#main"');
    expect(out).toContain('Skip to content');
    expect(out).toContain('id="main"');
    expect(out).toContain('MODEL-SLOT');
  });

  it('gives only App Builder workspace routes the full width', async () => {
    const { isWideRoute } = await import('../components/AppShell');
    expect(isWideRoute('/builder/abc')).toBe(true);
    expect(isWideRoute('/builder/abc/files')).toBe(true);
    expect(isWideRoute('/builder')).toBe(false);
    expect(isWideRoute('/dashboard')).toBe(false);
  });
});
