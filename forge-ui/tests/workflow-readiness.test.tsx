import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

import type { Platform } from '../lib/api';
import { NO_SNAPSHOT_REASON, planBlockedReason, type Patch, type Task } from '../lib/engineering';
import { applyGate, type Capabilities } from '../lib/execution';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: vi.fn() }) }));

const { SnapshotNotice, ApprovalPanel } = await import('../features/engineering/components');
const { PlatformDetails } = await import('../features/catalog/components');
const { ApplicationList, SandboxStatus } = await import('../features/execution/components');
const html = (node: React.ReactElement) => renderToStaticMarkup(node);

const platform = (o: Partial<Platform> = {}): Platform => ({
  llm_provider: 'mock', llm_simulated: true, llm_fallback_reason: null, llm_requested: 'mock', llm_model: null,
  ai_patch_generation: false, decision_engine: 'rules', decision_simulated: false, decision_fallback_reason: null,
  execution_mode: 'disabled', executes_code: false, execution_note: 'No code is executed.', ...o,
});

const patch = (o: Partial<Patch> = {}): Patch => ({
  version: 2, plan_version: 1, parent_version: 1, generator: 'placeholder', simulated: true, summary: 's', digest: 'd'.repeat(64),
  base_commit_sha: 'a'.repeat(40), review_status: 'completed', created_at: '', current: true, file_count: 1, additions: 1, deletions: 0,
  notes: [], rejected: [], files: [],
  validation: [{ kind: 'patch_integrity', status: 'passed' }, { kind: 'path_policy', status: 'passed' }] as Patch['validation'],
  review_counts: {}, freshness: { status: 'current', reason: 'ok', conflicts: [] }, ...o,
});
const task = (o: Partial<Task> = {}) => ({ id: 't', status: 'awaiting_approval', role: 'editor', project_status: 'active',
  current_plan_version: 1, current_patch_version: 2, decision: null, snapshot_available: true, ...o }) as Task;

describe('repository snapshot availability', () => {
  it('explains that planning is unavailable without a completed snapshot', () => {
    expect(planBlockedReason({ snapshot_available: false })).toBe(NO_SNAPSHOT_REASON);
    const out = html(<SnapshotNotice task={{ snapshot_available: false }} />);
    expect(out).toContain('no completed repository snapshot');
    expect(out).toContain('Planning is unavailable');
  });

  it('shows nothing and allows planning when a snapshot exists (or the API did not say)', () => {
    expect(planBlockedReason({ snapshot_available: true })).toBeNull();
    expect(planBlockedReason({})).toBeNull();
    expect(html(<SnapshotNotice task={{ snapshot_available: true }} />)).toBe('');
  });
});

describe('AI provider status is labelled honestly', () => {
  it('labels the default mock provider as simulated and patch generation as off', () => {
    const out = html(<PlatformDetails p={platform()} />);
    expect(out).toContain('Simulated — no real AI');
    expect(out).toContain('Off — patches are labelled placeholders');
    expect(out).not.toContain('Live');
  });

  it('shows why a requested real provider is unavailable and never claims a model', () => {
    const out = html(<PlatformDetails p={platform({ llm_requested: 'anthropic', ai_patch_generation: true,
      llm_fallback_reason: "FORGE_LLM_API_KEY is not set; using the mock provider" })} />);
    expect(out).toContain('Mock in use: FORGE_LLM_API_KEY is not set');
    expect(out).toContain('On — mock provider, simulated');
    expect(out).not.toContain('Model');
  });

  it('shows a live provider with its model', () => {
    const out = html(<PlatformDetails p={platform({ llm_provider: 'anthropic', llm_simulated: false, llm_requested: 'anthropic',
      llm_model: 'claude-opus-5-5', ai_patch_generation: true })} />);
    expect(out).toContain('Live');
    expect(out).toContain('claude-opus-5-5');
    expect(out).not.toContain('Simulated');
  });
});

describe('approval, application and rollback are separate', () => {
  it('the approval panel approves only; it offers no apply action', () => {
    const out = html(<ApprovalPanel task={task()} patch={patch()} onDecided={() => {}} />);
    expect(out).toContain('Approve');
    expect(out).toContain('nothing is applied to the repository');
    expect(out).not.toMatch(/>Apply/);
  });

  it('cannot approve (and so cannot apply) a patch whose integrity check failed', () => {
    const failed = patch({ validation: [{ kind: 'patch_integrity', status: 'failed' }, { kind: 'path_policy', status: 'passed' }] as Patch['validation'] });
    const out = html(<ApprovalPanel task={task()} patch={failed} onDecided={() => {}} />);
    expect(out).toMatch(/<button[^>]*disabled[^>]*>Approve/);
    expect(applyGate(task(), null, []).reasons).toContain('Approve the current patch first');
  });

  it('offers no rollback for an application refused by integrity checks', () => {
    const refused = { id: 'a', working_copy_id: 'w', plan_version: 1, patch_version: 2, patch_digest: 'a'.repeat(64), approval_id: 'd',
      status: 'failed' as const, error: 'Stored base content does not match its recorded hash', problems: [{ path: 'x.py', problem: 'hash mismatch' }],
      checks: [], created_at: '', applied_at: null, rolled_back_at: null };
    const out = html(<ApplicationList applications={[refused]} onRollback={() => {}} />);
    expect(out).toContain('does not match its recorded hash');
    expect(out).not.toContain('Roll back');
  });
});

describe('sandbox execution', () => {
  it('is shown as BLOCKED with the reason when no validated sandbox exists', () => {
    const caps: Capabilities = { provider: 'disabled', available: false, validated: false, can_execute: false, static_validation_only: true,
      reason: 'Code execution is disabled: no validated sandbox runtime is configured.', isolation: { filesystem: false, network: false },
      required_isolation: ['filesystem', 'network'] };
    const out = html(<SandboxStatus caps={caps} />);
    expect(out).toContain('Execution BLOCKED');
    expect(out).toContain('no validated sandbox runtime');
  });
});
