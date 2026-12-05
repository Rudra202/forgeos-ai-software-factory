import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));

const { Button, TextArea } = await import('../components/ui');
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
