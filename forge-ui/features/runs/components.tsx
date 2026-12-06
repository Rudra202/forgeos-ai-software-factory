'use client';

import Link from 'next/link';
import { useState, type FormEvent, type ReactNode, type Ref } from 'react';

import { Badge, Button, Card, EmptyState, ErrorState, FormError, LoadingState, TextArea, formatDate } from '@/components/ui';
import { useMutation } from '@/hooks/useApiData';
import { actionErrorMessage, type RunDetail, type RunEvent, type RunStep, type RunSummary, type Workflow } from '@/lib/api';
import type { DisplayField } from '@/lib/runs';
import {
  canActOnRuns,
  canRetry,
  retryLimitReached,
  formatDuration,
  inputFields,
  outputFields,
  retrySummary,
  runStatusLabel,
  runStatusTone,
  stepStatusLabel,
  stepStatusTone,
} from '@/lib/runs';

import { runsApi } from './api';

export function RunStatusBadge({ status }: { status: RunSummary['status'] }) {
  return <Badge tone={runStatusTone(status)}>{runStatusLabel(status)}</Badge>;
}

/**
 * Screen-reader announcement of the run status. The text only changes when the status does, so polling
 * re-renders announce nothing; live regions also stay silent about their initial content.
 */
export function RunStatusAnnouncer({ status }: { status: RunSummary['status'] }) {
  return (
    <p role="status" aria-live="polite" className="sr-only">
      Run status: {runStatusLabel(status)}
    </p>
  );
}

/** The run page heading; programmatically focusable so focus has somewhere to go after an action removes its button. */
export function RunTitle({ children, ref }: { children: ReactNode; ref?: Ref<HTMLHeadingElement> }) {
  return (
    <h1 ref={ref} tabIndex={-1} className="text-2xl font-semibold tracking-tight focus:outline-none">
      {children}
    </h1>
  );
}

export function SimulatedBadge({ simulated }: { simulated: boolean }) {
  return simulated ? <Badge tone="amber">Simulated (mock AI)</Badge> : <Badge tone="green">Real AI output</Badge>;
}

// ---- start ---------------------------------------------------------------------------------------

export function StartRunForm({
  projectId,
  workflows,
  initialTask = '',
  initialWorkflow,
  onStarted,
}: {
  projectId: string;
  workflows: Workflow[];
  initialTask?: string;
  initialWorkflow?: string;
  onStarted: (run: RunDetail) => void;
}) {
  const [workflowKey, setWorkflowKey] = useState(initialWorkflow ?? workflows[0]?.key ?? '');
  const [task, setTask] = useState(initialTask);
  const [error, setError] = useState<string>();
  const { pending, run } = useMutation();
  const selected = workflows.find((w) => w.key === workflowKey);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const trimmed = task.trim();
    if (trimmed.length < 3) return setError('Describe the task (at least 3 characters)');
    if (trimmed.length > 10000) return setError('Task is too long (max 10,000 characters)');
    setError(undefined);
    const result = await run(() => runsApi.start(projectId, { workflow_key: workflowKey, task: trimmed }));
    if (result.ok) onStarted(result.data);
    else setError(actionErrorMessage(result.error)); // task and workflow stay as typed
  }

  if (workflows.length === 0) return <EmptyState title="No workflows registered" />;

  return (
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-3">
      <FormError message={error} />
      <div className="flex flex-col gap-1">
        <label htmlFor="workflow" className="text-sm font-medium text-zinc-700 dark:text-zinc-300">
          Workflow
        </label>
        <select
          id="workflow"
          value={workflowKey}
          onChange={(e) => setWorkflowKey(e.target.value)}
          className="rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900"
        >
          {workflows.map((w) => (
            <option key={w.key} value={w.key}>
              {w.name}
            </option>
          ))}
        </select>
        {selected && (
          <p className="text-xs text-zinc-500">
            {selected.steps.map((s) => s.title).join(' → ')}
            {selected.steps.some((s) => s.requires_approval) && ' · pauses for human approval'}
          </p>
        )}
      </div>
      <TextArea id="task" label="Developer task" rows={4} value={task} onChange={(e) => setTask(e.target.value)} placeholder="e.g. Add rate limiting to the login endpoint" />
      <div>
        <Button type="submit" pending={pending}>
          Start workflow
        </Button>
      </div>
    </form>
  );
}

// ---- history -------------------------------------------------------------------------------------

export function RunList({
  runs,
  hasMore = false,
  loadingOlder = false,
  olderError,
  onLoadOlder,
}: {
  runs: RunSummary[];
  hasMore?: boolean;
  loadingOlder?: boolean;
  olderError?: string;
  onLoadOlder?: () => void;
}) {
  if (runs.length === 0) return <EmptyState title="No runs yet">Start a workflow above to see its progress here.</EmptyState>;
  return (
    <div className="flex flex-col gap-3">
      <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
        {runs.map((r) => (
          <li key={r.id}>
            <Link href={`/runs/${r.id}`} className="flex flex-wrap items-center justify-between gap-2 px-1 py-3 hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium">{r.task}</p>
                <p className="text-xs text-zinc-500">
                  <code>{r.workflow_key}</code> · {formatDate(r.created_at)} · {formatDuration(r.started_at, r.finished_at)}
                </p>
              </div>
              <div className="flex items-center gap-2">
                {r.retry_count > 0 && <Badge>retried {r.retry_count}×</Badge>}
                {r.provider_simulated && <Badge tone="amber">mock</Badge>}
                <RunStatusBadge status={r.status} />
              </div>
            </Link>
          </li>
        ))}
      </ul>
      {olderError && <ErrorState message={olderError} onRetry={onLoadOlder} />}
      {hasMore && onLoadOlder && !olderError && (
        <div>
          <Button variant="secondary" pending={loadingOlder} onClick={onLoadOlder}>
            Load older runs
          </Button>
        </div>
      )}
    </div>
  );
}

// ---- timeline ------------------------------------------------------------------------------------

function FieldList({ fields }: { fields: DisplayField[] }) {
  return (
    <dl className="mt-2 flex flex-col gap-3 text-sm">
      {fields.map((f) => (
        <div key={f.key}>
          <dt className="text-xs font-semibold uppercase tracking-wide text-zinc-500">{f.label}</dt>
          <dd className="mt-1">
            {Array.isArray(f.value) ? (
              f.value.length ? (
                <ul className="list-disc space-y-1 pl-5">
                  {f.value.map((v, i) => (
                    <li key={i} className="whitespace-pre-wrap break-words">{v}</li>
                  ))}
                </ul>
              ) : (
                <span className="text-zinc-500">None</span>
              )
            ) : (
              <p className="whitespace-pre-wrap break-words">{f.value}</p>
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** Inputs (params + earlier results received) beside the agent's output, rendered the same way. */
function StepDetail({ step }: { step: RunStep }) {
  const inputs = inputFields(step.input);
  const outputs = outputFields(step.output);
  if (inputs.length === 0 && outputs.length === 0) return null;
  return (
    <div className="mt-3 grid gap-4 md:grid-cols-2">
      {inputs.length > 0 && (
        <section aria-label="Inputs">
          <h3 className="text-xs font-semibold text-zinc-700 dark:text-zinc-300">Inputs</h3>
          <FieldList fields={inputs} />
        </section>
      )}
      {outputs.length > 0 && (
        <section aria-label="Output">
          <h3 className="text-xs font-semibold text-zinc-700 dark:text-zinc-300">Output</h3>
          <FieldList fields={outputs} />
        </section>
      )}
    </div>
  );
}

function StepItem({ step, agentName }: { step: RunStep; agentName: string }) {
  const [open, setOpen] = useState(step.status === 'awaiting_approval' || step.status === 'failed');
  const hasDetail = Boolean(step.input || step.output);
  return (
    <li className="relative pl-8">
      <span
        className={`absolute left-0 top-1 flex h-5 w-5 items-center justify-center rounded-full text-[10px] font-bold text-white ${
          { green: 'bg-emerald-500', red: 'bg-red-500', amber: 'bg-amber-500', indigo: 'bg-indigo-500 animate-pulse', neutral: 'bg-zinc-400' }[
            stepStatusTone(step.status)
          ]
        }`}
        aria-hidden
      >
        {step.position + 1}
      </span>
      <div className="rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="font-medium">{step.title}</p>
            <p className="text-xs text-zinc-500">
              {agentName} · {formatDuration(step.started_at, step.finished_at)}
              {step.attempts > 1 && <span className="ml-1 font-medium text-amber-600">· {step.attempts} attempts</span>}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {step.requires_approval && <Badge>approval gate</Badge>}
            {step.output && step.simulated && <Badge tone="amber">mock</Badge>}
            <Badge tone={stepStatusTone(step.status)}>{stepStatusLabel(step.status)}</Badge>
          </div>
        </div>
        {step.summary && <p className="mt-2 text-sm text-zinc-700 dark:text-zinc-300">{step.summary}</p>}
        {step.error && (
          <p className="mt-2 rounded bg-red-50 px-2 py-1 text-sm text-red-700 dark:bg-red-950 dark:text-red-300">{step.error}</p>
        )}
        {hasDetail && (
          <button
            type="button"
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
            aria-controls={`step-${step.id}-detail`}
            className="mt-2 text-xs font-medium text-indigo-600 hover:underline"
          >
            {open ? 'Hide inputs and output' : 'Show inputs and output'}
          </button>
        )}
        {hasDetail && <div id={`step-${step.id}-detail`}>{open && <StepDetail step={step} />}</div>}
      </div>
    </li>
  );
}

export function RunTimeline({ run, agentNames }: { run: RunDetail; agentNames: Record<string, string> }) {
  return (
    <ol className="flex flex-col gap-3">
      {run.steps.map((s) => (
        <StepItem key={s.id} step={s} agentName={agentNames[s.agent_key] ?? s.agent_key} />
      ))}
    </ol>
  );
}

// ---- approval ------------------------------------------------------------------------------------

export function ApprovalPanel({
  run,
  onDecided,
  projectArchived = false,
}: {
  run: RunDetail;
  onDecided: (run: RunDetail) => void;
  /** Archived projects cannot resume runs (the API answers 409 to approve); reject or cancel still work. */
  projectArchived?: boolean;
}) {
  const step = run.steps.find((s) => s.status === 'awaiting_approval');
  const [comment, setComment] = useState('');
  const [error, setError] = useState<string>();
  const { pending, run: mutate } = useMutation();
  if (!step || run.status !== 'waiting_for_approval') return null;
  const canDecide = canActOnRuns(run.role);

  async function decide(approve: boolean) {
    if (!approve && !comment.trim()) return setError('Add a comment explaining the rejection');
    setError(undefined);
    const body = { step_key: step!.step_key, comment: comment.trim() };
    const result = await mutate(() => (approve ? runsApi.approve(run.id, body) : runsApi.reject(run.id, body)));
    if (result.ok) onDecided(result.data);
    else setError(actionErrorMessage(result.error)); // the comment is kept for another try
  }

  return (
    <Card title="Human approval required" className="border-amber-300 dark:border-amber-800">
      <p className="text-sm text-zinc-600 dark:text-zinc-400">
        Review the output of <strong>{step.title}</strong> above. The workflow continues only after a project editor or owner
        approves. Agents cannot approve their own work.
      </p>
      {run.steps.some((s) => s.simulated) && (
        <p className="mt-2 text-sm text-amber-700 dark:text-amber-300">Note: this run used the mock AI provider — outputs are simulated.</p>
      )}
      {canDecide ? (
        <div className="mt-4 flex flex-col gap-3">
          {projectArchived && (
            <p className="text-sm text-amber-700 dark:text-amber-300">This project is archived, so the run cannot resume. Reject or cancel it instead.</p>
          )}
          <TextArea id="approval-comment" label="Comment (required to reject)" value={comment} onChange={(e) => setComment(e.target.value)} error={error} />
          <div className="flex flex-wrap gap-2">
            {!projectArchived && (
              <Button pending={pending} onClick={() => decide(true)}>
                Approve and continue
              </Button>
            )}
            <Button variant="danger" disabled={pending} onClick={() => decide(false)}>
              Reject
            </Button>
          </div>
        </div>
      ) : (
        <p className="mt-3 text-sm text-zinc-500">You have viewer access; an editor or owner must decide.</p>
      )}
    </Card>
  );
}

/** "Retried N times (last <time>)" for runs resumed with Retry; nothing otherwise. */
export function RetryHistoryNote({ run }: { run: Pick<RunSummary, 'retry_count' | 'last_retried_at'> }) {
  const summary = retrySummary(run.retry_count);
  if (!summary) return null;
  return (
    <p className="text-xs text-zinc-500">
      {summary}
      {run.last_retried_at && ` (last ${formatDate(run.last_retried_at)})`}
    </p>
  );
}

// ---- retry ---------------------------------------------------------------------------------------

/** Retry a failed run in place: resumes from the failed step. Rendered only for failed runs and editors/owners. */
export function RetryRunButton({
  run,
  onRetried,
  projectArchived = false,
}: {
  run: RunDetail;
  onRetried: (run: RunDetail) => void;
  /** The API refuses to retry runs of archived projects (409). */
  projectArchived?: boolean;
}) {
  const [error, setError] = useState<string>();
  const { pending, run: mutate } = useMutation();
  if (projectArchived) return null;
  if (run.status === 'failed' && canActOnRuns(run.role) && retryLimitReached(run)) {
    return (
      <p className="text-xs text-zinc-500">
        Retry limit reached ({run.retry_limit}). Start a new run to try again.
      </p>
    );
  }
  if (!canRetry(run)) return null;

  async function retry() {
    setError(undefined);
    const result = await mutate(() => runsApi.retry(run.id));
    if (result.ok) onRetried(result.data);
    else setError(actionErrorMessage(result.error));
  }

  return (
    <div className="flex flex-col gap-2">
      <Button pending={pending} onClick={retry}>
        Retry
      </Button>
      {error && <ErrorState message={error} />}
      <p className="text-xs text-zinc-500">Resumes from the failed step; earlier results are kept.</p>
    </div>
  );
}

export function ApprovalHistory({ run }: { run: RunDetail }) {
  if (run.approvals.length === 0) return null;
  return (
    <Card title="Approval history">
      <ul className="flex flex-col gap-2 text-sm">
        {run.approvals.map((a, i) => (
          <li key={i} className="flex flex-wrap items-center gap-2">
            <Badge tone={a.decision === 'approved' ? 'green' : 'red'}>{a.decision}</Badge>
            <span>
              <strong>{a.user_display_name}</strong> on <code>{a.step_key}</code> · <time dateTime={a.created_at}>{formatDate(a.created_at)}</time>
            </span>
            {a.comment && <span className="w-full text-zinc-500">“{a.comment}”</span>}
          </li>
        ))}
      </ul>
    </Card>
  );
}

// ---- events --------------------------------------------------------------------------------------

const LEVEL_CLASS: Record<RunEvent['level'], string> = {
  debug: 'text-zinc-400',
  info: 'text-zinc-600 dark:text-zinc-300',
  warning: 'text-amber-700 dark:text-amber-300',
  error: 'text-red-700 dark:text-red-300',
};

export function EventLog({
  events,
  loading,
  error,
  truncated = false,
  onRetry,
}: {
  events?: RunEvent[];
  loading: boolean;
  error?: string;
  /** Older events were dropped to bound memory; only the newest are shown. */
  truncated?: boolean;
  onRetry: () => void;
}) {
  return (
    <Card title="Execution log">
      {truncated && events && <p className="mb-2 text-xs text-zinc-500">Showing the latest {events.length} events; older events are not shown.</p>}
      {loading && !events && <LoadingState />}
      {error && <ErrorState message={error} onRetry={onRetry} />}
      {events &&
        (events.length === 0 ? (
          <EmptyState title="No events yet" />
        ) : (
          // Focusable so keyboard users can scroll it; deliberately not a live region (too chatty while polling).
          <div role="region" aria-label="Execution log events" tabIndex={0} className="max-h-96 overflow-y-auto rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500">
            <ol className="font-mono text-xs leading-relaxed">
              {events.map((e) => (
                <li key={e.id} className={LEVEL_CLASS[e.level]}>
                  <time dateTime={e.created_at} className="text-zinc-400">
                    {new Date(e.created_at).toLocaleTimeString()}
                  </time>{' '}
                  {e.step_key && <span className="text-indigo-500">[{e.step_key}]</span>} {e.message}
                </li>
              ))}
            </ol>
          </div>
        ))}
    </Card>
  );
}
