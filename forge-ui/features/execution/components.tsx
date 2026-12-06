'use client';

import { useState } from 'react';

import { Badge, Button, EmptyState, ErrorState, LoadingState, formatDate } from '@/components/ui';
import { executionApi } from '@/features/execution/api';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { actionErrorMessage } from '@/lib/api';
import { newRequestId, type Task } from '@/lib/engineering';
import {
  applyGate,
  EXECUTION_POLL_MS,
  executionLabel,
  executionTone,
  formatUsage,
  isExecutionActive,
  isolationLabel,
  shortDigest,
  type Application,
  type Capabilities,
  type ExecutionJob,
  type LogLine,
  type Policy,
  type WorkingCopy,
} from '@/lib/execution';
import { shortSha } from '@/lib/github';

// ---- presentational (SSR-tested) ----------------------------------------------------------------------

export function SandboxStatus({ caps }: { caps: Capabilities }) {
  return (
    <div className="flex flex-col gap-2 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={caps.can_execute ? 'green' : 'amber'}>{caps.can_execute ? 'Sandbox available' : 'Execution BLOCKED'}</Badge>
        <span className="text-xs text-zinc-500">provider: {caps.provider}</span>
      </div>
      <p className="break-words">{caps.reason}</p>
      {caps.static_validation_only && (
        <p role="note" className="rounded-md bg-amber-50 px-3 py-2 text-amber-800 dark:bg-amber-950 dark:text-amber-200">
          Only static validation is supported. No repository code, tests, builds or package installs run anywhere.
        </p>
      )}
      <ul className="grid grid-cols-1 gap-1 text-xs sm:grid-cols-2">
        {caps.required_isolation.map((k) => (
          <li key={k} className="flex items-center gap-2">
            <Badge tone={caps.isolation[k] ? 'green' : 'neutral'}>{caps.isolation[k] ? 'enforced' : 'not available'}</Badge>
            {isolationLabel(k)}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function PolicySummary({ policy }: { policy: Policy }) {
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
      <dt className="text-zinc-500">Commands</dt><dd>{policy.commands.join(', ')}</dd>
      <dt className="text-zinc-500">Limits</dt>
      <dd>{policy.limits.timeout_s}s · {policy.limits.memory_mb} MB · {policy.limits.cpus} CPU · {policy.limits.pids} processes · {policy.disk_mb} MB disk</dd>
      <dt className="text-zinc-500">Network</dt><dd>{policy.network === 'none' ? 'disabled' : policy.network}</dd>
      <dt className="text-zinc-500">Dependencies</dt><dd>{policy.dependencies.install ? 'install allowed' : 'never installed'}</dd>
      <dt className="text-zinc-500">Environment</dt><dd>{policy.env.length ? policy.env.join(', ') : 'none'} (fixed values; no host variables)</dd>
      <dt className="text-zinc-500">Logs</dt><dd>at most {Math.round(policy.max_log_bytes / 1024)} KiB per job, secrets redacted</dd>
      <dt className="text-zinc-500">Version</dt><dd>{policy.version === 0 ? 'project default' : `v${policy.version}`}</dd>
    </dl>
  );
}

export function WorkingCopyView({ copy }: { copy: WorkingCopy | null }) {
  if (!copy) return <EmptyState title="No working copy">Applying an approved patch creates one from the patch's snapshot. The snapshot itself is never changed.</EmptyState>;
  return (
    <div className="flex flex-col gap-2 text-sm">
      <p>
        Working copy v{copy.version} of commit <code>{shortSha(copy.commit_sha)}</code> · created {formatDate(copy.created_at)}
      </p>
      <p className="text-xs text-zinc-500">Managed by ForgeOS: changed files are stored as an overlay on the immutable snapshot. Nothing is written to your repository.</p>
      {copy.files.length === 0 ? (
        <p className="text-zinc-500">Identical to the snapshot.</p>
      ) : (
        <ul className="flex flex-col gap-1">
          {copy.files.map((f) => (
            <li key={f.path} className="flex flex-wrap items-center gap-2">
              <Badge tone={f.deleted ? 'red' : 'indigo'}>{f.deleted ? 'deleted' : 'changed'}</Badge>
              <code className="break-all">{f.path}</code>
              {f.sha256 && <span className="font-mono text-xs text-zinc-500">{f.sha256.slice(0, 12)}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function ApplicationList({ applications, onRollback }: { applications: Application[]; onRollback?: (a: Application) => void }) {
  if (!applications.length) return <p className="text-sm text-zinc-500">No patch has been applied.</p>;
  return (
    <ul className="flex flex-col gap-2">
      {applications.map((a) => (
        <li key={a.id} className="rounded-md border border-zinc-200 p-3 text-sm dark:border-zinc-800">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={executionTone(a.status)}>{executionLabel(a.status)}</Badge>
            <span>patch v{a.patch_version} (plan v{a.plan_version})</span>
            <span className="font-mono text-xs text-zinc-500" title={a.patch_digest}>{shortDigest(a.patch_digest)}</span>
            <span className="text-xs text-zinc-500">{formatDate(a.created_at)}</span>
            {a.status === 'applied' && onRollback && <Button variant="secondary" onClick={() => onRollback(a)}>Roll back</Button>}
          </div>
          {a.error && <p className="mt-1 break-words text-red-700 dark:text-red-300">{a.error}</p>}
          {a.problems.length > 0 && (
            <ul className="mt-1 list-disc pl-5 text-xs text-red-700 dark:text-red-300">
              {a.problems.slice(0, 10).map((p, i) => <li key={i} className="break-all">{p.path}: {p.problem}</li>)}
            </ul>
          )}
          {a.checks.length > 0 && <p className="mt-1 text-xs text-zinc-500">Verified: {a.checks.map((c) => c.check.replace(/_/g, ' ')).join(', ')}</p>}
        </li>
      ))}
    </ul>
  );
}

export function JobList({ jobs, selected, onSelect, onCancel, onRetry }: {
  jobs: ExecutionJob[];
  selected?: string | null;
  onSelect: (id: string) => void;
  onCancel?: (j: ExecutionJob) => void;
  onRetry?: (j: ExecutionJob) => void;
}) {
  if (!jobs.length) return <p className="text-sm text-zinc-500">No execution jobs yet.</p>;
  return (
    <ul className="flex flex-col gap-2">
      {jobs.map((j) => (
        <li key={j.id} className={`rounded-md border p-3 text-sm ${j.id === selected ? 'border-indigo-400' : 'border-zinc-200 dark:border-zinc-800'}`}>
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={executionTone(j.status)}>{executionLabel(j.status)}</Badge>
            <span className="font-medium">{j.kind === 'test' ? `test: ${j.command_key}` : j.kind}</span>
            <Badge tone={j.executed_code ? 'indigo' : 'neutral'}>{j.executed_code ? 'code executed in sandbox' : 'no code executed'}</Badge>
            {j.cancel_requested && isExecutionActive(j.status) && <Badge tone="amber">cancelling</Badge>}
            <span className="text-xs text-zinc-500">{formatDate(j.created_at)} · attempt {j.attempts}</span>
          </div>
          {j.summary && <p className="mt-1 break-words">{j.summary}</p>}
          {j.error && j.error !== j.summary && <p className="mt-1 break-words text-red-700 dark:text-red-300">{j.error}</p>}
          <p className="mt-1 text-xs text-zinc-500">
            Resources: {formatUsage(j.resource_usage)}{j.exit_code != null && ` · exit code ${j.exit_code}`} · timeout {j.timeout_s}s
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            <Button variant="ghost" onClick={() => onSelect(j.id)}>Logs</Button>
            {onCancel && isExecutionActive(j.status) && !j.cancel_requested && <Button variant="ghost" onClick={() => onCancel(j)}>Cancel</Button>}
            {onRetry && ['failed', 'interrupted', 'timed_out'].includes(j.status) && j.kind !== 'test' && (
              <Button variant="ghost" onClick={() => onRetry(j)}>Retry</Button>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}

export function LogView({ lines }: { lines: LogLine[] }) {
  if (!lines.length) return <p className="text-sm text-zinc-500">No log lines.</p>;
  return (
    <pre tabIndex={0} aria-label="Execution log" className="max-h-80 overflow-auto rounded-md bg-zinc-950 p-3 text-xs text-zinc-100">
      {lines.map((l) => (
        <div key={l.seq} className={l.stream === 'stderr' ? 'text-red-300' : l.stream === 'system' ? 'text-indigo-300' : ''}>
          {l.message}
        </div>
      ))}
    </pre>
  );
}

// ---- container --------------------------------------------------------------------------------------------

export function ExecutionPanel({ task, patchDigest, onChanged }: { task: Task; patchDigest: string | null; onChanged: () => void }) {
  const caps = useApiData((signal) => executionApi.capabilities(signal), []);
  const policy = useApiData((signal) => executionApi.policy(task.project_id, signal), [task.project_id]);
  const copy = useApiData((signal) => executionApi.workingCopy(task.id, signal), [task.id]);
  const apps = useApiData((signal) => executionApi.applications(task.id, signal), [task.id]);
  const jobs = useApiData((signal) => executionApi.jobs(task.id, signal), [task.id]);
  const active = jobs.status === 'ready' && jobs.data.some((j) => isExecutionActive(j.status));
  const refresh = () => { copy.reload(); apps.reload(); jobs.reload(); };
  useInterval(refresh, EXECUTION_POLL_MS, active);
  const [selected, setSelected] = useState<string | null>(null);
  const logs = useApiData((signal) => (selected ? executionApi.logs(task.id, selected, signal) : Promise.resolve(null)),
    [task.id, selected, jobs.status === 'ready' ? jobs.data.find((j) => j.id === selected)?.status ?? '' : '']);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string>();
  const { pending, run } = useMutation();
  const editor = task.role === 'owner' || task.role === 'editor';

  async function act(fn: () => Promise<unknown>) {
    setError(undefined);
    const result = await run(fn);
    if (!result.ok) setError(actionErrorMessage(result.error));
    refresh();
    onChanged();
  }

  const gate = applyGate(task, copy.status === 'ready' ? copy.data : null, apps.status === 'ready' ? apps.data : []);
  const canExecute = caps.status === 'ready' && caps.data.can_execute;

  return (
    <div className="flex flex-col gap-6">
      <section>
        <h3 className="mb-2 text-sm font-semibold">Sandbox</h3>
        {caps.status === 'loading' && <LoadingState />}
        {caps.status === 'error' && <ErrorState message={caps.error.message} onRetry={caps.reload} />}
        {caps.status === 'ready' && <SandboxStatus caps={caps.data} />}
      </section>

      <section>
        <h3 className="mb-2 text-sm font-semibold">Apply the approved patch</h3>
        <p className="mb-2 text-xs text-zinc-500">
          Approval and application are separate. Applying writes the exact approved patch into a ForgeOS working copy after re-verifying the
          approval, fingerprint, base commit and freshness. It never changes your repository or GitHub.
        </p>
        {editor && !confirming && (
          <Button disabled={!gate.allowed || !patchDigest} onClick={() => setConfirming(true)}>Apply to working copy…</Button>
        )}
        {!gate.allowed && <ul className="mt-2 list-disc pl-5 text-xs text-zinc-500">{gate.reasons.map((r) => <li key={r}>{r}</li>)}</ul>}
        {confirming && patchDigest && (
          <div role="dialog" aria-label="Confirm application" className="mt-2 flex flex-col gap-2 rounded-md border border-amber-300 p-3 text-sm dark:border-amber-700">
            <p>
              Apply patch v{task.current_patch_version} with fingerprint <code title={patchDigest}>{shortDigest(patchDigest)}</code> to the working copy?
            </p>
            <div className="flex gap-2">
              <Button pending={pending} onClick={() => void act(async () => {
                await executionApi.apply(task.id, { patch_version: task.current_patch_version!, patch_digest: patchDigest, confirm: 'apply', client_request_id: newRequestId() });
                setConfirming(false);
              })}>Confirm and apply</Button>
              <Button variant="ghost" onClick={() => setConfirming(false)}>Cancel</Button>
            </div>
          </div>
        )}
        {error && <p role="alert" className="mt-2 text-sm text-red-600 dark:text-red-400">{error}</p>}
      </section>

      <section>
        <h3 className="mb-2 text-sm font-semibold">Working copy</h3>
        {copy.status === 'loading' && <LoadingState />}
        {copy.status === 'error' && <ErrorState message={copy.error.message} onRetry={copy.reload} />}
        {copy.status === 'ready' && <WorkingCopyView copy={copy.data} />}
        {copy.status === 'ready' && copy.data && editor && !copy.data.active_job && (
          <Button variant="ghost" className="mt-2" onClick={() => { if (window.confirm('Discard the working copy? The snapshot and history are kept.')) void act(() => executionApi.discardWorkingCopy(task.id)); }}>
            Discard working copy
          </Button>
        )}
      </section>

      <section>
        <h3 className="mb-2 text-sm font-semibold">Applications</h3>
        {apps.status === 'loading' && <LoadingState />}
        {apps.status === 'error' && <ErrorState message={apps.error.message} onRetry={apps.reload} />}
        {apps.status === 'ready' && (
          <ApplicationList applications={apps.data}
            onRollback={editor ? (a) => { if (window.confirm(`Roll back patch v${a.patch_version}? Refused if the working copy changed since.`)) void act(() => executionApi.rollback(task.id, a.id)); } : undefined} />
        )}
      </section>

      <section>
        <h3 className="mb-2 text-sm font-semibold">Tests</h3>
        {policy.status === 'ready' && <PolicySummary policy={policy.data} />}
        {editor && policy.status === 'ready' && (
          <div className="mt-2 flex flex-wrap gap-2">
            {policy.data.commands.map((c) => (
              <Button key={c} variant="secondary" disabled={!canExecute} title={canExecute ? undefined : 'Execution is BLOCKED: no validated sandbox'}
                onClick={() => void act(() => executionApi.run(task.id, { command: c, client_request_id: newRequestId() }))}>
                Run {c}
              </Button>
            ))}
          </div>
        )}
        {!canExecute && <p className="mt-2 text-xs text-zinc-500">Tests can't run: execution is BLOCKED. The validation tab shows the static checks and the test plan (not executed).</p>}
      </section>

      <section>
        <h3 className="mb-2 text-sm font-semibold">Execution jobs</h3>
        {jobs.status === 'loading' && <LoadingState />}
        {jobs.status === 'error' && <ErrorState message={jobs.error.message} onRetry={jobs.reload} />}
        {jobs.status === 'ready' && (
          <JobList jobs={jobs.data} selected={selected} onSelect={setSelected}
            onCancel={editor ? (j) => void act(() => executionApi.cancel(task.id, j.id)) : undefined}
            onRetry={editor ? (j) => void act(() => executionApi.retry(task.id, j.id)) : undefined} />
        )}
        {selected && logs.status === 'ready' && logs.data && <div className="mt-3"><LogView lines={logs.data.logs} /></div>}
      </section>
    </div>
  );
}
