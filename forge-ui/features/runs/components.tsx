'use client';

import Link from 'next/link';
import { useState, type FormEvent, type ReactNode, type Ref } from 'react';

import { Icon, type IconName } from '@/components/icons';
import { Badge, Button, Card, EmptyState, ErrorState, FormError, LoadingState, StatusPill, TextArea, formatDate } from '@/components/ui';
import { useMutation } from '@/hooks/useApiData';
import { actionErrorMessage, type RunDetail, type RunEvent, type RunStep, type RunSummary, type Workflow, type WorkflowStep } from '@/lib/api';
import type { DisplayField, StepOutcomeKind } from '@/lib/runs';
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
  stepOutcome,
} from '@/lib/runs';
import { definitionStep } from '@/lib/workflows';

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
    <h1 ref={ref} tabIndex={-1} className="min-w-0 text-xl font-semibold tracking-tight break-words focus:outline-none">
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
                <p className="truncate text-xs text-zinc-500">
                  <code>{r.workflow_key}</code> · {formatDate(r.created_at)} · {formatDuration(r.started_at, r.finished_at)}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-2">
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
    <dl className="mt-2 flex min-w-0 flex-col gap-3 text-sm">
      {fields.map((f) => (
        <div key={f.key} className="min-w-0">
          <dt className="text-xs font-semibold uppercase tracking-wide text-zinc-500">{f.label}</dt>
          <dd className="mt-1 min-w-0">
            {Array.isArray(f.value) ? (
              f.value.length ? (
                <ul className="list-disc space-y-1 pl-5">
                  {f.value.map((v, i) => (
                    <li key={i} className="whitespace-pre-wrap wrap-anywhere">{v}</li>
                  ))}
                </ul>
              ) : (
                <span className="text-zinc-500">None</span>
              )
            ) : (
              <p className="whitespace-pre-wrap wrap-anywhere">{f.value}</p>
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
    <div className="mt-3 grid min-w-0 gap-4 border-t border-zinc-200 pt-3 md:grid-cols-2 dark:border-zinc-800">
      {inputs.length > 0 && (
        <section aria-label="Inputs" className="min-w-0">
          <h4 className="text-xs font-semibold text-zinc-700 dark:text-zinc-300">Inputs</h4>
          <FieldList fields={inputs} />
        </section>
      )}
      {outputs.length > 0 && (
        <section aria-label="Output" className="min-w-0">
          <h4 className="text-xs font-semibold text-zinc-700 dark:text-zinc-300">Output</h4>
          <FieldList fields={outputs} />
        </section>
      )}
    </div>
  );
}

/** Marker shape and colour per outcome. Shapes differ too (filled, hollow, dashed), so colour is never the only cue. */
const MARKER: Record<StepOutcomeKind, { icon: IconName | null; className: string }> = {
  succeeded: { icon: 'Check', className: 'bg-emerald-600 text-white border-emerald-600' },
  approved: { icon: 'Check', className: 'bg-emerald-600 text-white border-emerald-600' },
  skipped: { icon: 'ArrowRight', className: 'border-dashed border-zinc-400 bg-white text-zinc-500 dark:bg-zinc-900' },
  failed: { icon: 'Close', className: 'bg-red-600 text-white border-red-600' },
  failed_continued: { icon: 'Close', className: 'border-amber-500 bg-amber-50 text-amber-700 dark:bg-amber-950 dark:text-amber-300' },
  rejected: { icon: 'Close', className: 'bg-red-600 text-white border-red-600' },
  awaiting_approval: { icon: 'Pause', className: 'border-amber-500 bg-amber-500 text-white' },
  interrupted: { icon: 'Alert', className: 'border-red-500 bg-white text-red-600 dark:bg-zinc-900 dark:text-red-400' },
  running: { icon: 'Activity', className: 'border-sky-500 bg-sky-500 text-white motion-safe:animate-pulse' },
  pending: { icon: null, className: 'border-zinc-300 bg-white text-zinc-500 dark:border-zinc-700 dark:bg-zinc-900' },
  not_reached: { icon: null, className: 'border-dashed border-zinc-300 bg-white text-zinc-400 dark:border-zinc-700 dark:bg-zinc-900' },
  cancelled: { icon: 'Close', className: 'border-zinc-400 bg-zinc-100 text-zinc-500 dark:bg-zinc-800' },
};

function StepMarkerIcon({ kind, position }: { kind: StepOutcomeKind; position: number }) {
  const m = MARKER[kind];
  const C = m.icon ? Icon[m.icon] : null;
  return (
    <span
      aria-hidden
      className={`relative z-10 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs font-semibold ${m.className}`}
    >
      {C ? <C className="h-3.5 w-3.5" /> : position + 1}
    </span>
  );
}

function StepItem({
  step,
  run,
  agentName,
  definition,
  last,
}: {
  step: RunStep;
  run: RunDetail;
  agentName?: string;
  definition?: WorkflowStep;
  last: boolean;
}) {
  const [open, setOpen] = useState(step.status === 'awaiting_approval' || step.status === 'failed');
  const outcome = stepOutcome(step, run, definition?.on_error);
  const hasDetail = Boolean(step.input || step.output);
  const detailId = `step-${step.id}-detail`;
  const timing =
    step.started_at !== null
      ? `${formatDate(step.started_at)} · ${formatDuration(step.started_at, step.finished_at)}${step.finished_at ? '' : ' so far'}`
      : null;
  return (
    <li className="relative flex min-w-0 gap-3 pb-4 last:pb-0">
      {!last && <span aria-hidden className="absolute top-7 bottom-0 left-3 w-px bg-zinc-200 dark:bg-zinc-800" />}
      <StepMarkerIcon kind={outcome.kind} position={step.position} />
      <div
        className={`min-w-0 flex-1 rounded-lg border p-3 motion-safe:transition-colors motion-safe:duration-200 ${
          outcome.kind === 'awaiting_approval'
            ? 'border-amber-300 dark:border-amber-800'
            : outcome.kind === 'running'
              ? 'border-sky-300 dark:border-sky-800'
              : 'border-zinc-200 dark:border-zinc-800'
        } bg-white dark:bg-zinc-900`}
      >
        <div className="flex min-w-0 flex-wrap items-start justify-between gap-x-3 gap-y-2">
          {/* A real basis (not flex-1's 0%) so the pills wrap below on narrow screens instead of squeezing the title. */}
          <div className="min-w-0 flex-[1_1_12rem]">
            <h3 className="text-sm font-medium break-words">
              <span className="sr-only">Step {step.position + 1}: </span>
              {step.title}
            </h3>
            <p className="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-1.5 text-xs text-zinc-500">
              <Icon.Agent className="h-3.5 w-3.5 text-zinc-400" />
              <Link href={`/agents/${encodeURIComponent(step.agent_key)}`} className="min-w-0 max-w-full truncate font-medium text-zinc-700 hover:underline dark:text-zinc-300" title={step.agent_key}>
                {agentName ?? step.agent_key}
              </Link>
              {step.attempts > 1 && (
                <span className="font-medium text-amber-700 dark:text-amber-300">
                  · {step.attempts} attempts{definition ? ` (up to ${definition.max_retries + 1})` : ''}
                </span>
              )}
            </p>
            {timing && <p className="mt-0.5 text-xs text-zinc-500">{timing}</p>}
          </div>
          <div className="flex max-w-full flex-wrap items-center gap-1.5">
            {step.requires_approval && <Badge>approval gate</Badge>}
            {step.output && step.simulated && <Badge tone="amber">mock</Badge>}
            <StatusPill tone={outcome.tone}>{outcome.label}</StatusPill>
          </div>
        </div>
        <p className="mt-2 text-xs break-words text-zinc-500">{outcome.note}</p>
        {step.summary && <p className="mt-2 text-sm break-words whitespace-pre-wrap text-zinc-700 dark:text-zinc-300">{step.summary}</p>}
        {step.error && (
          <p className="mt-2 rounded bg-red-50 px-2 py-1 text-sm whitespace-pre-wrap wrap-anywhere text-red-700 dark:bg-red-950 dark:text-red-300">
            {step.error}
          </p>
        )}
        {hasDetail && (
          <button
            type="button"
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
            aria-controls={detailId}
            className="mt-2 inline-flex items-center gap-1 rounded text-xs font-medium text-indigo-600 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:text-indigo-400"
          >
            {open ? <Icon.ChevronDown className="h-3 w-3" /> : <Icon.ChevronRight className="h-3 w-3" />}
            {open ? 'Hide inputs and output' : 'Show inputs and output'}
          </button>
        )}
        {hasDetail && (
          <div
            id={detailId}
            onKeyDown={(e) => {
              if (e.key === 'Escape' && open) {
                e.stopPropagation();
                setOpen(false);
              }
            }}
          >
            {open && <StepDetail step={step} />}
          </div>
        )}
      </div>
    </li>
  );
}

/**
 * The run's steps in execution order with their real outcomes. `workflow` (the definition, when still registered)
 * adds on_error and retry limits; without it the timeline still shows everything the run itself records.
 */
export function RunTimeline({ run, agentNames, workflow }: { run: RunDetail; agentNames: Record<string, string>; workflow?: Workflow }) {
  const steps = [...run.steps].sort((a, b) => a.position - b.position);
  return (
    <ol className="flex min-w-0 flex-col" aria-label="Execution timeline">
      {steps.map((s, i) => (
        <StepItem
          key={s.id}
          step={s}
          run={run}
          agentName={agentNames[s.agent_key]}
          definition={definitionStep(workflow, s.step_key)}
          last={i === steps.length - 1}
        />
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
        Review the output of <strong>{step.title}</strong> in the execution timeline below. The workflow continues only after a project editor or owner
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
          <li key={i} className="flex min-w-0 flex-wrap items-center gap-2">
            <Badge tone={a.decision === 'approved' ? 'green' : 'red'}>{a.decision}</Badge>
            <span className="min-w-0 wrap-anywhere">
              <strong>{a.user_display_name}</strong> on <code>{a.step_key}</code> · <time dateTime={a.created_at}>{formatDate(a.created_at)}</time>
            </span>
            {a.comment && <span className="w-full wrap-anywhere whitespace-pre-wrap text-zinc-500">“{a.comment}”</span>}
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
                <li key={e.id} className={`wrap-anywhere ${LEVEL_CLASS[e.level]}`}>
                  <time dateTime={e.created_at} className="text-zinc-400">
                    {new Date(e.created_at).toLocaleTimeString()}
                  </time>{' '}
                  {(e.level === 'warning' || e.level === 'error') && <span className="font-semibold uppercase">{e.level === 'error' ? 'error' : 'warn'} </span>}
                  {e.step_key && <span className="text-indigo-500">[{e.step_key}]</span>} {e.message}
                </li>
              ))}
            </ol>
          </div>
        ))}
    </Card>
  );
}
