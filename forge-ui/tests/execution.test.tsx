import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

import type { Task } from '../lib/engineering';
import { applyGate, executionLabel, formatUsage, shortDigest, type Capabilities, type ExecutionJob, type WorkingCopy } from '../lib/execution';

vi.mock('@/features/auth/AuthProvider', () => ({ useAuth: () => ({ handleUnauthorized: vi.fn() }) }));
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: vi.fn() }) }));

const { ApplicationList, JobList, LogView, PolicySummary, SandboxStatus, WorkingCopyView } = await import('../features/execution/components');
const html = (node: React.ReactElement) => renderToStaticMarkup(node);

const decision = { id: 'd', decision: 'approved' as const, plan_version: 1, patch_version: 2, patch_digest: 'a'.repeat(64), comment: '',
  decided_by: 'u', decided_at: '', invalidated_at: null, invalidated_reason: null };
const task = (o: Partial<Task> = {}) => ({ status: 'approved', role: 'editor', project_status: 'active', decision, current_patch_version: 2, ...o }) as Task;

describe('apply gate (approval is not application)', () => {
  it('allows applying only an approved, current patch with nothing applied or running', () => {
    expect(applyGate(task(), null, [])).toEqual({ allowed: true, reasons: [] });
    expect(applyGate(task({ status: 'awaiting_approval', decision: null }), null, []).reasons).toContain('Approve the current patch first');
    expect(applyGate(task({ role: 'viewer' }), null, []).allowed).toBe(false);
    expect(applyGate(task({ current_patch_version: 3 }), null, []).reasons).toContain('The approval is for another patch version');
    expect(applyGate(task(), { id: 'w', active_job: { id: 'j' } as ExecutionJob }, []).reasons).toContain('A job is running on the working copy');
    expect(applyGate(task(), { id: 'w', active_job: null }, [{ status: 'applied', working_copy_id: 'w' }]).allowed).toBe(false);
    // A discarded copy's application is history and doesn't block a fresh working copy.
    expect(applyGate(task(), { id: 'w2', active_job: null }, [{ status: 'applied', working_copy_id: 'w' }]).allowed).toBe(true);
    expect(applyGate(task(), null, [{ status: 'applied', working_copy_id: 'w' }]).allowed).toBe(true);
    expect(applyGate(task({ project_status: 'archived' }), null, []).allowed).toBe(false);
  });

  it('formats fingerprints, statuses and usage', () => {
    expect(shortDigest('ab'.repeat(32))).toBe('abababab…abababab');
    expect(executionLabel('blocked')).toBe('BLOCKED');
    expect(executionLabel('timed_out')).toBe('timed out');
    expect(formatUsage({ duration_ms: 12, files: 3 })).toBe('12 ms · 3 file(s)');
    expect(formatUsage({})).toBe('not recorded');
  });
});

describe('execution components show the real state', () => {
  const blocked: Capabilities = {
    provider: 'disabled', available: false, validated: false, can_execute: false, static_validation_only: true,
    reason: 'Code execution is disabled: no validated sandbox runtime is configured.',
    isolation: { filesystem: false, network: false }, required_isolation: ['filesystem', 'network'],
  };

  it('says execution is BLOCKED and only static validation is supported', () => {
    const out = html(<SandboxStatus caps={blocked} />);
    expect(out).toContain('Execution BLOCKED');
    expect(out).toContain('Only static validation is supported');
    expect(out).toContain('not available');
    expect(out).not.toContain('Sandbox available');
  });

  it('summarises the policy without host details', () => {
    const out = html(<PolicySummary policy={{ version: 0, commands: ['pytest'], available_commands: ['pytest'], disk_mb: 512, max_log_bytes: 262144,
      network: 'none', env: ['CI'], allowed_env: ['CI'], limits: { timeout_s: 300, memory_mb: 1024, cpus: 1, pids: 256, network: false },
      dependencies: { install: false, allow_install_scripts: false, require_lockfile: true, registries: [] } }} />);
    expect(out).toContain('disabled');
    expect(out).toContain('never installed');
    expect(out).toContain('project default');
  });

  it('shows the working copy as an overlay, never as the repository', () => {
    const copy: WorkingCopy = { id: 'w', snapshot_id: 's', commit_sha: 'c'.repeat(40), status: 'active', version: 2, created_at: '', updated_at: '',
      active_job: null, files: [{ path: 'app/<x>.py', deleted: false, sha256: 'f'.repeat(64), size: 10, application_id: 'a' }] };
    const out = html(<WorkingCopyView copy={copy} />);
    expect(out).toContain('Nothing is written to your repository');
    expect(out).toContain('app/&lt;x&gt;.py');
    expect(html(<WorkingCopyView copy={null} />)).toContain('snapshot itself is never changed');
  });

  it('labels jobs honestly: blocked, no code executed, retry only for safe kinds', () => {
    const job = (o: Partial<ExecutionJob>): ExecutionJob => ({ id: 'j', kind: 'test', status: 'blocked', command_key: 'pytest', timeout_s: 300,
      cancel_requested: false, executed_code: false, exit_code: null, resource_usage: {}, log_bytes: 0, attempts: 1, error: null,
      summary: 'Execution BLOCKED: no sandbox', application_id: null, rollback_id: null, created_at: '', started_at: null, finished_at: null, ...o });
    const out = html(<JobList jobs={[job({}), job({ id: 'k', kind: 'apply', status: 'interrupted' })]} onSelect={() => {}} onRetry={() => {}} onCancel={() => {}} />);
    expect(out).toContain('BLOCKED');
    expect(out).toContain('no code executed');
    expect(out).not.toContain('code executed in sandbox');
    expect(out.match(/>Retry</g)?.length).toBe(1);
    expect(html(<JobList jobs={[job({ status: 'running' })]} onSelect={() => {}} onCancel={() => {}} />)).toContain('Cancel');
  });

  it('lists applications with refusals and offers rollback only for applied ones', () => {
    const app = { id: 'a', working_copy_id: 'w', plan_version: 1, patch_version: 2, patch_digest: 'a'.repeat(64), approval_id: 'd',
      status: 'failed' as const, error: 'The patch is stale', problems: [{ path: 'x.py', problem: 'changed' }], checks: [], created_at: '',
      applied_at: null, rolled_back_at: null };
    const out = html(<ApplicationList applications={[app, { ...app, id: 'b', status: 'applied', error: null, problems: [] }]} onRollback={() => {}} />);
    expect(out).toContain('The patch is stale');
    expect(out.match(/Roll back/g)?.length).toBe(1);
  });

  it('renders logs as inert text', () => {
    const out = html(<LogView lines={[{ seq: 1, stream: 'stdout', message: '<img src=x onerror=alert(1)>', created_at: '' }]} />);
    expect(out).not.toContain('<img');
    expect(out).toContain('&lt;img');
  });
});
