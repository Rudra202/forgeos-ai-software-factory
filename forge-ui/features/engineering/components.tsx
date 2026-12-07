'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState, type FormEvent, type ReactNode } from 'react';

import { Badge, Button, Card, EmptyState, ErrorState, Field, LoadingState, TextArea, formatDate } from '@/components/ui';
import { engineeringApi } from '@/features/engineering/api';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { isPausedJob, pausedMessage } from '@/lib/aiProviders';
import { actionErrorMessage, type Role } from '@/lib/api';
import {
  approvalBlockers,
  checkLabel,
  checkTone,
  eventLabel,
  lineRef,
  newRequestId,
  parseUnifiedDiff,
  planBlockedReason,
  severitySummary,
  severityTone,
  statusInfo,
  taskListPollInterval,
  type FileChange,
  type History,
  type Job,
  type Patch,
  type Plan,
  type PlanReviewFinding,
  type Requirement,
  type ReviewFinding,
  type Task,
  type TaskSummary,
  type ValidationResult,
} from '@/lib/engineering';
import { shortSha } from '@/lib/github';

// ---- presentational (SSR-tested) ----------------------------------------------------------------------

/** Says up front that planning needs a repository snapshot (instead of failing only after a click). */
export function SnapshotNotice({ task }: { task: Pick<Task, 'snapshot_available'> }) {
  if (!planBlockedReason(task)) return null;
  return (
    <p role="status" className="text-sm text-warning">
      This project has no completed repository snapshot. Planning is unavailable until a repository is linked and a snapshot is ingested.
    </p>
  );
}

export function TaskStatusBadge({ status }: { status: string }) {
  const info = statusInfo(status);
  return <Badge tone={info.tone}>{info.label}</Badge>;
}

export function TaskList({ tasks }: { tasks: TaskSummary[] }) {
  if (!tasks.length) return <EmptyState title="No engineering tasks yet">Describe a change and ForgeOS plans it, proposes a patch and waits for your approval.</EmptyState>;
  return (
    <ul className="flex flex-col divide-y divide-line">
      {tasks.map((t) => (
        <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
          <Link href={`/tasks/${t.id}`} className="min-w-0 break-words font-medium text-accent hover:underline">
            {t.title}
          </Link>
          <span className="flex items-center gap-2 text-xs text-fg-muted">
            <TaskStatusBadge status={t.status} />
            {t.current_plan_version && `plan v${t.current_plan_version}`}
            {t.current_patch_version && ` · patch v${t.current_patch_version}`}
            <span>{formatDate(t.updated_at)}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}

const KIND_ORDER = ['objective', 'functional', 'non_functional', 'constraint', 'acceptance', 'risk', 'question', 'assumption'];
const KIND_LABELS: Record<string, string> = {
  objective: 'Objectives',
  functional: 'Functional requirements',
  non_functional: 'Non-functional requirements',
  constraint: 'Constraints',
  acceptance: 'Acceptance criteria',
  risk: 'Risks',
  question: 'Unresolved questions',
  assumption: 'Assumptions',
};

export function RequirementList({ requirements }: { requirements: Requirement[] }) {
  if (!requirements.length) return <EmptyState title="No requirements yet">Generate a plan to analyse the task.</EmptyState>;
  return (
    <div className="flex flex-col gap-4">
      {KIND_ORDER.filter((k) => requirements.some((r) => r.kind === k)).map((kind) => (
        <section key={kind}>
          <h3 className="mb-1 text-sm font-semibold">{KIND_LABELS[kind]}</h3>
          <ul className="flex flex-col gap-1">
            {requirements.filter((r) => r.kind === kind).map((r) => (
              <li key={r.key} className="flex flex-wrap items-baseline gap-2 text-sm">
                <span className="font-mono text-xs text-fg-muted">{r.key}</span>
                <span title={r.origin === 'explicit' ? 'Stated in the task description' : 'Added by ForgeOS; not stated by you'}>
                  <Badge tone={r.origin === 'explicit' ? 'green' : 'neutral'}>{r.origin}</Badge>
                </span>
                <span className="min-w-0 flex-1 break-words">{r.text}</span>
                {typeof r.source.line === 'number' && <span className="text-xs text-fg-muted">line {r.source.line}</span>}
                {typeof r.source.derived_from === 'string' && <span className="text-xs text-fg-muted">from {r.source.derived_from}</span>}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

function FindingBadges({ severity, status }: { severity: string; status: string }) {
  return (
    <>
      <Badge tone={severityTone(severity)}>{severity}</Badge>
      <span title={status === 'confirmed' ? 'A fact about the proposal' : 'A pattern that needs a human look'}>
        <Badge tone={status === 'confirmed' ? 'indigo' : 'neutral'}>{status}</Badge>
      </span>
    </>
  );
}

export function PlanReviewList({ findings }: { findings: PlanReviewFinding[] }) {
  if (!findings.length) return <p className="text-sm text-fg-muted">The plan review found no issues.</p>;
  return (
    <ul className="flex flex-col gap-2">
      {findings.map((f, i) => (
        <li key={i} className="flex flex-wrap items-baseline gap-2 text-sm">
          <FindingBadges severity={f.severity} status={f.status} />
          <span className="font-medium">{f.title}</span>
          {f.detail && <span className="w-full break-words text-xs text-fg-muted">{f.detail}</span>}
        </li>
      ))}
    </ul>
  );
}

function FileChangeItem({ change }: { change: FileChange }) {
  return (
    <li className="rounded-control border border-line p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={change.change_type === 'add' ? 'green' : change.change_type === 'delete' ? 'red' : 'indigo'}>{change.change_type}</Badge>
        <code className="break-all">{change.path}</code>
        <Badge tone={change.inspected ? 'green' : 'neutral'}>{change.inspected ? 'inspected' : change.change_type === 'add' ? 'new file' : 'not read'}</Badge>
        <span className="text-xs text-fg-muted">{[...change.requirement_keys, ...change.unit_keys].join(' · ')}</span>
      </div>
      <p className="mt-1 break-words">{change.expected_change}</p>
      <p className="mt-1 break-words text-xs text-fg-muted">{change.reason}</p>
      {change.risks.length > 0 && <p className="mt-1 text-xs text-warning">Risks: {change.risks.join('; ')}</p>}
      {change.expected_tests.length > 0 && <p className="mt-1 break-all text-xs text-fg-muted">Tests: {change.expected_tests.join(', ')}</p>}
      {change.evidence.length > 0 && (
        <ul className="mt-1 border-l-2 border-line pl-2 text-xs text-fg-muted">
          {change.evidence.map((e, i) => (
            <li key={i} className="break-words">
              <code>{e.path}{e.line_start ? `:${e.line_start}${e.line_end && e.line_end !== e.line_start ? `–${e.line_end}` : ''}` : ''}</code> — {e.explanation}
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

export function PlanView({ plan }: { plan: Plan }) {
  return (
    <div className="flex flex-col gap-5">
      <p className="text-xs text-fg-muted">
        Plan v{plan.version} · commit <code>{shortSha(plan.commit_sha)}</code> · {formatDate(plan.created_at)}
        {!plan.current && ' · outdated (not the current plan)'}
      </p>
      <section>
        <h3 className="mb-2 text-sm font-semibold">Implementation steps</h3>
        {plan.steps.length === 0 ? (
          <p className="text-sm text-fg-muted">No implementation step: the request has no explicit functional requirement.</p>
        ) : (
          <ol className="flex flex-col gap-2">
            {plan.steps.map((s) => (
              <li key={s.key} className="rounded-control border border-line p-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-xs text-fg-muted">{s.key}</span>
                  <span className="min-w-0 flex-1 break-words font-medium">{s.title}</span>
                  <Badge tone={s.complexity === 'high' ? 'red' : s.complexity === 'medium' ? 'amber' : 'green'}>{s.complexity}</Badge>
                  <Badge>{s.layer}</Badge>
                </div>
                <p className="mt-1 text-xs text-fg-muted">
                  {s.requirement_keys.join(', ')}
                  {s.depends_on.length > 0 && ` · depends on ${s.depends_on.join(', ')}`}
                </p>
                {s.files.length > 0 && <p className="mt-1 break-all text-xs"><code>{s.files.join(', ')}</code></p>}
                {s.risks.length > 0 && <p className="mt-1 text-xs text-warning">{s.risks.join('; ')}</p>}
                {s.completion_criteria.length > 0 && (
                  <ul className="mt-1 list-disc pl-5 text-xs text-fg-muted">
                    {s.completion_criteria.map((c, i) => <li key={i} className="break-words">{c}</li>)}
                  </ul>
                )}
              </li>
            ))}
          </ol>
        )}
      </section>
      <section>
        <h3 className="mb-2 text-sm font-semibold">Proposed file changes</h3>
        {plan.file_changes_list.length === 0 ? (
          <p className="text-sm text-fg-muted">No repository file matched the task.</p>
        ) : (
          <ul className="flex flex-col gap-2">{plan.file_changes_list.map((c) => <FileChangeItem key={c.path} change={c} />)}</ul>
        )}
        {plan.rejected_paths.length > 0 && (
          <div className="mt-2 text-xs text-danger">
            Rejected paths:
            <ul className="list-disc pl-5">{plan.rejected_paths.map((r, i) => <li key={i} className="break-all">{r.path}: {r.reason}</li>)}</ul>
          </div>
        )}
      </section>
      <section>
        <h3 className="mb-2 text-sm font-semibold">Plan review</h3>
        <PlanReviewList findings={plan.plan_review} />
      </section>
    </div>
  );
}

const ROW_CLASS: Record<string, string> = {
  add: 'bg-success-soft',
  del: 'bg-danger-soft',
  hunk: 'bg-accent-soft text-accent',
  header: 'text-fg-muted',
  note: 'text-fg-muted italic',
  context: '',
};

export function DiffView({ diff, label }: { diff: string; label: string }) {
  const rows = parseUnifiedDiff(diff);
  return (
    <div tabIndex={0} role="region" aria-label={label} className="max-h-[32rem] overflow-auto rounded-control bg-surface-muted py-2 font-mono text-xs">
      <table className="w-full border-collapse">
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className={ROW_CLASS[r.kind]} data-kind={r.kind}>
              <td aria-hidden="true" className="w-10 select-none pr-2 text-right text-fg-subtle">{r.oldNo ?? ''}</td>
              <td aria-hidden="true" className="w-10 select-none pr-2 text-right text-fg-subtle">{r.newNo ?? ''}</td>
              <td className="w-4 select-none text-fg-subtle">{r.kind === 'add' ? '+' : r.kind === 'del' ? '-' : ''}</td>
              <td className="whitespace-pre pr-3">{r.text}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function PatchHeader({ patch }: { patch: Patch }) {
  return (
    <div className="flex flex-col gap-2 text-sm">
      {patch.simulated && (
        <p role="note" className="rounded-control bg-warning-soft px-3 py-2 text-warning">
          {patch.generator === 'placeholder'
            ? 'Simulated placeholder: this proposal only marks the planned files. It is not an implementation; edit the files to propose real changes.'
            : 'Simulated output (mock provider). Not a real AI-generated implementation.'}
        </p>
      )}
      <p className="break-words">{patch.summary}</p>
      <p className="text-xs text-fg-muted">
        Patch v{patch.version} ({patch.generator}{patch.parent_version ? `, revision of v${patch.parent_version}` : ''}) · plan v{patch.plan_version} ·
        base commit <code>{shortSha(patch.base_commit_sha)}</code> · {patch.file_count} file(s), +{patch.additions} −{patch.deletions}
        {!patch.current && ' · outdated'}
      </p>
      <p className="text-xs text-fg-muted">Stored as a proposal only. ForgeOS never applies patches to the repository or a working tree.</p>
      {patch.rejected.length > 0 && (
        <details className="text-xs text-danger">
          <summary>{patch.rejected.length} change(s) refused</summary>
          <ul className="list-disc pl-5">{patch.rejected.map((r, i) => <li key={i} className="break-all">{r.path}: {r.reason}</li>)}</ul>
        </details>
      )}
    </div>
  );
}

export function PatchFileList({ patch, onEdit }: { patch: Patch; onEdit?: (path: string) => void }) {
  return (
    <ul className="flex flex-col gap-3">
      {patch.files.map((f) => (
        <li key={f.path} className="rounded-control border border-line">
          <details open={patch.files.length <= 3}>
            <summary className="flex cursor-pointer flex-wrap items-center gap-2 px-3 py-2 text-sm">
              <Badge tone={f.change_type === 'add' ? 'green' : f.change_type === 'delete' ? 'red' : 'indigo'}>{f.change_type}</Badge>
              <code className="break-all">{f.path}</code>
              <span className="text-xs text-success">+{f.additions}</span>
              <span className="text-xs text-danger">−{f.deletions}</span>
              <span className="text-xs text-fg-muted">{f.requirement_keys.join(', ')}</span>
              {f.line_ending === 'crlf' && <Badge>CRLF</Badge>}
            </summary>
            <div className="flex flex-col gap-2 px-3 pb-3">
              {f.reason && <p className="break-words text-xs text-fg-muted">{f.reason}</p>}
              <DiffView diff={f.diff} label={`Diff of ${f.path}`} />
              {f.diff_truncated && <p className="text-xs text-fg-muted">Diff preview truncated.</p>}
              {onEdit && f.change_type !== 'delete' && (
                <div>
                  <Button variant="secondary" onClick={() => onEdit(f.path)}>Edit proposal</Button>
                </div>
              )}
            </div>
          </details>
        </li>
      ))}
    </ul>
  );
}

export function ReviewList({ findings }: { findings: ReviewFinding[] }) {
  if (!findings.length) return <EmptyState title="No review findings" />;
  return (
    <ul className="flex flex-col gap-2">
      {findings.map((f) => (
        <li key={f.position} className="rounded-control border border-line p-3 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <FindingBadges severity={f.severity} status={f.status} />
            <span className="text-xs text-fg-muted">{f.category.replace(/_/g, ' ')}</span>
          </div>
          <p className="mt-1 break-words font-medium">{f.title}</p>
          {f.detail && <p className="mt-1 break-words text-fg-muted">{f.detail}</p>}
          {lineRef(f) && (
            <p className="mt-1 break-all text-xs text-fg-muted">
              <code>{lineRef(f)}</code>
              {f.evidence && <> — {f.evidence}</>}
            </p>
          )}
        </li>
      ))}
    </ul>
  );
}

export function ValidationList({ results, freshness }: { results: ValidationResult[]; freshness?: Patch['freshness'] }) {
  if (!results.length) return <EmptyState title="Not validated yet" />;
  return (
    <div className="flex flex-col gap-3">
      <p className="text-xs text-fg-muted">Static checks only. No repository code, tests, builds or package managers were run.</p>
      <ul className="flex flex-col gap-2">
        {results.map((r) => (
          <li key={r.kind} className="flex flex-wrap items-baseline gap-2 text-sm">
            <Badge tone={checkTone(r.status)}>{r.status === 'blocked' ? 'BLOCKED' : r.status}</Badge>
            <span className="font-medium">{checkLabel(r.kind)}</span>
            <span className="min-w-0 flex-1 break-words text-fg-muted">{r.summary}</span>
          </li>
        ))}
      </ul>
      {freshness && freshness.conflicts.length > 0 && (
        <ul className="list-disc pl-5 text-xs text-danger">
          {freshness.conflicts.map((c) => <li key={c.path} className="break-all">{c.path}: {c.problem}</li>)}
        </ul>
      )}
    </div>
  );
}

/**
 * A failed job shows "Retry job". A job paused on a model failure (resumable checkpoint) shows why, the
 * `resumeControls` (provider picker) and "Resume": completed steps are kept server-side and do not re-run.
 */
export function JobStatus({ job, onRetry, resumeControls }: { job: Job; onRetry?: () => void; resumeControls?: ReactNode }) {
  const steps = Object.entries(job.steps);
  const paused = isPausedJob(job);
  return (
    <div className="flex flex-col gap-2 text-sm">
      {paused && job.checkpoint ? (
        <p role="status" className="text-warning">
          <Badge tone="amber">Paused — choose a provider</Badge>{' '}
          {pausedMessage(job.checkpoint, job.checkpoint.failed_step ? job.steps[job.checkpoint.failed_step]?.title : undefined)}
        </p>
      ) : (
      <p role="status">
        {job.status === 'queued' && `Waiting for the ${job.kind} worker…`}
        {job.status === 'running' && `Running the ${job.kind} job (${job.progress}%): ${job.stage ?? ''}`}
        {job.status === 'failed' && <span className="text-danger">The {job.kind} job failed: {job.error}</span>}
        {job.status === 'completed' && `The ${job.kind} job completed.`}
      </p>
      )}
      {steps.length > 0 && (
        <ol className="flex flex-col gap-1 text-xs">
          {steps.map(([key, s]) => (
            <li key={key} className="flex flex-wrap gap-2">
              <Badge tone={s.status === 'succeeded' ? 'green' : s.status === 'failed' ? 'red' : s.status === 'running' ? 'indigo' : 'neutral'}>{s.status}</Badge>
              <span>{s.title}</span>
              {s.summary && <span className="text-fg-muted">{s.summary}</span>}
              {s.error && <span className="text-danger">{s.error}</span>}
              {s.reasoning && (
                <details className="w-full pl-2">
                  <summary className="cursor-pointer text-fg-muted">
                    <Badge tone={s.reasoning.simulated ? 'neutral' : s.reasoning.status === 'succeeded' ? 'indigo' : 'red'}>
                      {s.reasoning.simulated ? 'AI (simulated)' : s.reasoning.status === 'succeeded' ? 'AI reasoning' : 'AI unavailable'}
                    </Badge>{' '}
                    {s.reasoning.provider}/{s.reasoning.model}
                    {s.reasoning.usage ? ` · ${(s.reasoning.usage.input_tokens ?? 0) + (s.reasoning.usage.output_tokens ?? 0)} tokens` : ''}
                    {s.reasoning.duration_ms ? ` · ${(s.reasoning.duration_ms / 1000).toFixed(1)}s` : ''}
                  </summary>
                  {s.reasoning.error && <p className="text-danger">{s.reasoning.error_kind}: {s.reasoning.error}</p>}
                  {s.reasoning.output && <pre className="whitespace-pre-wrap break-words text-fg-muted">{s.reasoning.output}</pre>}
                </details>
              )}
            </li>
          ))}
        </ol>
      )}
      {job.status === 'failed' && onRetry && (
        <div className="flex flex-col gap-2">
          {paused && resumeControls}
          <div>
            <Button variant={paused ? 'primary' : 'secondary'} onClick={onRetry}>{paused ? 'Resume' : 'Retry job'}</Button>
          </div>
        </div>
      )}
    </div>
  );
}

export function HistoryView({ history }: { history: History }) {
  return (
    <div className="flex flex-col gap-4">
      <section>
        <h3 className="mb-2 text-sm font-semibold">Decisions</h3>
        {history.approvals.length === 0 ? (
          <p className="text-sm text-fg-muted">No approval or rejection yet.</p>
        ) : (
          <ul className="flex flex-col gap-1 text-sm">
            {history.approvals.map((a) => (
              <li key={a.id} className="flex flex-wrap items-baseline gap-2">
                <Badge tone={a.decision === 'approved' ? 'green' : 'red'}>{a.decision}</Badge>
                <span>plan v{a.plan_version} · patch v{a.patch_version}</span>
                <span className="text-xs text-fg-muted">{formatDate(a.decided_at)}</span>
                {a.invalidated_at && <Badge tone="amber">invalidated: {a.invalidated_reason}</Badge>}
                {a.comment && <span className="w-full break-words text-xs text-fg-muted">“{a.comment}”</span>}
              </li>
            ))}
          </ul>
        )}
      </section>
      <section>
        <h3 className="mb-2 text-sm font-semibold">Activity</h3>
        <ul className="flex flex-col gap-1 text-sm">
          {history.events.map((e) => (
            <li key={e.id} className="flex flex-wrap gap-2">
              <span className="text-xs text-fg-muted">{formatDate(e.created_at)}</span>
              <span>{eventLabel(e.kind)}</span>
              <span className="text-xs text-fg-muted">
                {Object.entries(e.details).filter(([k]) => k !== 'job_id').map(([k, v]) => `${k.replace(/_/g, ' ')}: ${String(v)}`).join(' · ')}
              </span>
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h3 className="mb-2 text-sm font-semibold">Workflow jobs</h3>
        <ul className="flex flex-col gap-1 text-sm">
          {history.jobs.map((j) => (
            <li key={j.id} className="flex flex-wrap gap-2">
              <Badge tone={j.status === 'completed' ? 'green' : j.status === 'failed' ? 'red' : 'indigo'}>{j.status}</Badge>
              <span>{j.workflow_key}</span>
              <span className="text-xs text-fg-muted">attempt {j.attempts} · {formatDate(j.created_at)}</span>
              {j.error && <span className="w-full break-words text-xs text-danger">{j.error}</span>}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

// ---- containers ------------------------------------------------------------------------------------------


export function NewTaskForm({ projectId, onCreated }: { projectId: string; onCreated: (t: Task) => void }) {
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [requestId] = useState(newRequestId);
  const [error, setError] = useState<string>();
  const { pending, run } = useMutation();
  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(undefined);
    const result = await run(() => engineeringApi.create(projectId, { title: title.trim(), description, client_request_id: requestId }));
    if (result.ok) onCreated(result.data);
    else setError(actionErrorMessage(result.error));
  }
  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <Field id="task-title" label="Title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} required />
      <TextArea id="task-description" label="What should change?" rows={6} value={description} maxLength={10000} required
        onChange={(e) => setDescription(e.target.value)}
        placeholder={'- The orders endpoint must support limit and offset.\n- Do not change the response format.'} />
      <p className="text-xs text-fg-muted">
        Requirements are taken only from this text. One requirement per line or sentence works best; add an “Acceptance criteria:” section if you have them.
      </p>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      <div>
        <Button type="submit" pending={pending} disabled={!title.trim() || !description.trim()}>Create task</Button>
      </div>
    </form>
  );
}

export function EngineeringTasksCard({ projectId, role, projectStatus }: { projectId: string; role: Role; projectStatus: 'active' | 'archived' }) {
  const router = useRouter();
  const tasks = useApiData((signal) => engineeringApi.list(projectId, signal), [projectId]);
  const pollMs = taskListPollInterval(tasks.status === 'ready' ? tasks.data : undefined);
  useInterval(tasks.reload, pollMs ?? 0, pollMs !== null);
  const [creating, setCreating] = useState(false);
  const canCreate = (role === 'owner' || role === 'editor') && projectStatus === 'active';
  return (
    <Card title="Engineering tasks" actions={canCreate && !creating ? <Button variant="secondary" onClick={() => setCreating(true)}>New task</Button> : undefined}>
      <p className="mb-3 text-xs text-fg-muted">
        Plans and proposed patches for review and approval. Proposals are never applied automatically, and repository code is never executed.
      </p>
      {creating && (
        <div className="mb-4 rounded-control border border-line p-3">
          <NewTaskForm projectId={projectId} onCreated={(t) => router.push(`/tasks/${t.id}`)} />
          <Button variant="ghost" className="mt-2" onClick={() => setCreating(false)}>Cancel</Button>
        </div>
      )}
      {tasks.status === 'loading' && <LoadingState />}
      {tasks.status === 'error' && <ErrorState message={tasks.error.message} onRetry={tasks.reload} />}
      {tasks.status === 'ready' && <TaskList tasks={tasks.data} />}
    </Card>
  );
}

export function ApprovalPanel({ task, patch, onDecided }: { task: Task; patch: Patch | null; onDecided: () => void }) {
  const [comment, setComment] = useState('');
  const [error, setError] = useState<string>();
  const { pending, run } = useMutation();
  const blockers = approvalBlockers(patch);
  const versions = { plan_version: task.current_plan_version ?? 0, patch_version: task.current_patch_version ?? 0 };
  async function decide(kind: 'approve' | 'reject') {
    setError(undefined);
    const result = await run(() => (kind === 'approve' ? engineeringApi.approve : engineeringApi.reject)(task.id, { ...versions, comment }));
    if (result.ok) {
      setComment('');
      onDecided();
    } else setError(actionErrorMessage(result.error));
  }
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm">
        Decide on plan v{versions.plan_version} and patch v{versions.patch_version}. Any later change to the task, plan or patch invalidates the decision.
        Approval only records your decision: nothing is applied to the repository.
      </p>
      {patch?.simulated && <p className="text-xs text-warning">This proposal is simulated. Approving it records approval of placeholder content.</p>}
      {blockers.length > 0 && (
        <ul className="list-disc pl-5 text-sm text-danger">{blockers.map((b) => <li key={b}>{b}</li>)}</ul>
      )}
      <TextArea id="decision-comment" label="Comment (required to reject)" value={comment} maxLength={2000} onChange={(e) => setComment(e.target.value)} />
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => void decide('approve')} pending={pending} disabled={blockers.length > 0}>Approve</Button>
        <Button variant="danger" onClick={() => void decide('reject')} pending={pending} disabled={!comment.trim()}>Reject</Button>
      </div>
    </div>
  );
}

export function RevisionEditor({ task, version, path, onDone }: { task: Task; version: number; path: string; onDone: () => void }) {
  const diff = useApiData((signal) => engineeringApi.diff(task.id, version, path, signal), [task.id, version, path]);
  const [content, setContent] = useState<string | null>(null);
  const [error, setError] = useState<string>();
  const { pending, run } = useMutation();
  if (diff.status === 'loading') return <LoadingState />;
  if (diff.status === 'error') return <ErrorState message={diff.error.message} onRetry={diff.reload} />;
  const value = content ?? (diff.data.new_content ?? '').replace(/\r\n/g, '\n');
  async function save() {
    setError(undefined);
    const result = await run(() => engineeringApi.revise(task.id, version, [{ path, change_type: diff.status === 'ready' ? diff.data.change_type : 'modify', content: value }]));
    if (result.ok) onDone();
    else setError(actionErrorMessage(result.error));
  }
  return (
    <div className="flex flex-col gap-2">
      <TextArea id="revision-content" label={`Proposed content of ${path}`} rows={18} value={value} onChange={(e) => setContent(e.target.value)}
 />
      <p className="text-xs text-fg-muted">Saving creates a new patch version (the file keeps its line endings), re-runs review and validation, and invalidates any earlier decision.</p>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      <div className="flex gap-2">
        <Button onClick={() => void save()} pending={pending}>Save as new version</Button>
        <Button variant="ghost" onClick={onDone}>Cancel</Button>
      </div>
    </div>
  );
}

export function ReviewSection({ taskId, version, counts }: { taskId: string; version: number; counts: Patch['review_counts'] }) {
  const page = useApiData((signal) => engineeringApi.review(taskId, version, null, signal), [taskId, version]);
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm">Findings: {severitySummary(counts)}. Confirmed findings are facts about the proposal; potential ones need a human look. No vulnerability database is consulted.</p>
      {page.status === 'loading' && <LoadingState />}
      {page.status === 'error' && <ErrorState message={page.error.message} onRetry={page.reload} />}
      {page.status === 'ready' && <ReviewList findings={page.data.findings} />}
      {page.status === 'ready' && page.data.next_after !== null && <p className="text-xs text-fg-muted">Showing the first 100 findings.</p>}
    </div>
  );
}
