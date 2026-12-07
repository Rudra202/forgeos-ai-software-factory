import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

import { AI_MODES, NO_TRACE_TEXT, aiModeOf, runsWithText } from '../lib/agents';
import type { ProvidersResponse } from '../lib/aiProviders';
import type { Agent, AgentActivity } from '../lib/api';
import { stepTrace, traceLine } from '../lib/runs';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: vi.fn() }) }));

const { AgentAiSummary } = await import('../features/agents/components');
const { AgentCard } = await import('../features/catalog/components');
const { StepTraceLine } = await import('../features/runs/components');
const { ProviderPickerView } = await import('../features/ai/components');

const html = (node: React.ReactElement) => renderToStaticMarkup(node);

const agent = (o: Partial<Agent> = {}): Agent => ({
  key: 'security_auditor', name: 'Security Auditor', description: 'Audits changes', capabilities: ['security'],
  required_tools: [], version: '1', ai_mode: 'model', ...o,
});

const PROVIDERS: ProvidersResponse = {
  selection_available: true,
  default: { mode: 'mock', provider: 'mock', model: null },
  providers: [{ key: 'groq', label: 'Groq', configured: true, models: ['llama-3.3-70b-versatile'],
    default_model: 'llama-3.3-70b-versatile', free_tier: 'verified', note: 'Rate limited free tier' }],
};

const ACTIVITY = (recorded: boolean): AgentActivity => ({
  window_days: 7, source: 'workflow_runs', generated_at: '2026-12-07T10:00:00Z',
  agents: recorded ? [{ agent_key: 'security_auditor', active: [], counts: { succeeded: 2 }, last_activity_at: '2026-12-07T09:00:00Z' }] : [],
});

describe('agent AI mode', () => {
  it('comes only from the registry field, never guessed', () => {
    expect(aiModeOf(agent())).toBe(AI_MODES.model);
    expect(aiModeOf(agent({ ai_mode: 'runner' }))!.label).toBe('No model');
    expect(aiModeOf(agent({ ai_mode: undefined }))).toBeNull();
  });

  it('labels "Runs with" as the current selection or the server default, and omits it for runners', () => {
    expect(runsWithText(agent(), { provider: 'groq', model: 'llama-3.3-70b-versatile' }, PROVIDERS))
      .toBe('Runs with: Groq · llama-3.3-70b-versatile (your current selection)');
    expect(runsWithText(agent(), null, PROVIDERS)).toBe('Runs with: mock (SIMULATED, no real model) (server default)');
    expect(runsWithText(agent({ ai_mode: 'runner' }), null, PROVIDERS)).toBeNull();
    expect(runsWithText(agent({ ai_mode: undefined }), null, PROVIDERS)).toBeNull();
    expect(runsWithText(agent(), null, null)).toContain('loading');
  });

  it('shows the mode on cards and the AI panel without fabricating traces', () => {
    expect(html(<AgentCard agent={agent({ ai_mode: 'model_reasoning' })} />)).toContain('Evidence + model reasoning');
    expect(html(<AgentCard agent={agent({ ai_mode: undefined })} />)).not.toContain('Model-native');
    const none = html(<AgentAiSummary agent={agent()} activity={{ status: 'ready', data: ACTIVITY(false) }} runsWith="Runs with: X (your current selection)" />);
    expect(none).toContain(NO_TRACE_TEXT);
    expect(none).toContain('your current selection');
    const seen = html(<AgentAiSummary agent={agent()} activity={{ status: 'ready', data: ACTIVITY(true) }} runsWith={null} />);
    expect(seen).toContain('shown on each run step');
    expect(seen).not.toContain(NO_TRACE_TEXT);
    const runner = html(<AgentAiSummary agent={agent({ ai_mode: 'runner' })} activity={{ status: 'loading' }} runsWith={null} />);
    expect(runner).toContain('Never calls a model');
    expect(runner).not.toContain(NO_TRACE_TEXT);
    expect(html(<AgentAiSummary agent={agent({ ai_mode: undefined })} activity={{ status: 'loading' }} runsWith={null} />))
      .toContain('does not report');
  });
});

describe('where the selection applies', () => {
  it('says workflow runs use the server default, and shows the picker with its scope on model agents only', async () => {
    const { SELECTION_SCOPE_NOTE, workflowRunsProviderText } = await import('../lib/aiProviders');
    expect(workflowRunsProviderText(PROVIDERS)).toBe('Workflow runs use the server default: mock (SIMULATED, no real model).');
    expect(workflowRunsProviderText(null)).toContain('server default');
    const withPicker = html(<AgentAiSummary agent={agent()} activity={{ status: 'loading' }} runsWith={null} picker={<span>PICKER</span>} />);
    expect(withPicker).toContain('PICKER');
    expect(withPicker).toContain(SELECTION_SCOPE_NOTE);
    const runner = html(<AgentAiSummary agent={agent({ ai_mode: 'runner' })} activity={{ status: 'loading' }} runsWith={null} picker={<span>PICKER</span>} />);
    expect(runner).not.toContain('PICKER');
  });
});

describe('run step traces', () => {
  it('reads model-native traces and reasoning traces as recorded, and nothing otherwise', () => {
    const prompted = stepTrace({ verdict: 'ok', provider: 'groq', model: 'm', simulated: false,
      trace: { trace_id: 'abc123', duration_ms: 1500, usage: { input_tokens: 10, output_tokens: 5 } } });
    expect(prompted).toMatchObject({ status: 'succeeded', provider: 'groq', model: 'm', simulated: false, traceId: 'abc123', tokens: 15 });
    expect(traceLine(prompted!)).toBe('groq · m · 1.5 s · 15 tokens');
    const failed = stepTrace({ reasoning: { status: 'failed', provider: 'groq', model: null, error_kind: 'rate_limit', retryable: true } });
    expect(failed).toMatchObject({ status: 'failed', errorKind: 'rate_limit', retryable: true });
    expect(stepTrace({ summary: 'deterministic' })).toBeNull();
    expect(stepTrace(null)).toBeNull();
  });

  it('labels real, simulated and failed model calls distinctly', () => {
    expect(html(<StepTraceLine output={{ provider: 'groq', model: 'm', simulated: false, trace: { trace_id: 't1' } }} />)).toContain('Real model output');
    expect(html(<StepTraceLine output={{ provider: 'mock', model: 'mock-1', simulated: true }} />)).toContain('Simulated (mock AI)');
    const failed = html(<StepTraceLine output={{ trace: { status: 'failed', error_kind: 'timeout', retryable: true } }} />);
    expect(failed).toContain('Model call failed (timeout)');
    expect(failed).toContain('retryable');
    expect(html(<StepTraceLine output={{ summary: 'x' }} />)).toBe('');
  });
});

describe('compact ProviderPicker', () => {
  it('fits one line: hidden labels, short tier badge, note as tooltip, "Test" button', () => {
    const out = html(<ProviderPickerView data={PROVIDERS} value={{ provider: 'groq', model: null }} onChange={() => {}} onTest={() => {}} compact />);
    expect(out).toContain('class="sr-only">AI provider');
    expect(out).toContain('Free · verified');
    expect(out).toContain('title="Rate limited free tier"');
    expect(out).toContain('>Test<');
    expect(out).not.toContain('<p class="text-xs text-fg-muted">Rate limited free tier</p>');
  });
});
