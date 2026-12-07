import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

import {
  compactDefaultLabel,
  connectionLabel,
  connectionTone,
  defaultLabel,
  isPausedJob,
  normalizeSelection,
  pausedMessage,
  selectionBody,
  type ProvidersResponse,
} from '../lib/aiProviders';
import type { Job } from '../lib/engineering';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: vi.fn() }) }));

const { ProviderPickerView } = await import('../features/ai/components');
const { JobStatus } = await import('../features/engineering/components');
const { engineeringApi } = await import('../features/engineering/api');

const html = (node: React.ReactElement) => renderToStaticMarkup(node);

const DATA: ProvidersResponse = {
  selection_available: true,
  default: { mode: 'mock', provider: 'mock', model: null },
  providers: [
    { key: 'groq', label: 'Groq', configured: true, models: ['llama-3.3-70b-versatile', 'llama-3.1-8b-instant'],
      default_model: 'llama-3.3-70b-versatile', free_tier: 'verified', note: 'Free tier: rate limited' },
    { key: 'gemini', label: 'Google Gemini', configured: false, models: ['gemini-2.5-flash'], default_model: 'gemini-2.5-flash',
      free_tier: 'unverified', note: null },
    { key: 'openrouter', label: 'OpenRouter', configured: true, models: ['meta-llama/llama-3.3-70b-instruct:free'],
      default_model: 'meta-llama/llama-3.3-70b-instruct:free', free_tier: 'attested', note: '<b>x</b>' },
  ],
};

const job = (o: Partial<Job> = {}): Job => ({
  id: 'j1', kind: 'plan', workflow_key: 'engineering_plan', status: 'failed', stage: 'awaiting_provider', progress: 50,
  attempts: 1, error: "Paused at 'Planning the implementation'", plan_version: null, patch_version: null,
  steps: { understand: { title: 'Understanding the task', status: 'succeeded' }, plan: { title: 'Planning the implementation', status: 'failed' } },
  created_at: '2026-12-07T10:00:00Z', started_at: null, finished_at: null, selection: { provider: 'groq', model: 'llama-3.3-70b-versatile' },
  checkpoint: { failed_step: 'plan', error_kind: 'rate_limit', resumable: true, provider: 'groq', model: 'llama-3.3-70b-versatile' }, ...o,
});

describe('provider selection helpers', () => {
  it('sends flat provider/model fields only for an explicit choice', () => {
    expect(selectionBody(null)).toEqual({});
    expect(selectionBody({ provider: 'groq', model: null })).toEqual({ provider: 'groq' });
    expect(selectionBody({ provider: 'groq', model: 'm' })).toEqual({ provider: 'groq', model: 'm' });
  });

  it('drops unconfigured, unknown or unavailable selections and repairs stale models', () => {
    expect(normalizeSelection({ provider: 'gemini', model: null }, DATA)).toBeNull();
    expect(normalizeSelection({ provider: 'nope', model: null }, DATA)).toBeNull();
    expect(normalizeSelection({ provider: 'groq', model: 'gone' }, DATA)).toEqual({ provider: 'groq', model: 'llama-3.3-70b-versatile' });
    expect(normalizeSelection({ provider: 'groq', model: 'llama-3.1-8b-instant' }, { ...DATA, selection_available: false })).toBeNull();
  });

  it('labels connection results and the simulated server default', () => {
    expect(connectionTone({ ok: true, kind: 'ok' })).toBe('green');
    expect(connectionTone({ ok: false, kind: 'rate_limit' })).toBe('amber');
    // Retryable failures are warnings; credential, permission and paid-model problems are errors.
    for (const kind of ['rate_limit', 'timeout', 'unavailable', 'server']) expect(connectionTone({ ok: false, kind })).toBe('amber');
    for (const kind of ['auth', 'permission', 'paid_blocked', 'not_configured', 'not_found', 'error', 'something-new']) {
      expect(connectionTone({ ok: false, kind })).toBe('red');
    }
    expect(connectionLabel('timeout')).toBe('Timed out');
    expect(connectionLabel('something-new')).toBe('Connection failed');
    expect(defaultLabel(DATA.default)).toContain('SIMULATED');
    expect(defaultLabel({ mode: 'real', provider: 'groq', model: 'm' })).toBe('Server default: groq/m');
  });
});

describe('ProviderPickerView', () => {
  it('lists providers, disables unconfigured ones and shows the free-tier badge, note and test button', () => {
    const out = html(<ProviderPickerView data={DATA} value={{ provider: 'groq', model: null }} onChange={() => {}} onTest={() => {}} />);
    expect(out).toContain('Server default: mock (SIMULATED, no real model)');
    expect(out).toMatch(/<option value="gemini" disabled="">Google Gemini \(not configured\)<\/option>/);
    expect(out).toContain('llama-3.1-8b-instant');
    expect(out).toContain('Free tier verified');
    expect(out).toContain('Free tier: rate limited');
    expect(out).toContain('Test connection');
  });

  it('renders connection outcomes and API text as plain text', () => {
    const ok = html(<ProviderPickerView data={DATA} value={{ provider: 'openrouter', model: null }} onChange={() => {}}
      test={{ provider: 'openrouter', ok: false, kind: 'rate_limit', message: '<script>x</script>', latency_ms: 12,
        model: 'meta-llama/llama-3.3-70b-instruct:free', free_tier: 'attested' }} />);
    expect(ok).toContain('Rate limited, try later');
    expect(ok).toContain('Free tier attested');
    expect(ok).not.toContain('<script>');
    expect(ok).not.toContain('<b>x</b>');
    const err = html(<ProviderPickerView data={DATA} value={{ provider: 'groq', model: null }} onChange={() => {}}
      testError="Too many connection tests. Try again in 30 s." />);
    expect(err).toContain('role="alert"');
  });

  it('hides a connection result once the selection (changed elsewhere) no longer matches it', () => {
    const test = { provider: 'groq', ok: true, kind: 'ok', message: '', latency_ms: 5, model: 'llama-3.3-70b-versatile', free_tier: 'verified' as const };
    const same = html(<ProviderPickerView data={DATA} value={{ provider: 'groq', model: 'llama-3.3-70b-versatile' }} onChange={() => {}} test={test} />);
    expect(same).toContain('Connected');
    const other = html(<ProviderPickerView data={DATA} value={{ provider: 'groq', model: 'llama-3.1-8b-instant' }} onChange={() => {}} test={test} />);
    expect(other).not.toContain('Connected');
  });

  it('keeps element ids unique when two pickers share a page, even with the same idPrefix', () => {
    const one = { data: DATA, value: { provider: 'groq', model: null }, onChange: () => {}, onTest: () => {} };
    const out = html(
      <div>
        <ProviderPickerView {...one} idPrefix="global-ai" compact />
        <ProviderPickerView {...one} idPrefix="global-ai" />
        <ProviderPickerView {...one} />
      </div>,
    );
    const ids = [...out.matchAll(/ id="([^"]+)"/g)].map((m) => m[1]);
    expect(ids).toHaveLength(6);
    expect(new Set(ids).size).toBe(6);
    // Every label still points at its own control.
    for (const target of [...out.matchAll(/ for="([^"]+)"/g)].map((m) => m[1])) expect(ids).toContain(target);
    expect(out.match(/Test connection to the selected provider/g)).toHaveLength(3);
  });

  it('shows a short default label in the compact header menu and keeps the full one as the tooltip', () => {
    const real = { mode: 'real' as const, provider: 'groq', model: 'openai/gpt-oss-120b' };
    expect(compactDefaultLabel(real, [{ key: 'groq', label: 'Groq' }])).toBe('Groq · gpt-oss-120b (default)');
    expect(compactDefaultLabel(real)).toBe('groq · gpt-oss-120b (default)');
    expect(compactDefaultLabel({ mode: 'mock', provider: 'mock', model: null })).toBe('Simulated (no real model)');
    const data = { ...DATA, default: real };
    const compact = html(<ProviderPickerView data={data} value={null} onChange={() => {}} compact />);
    expect(compact).toContain('gpt-oss-120b (default)</option>');
    expect(compact).toContain('title="Server default: groq/openai/gpt-oss-120b"');
    const full = html(<ProviderPickerView data={data} value={null} onChange={() => {}} />);
    expect(full).toContain('>Server default: groq/openai/gpt-oss-120b</option>');
  });

  it('explains when the server offers no selection, without any select', () => {
    const out = html(<ProviderPickerView data={{ ...DATA, selection_available: false }} value={null} onChange={() => {}} />);
    expect(out).toContain('not available on this server');
    expect(out).not.toContain('<select');
  });
});

describe('paused engineering jobs', () => {
  it('detects only resumable failed jobs', () => {
    expect(isPausedJob(job())).toBe(true);
    expect(isPausedJob(job({ checkpoint: null }))).toBe(false);
    expect(isPausedJob(job({ checkpoint: { failed_step: 'plan', resumable: false } }))).toBe(false);
    expect(isPausedJob(job({ status: 'running' }))).toBe(false);
    expect(pausedMessage(job().checkpoint!, 'Planning the implementation')).toContain('rate limited');
  });

  it('shows "Paused — choose a provider", the picker slot and Resume', () => {
    const out = html(<JobStatus job={job()} onRetry={() => {}} resumeControls={<span>PICKER</span>} />);
    expect(out).toContain('Paused — choose a provider');
    expect(out).toContain('Planning the implementation');
    expect(out).toContain('do not run again');
    expect(out).toContain('PICKER');
    expect(out).toContain('>Resume<');
    expect(out).not.toContain('Retry job');
  });

  it('keeps the plain retry for an ordinary failure', () => {
    const out = html(<JobStatus job={job({ checkpoint: null, error: 'boom' })} onRetry={() => {}} resumeControls={<span>PICKER</span>} />);
    expect(out).toContain('Retry job');
    expect(out).not.toContain('PICKER');
    expect(out).not.toContain('Paused');
  });
});

describe('engineering API selection fields', () => {
  it('merges the selection into plan/patch bodies and sends it on resume', async () => {
    const calls: { url: string; init: RequestInit }[] = [];
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      calls.push({ url, init });
      return new Response(JSON.stringify(job()), { status: 202, headers: { 'Content-Type': 'application/json' } });
    });
    const sel = { provider: 'groq', model: 'llama-3.1-8b-instant' };
    await engineeringApi.requestPlan('t1', { expected_version: 2, client_request_id: 'c' }, sel);
    await engineeringApi.retryJob('t1', 'j1', sel);
    await engineeringApi.retryJob('t1', 'j1');
    vi.unstubAllGlobals();
    expect(JSON.parse(String(calls[0]!.init.body))).toEqual({ expected_version: 2, client_request_id: 'c', ...sel });
    expect(calls[1]!.url).toContain('/engineering-tasks/t1/jobs/j1/retry');
    expect(JSON.parse(String(calls[1]!.init.body))).toEqual(sel);
    expect(calls[2]!.init.body).toBeUndefined();
  });
});
