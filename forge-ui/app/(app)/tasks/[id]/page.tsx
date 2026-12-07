'use client';

import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { useState } from 'react';

import { Breadcrumbs, Button, Card, EmptyState, ErrorState, LoadingState, RoleBadge, TextArea, formatDate } from '@/components/ui';
import { ProviderPicker } from '@/features/ai/components';
import { engineeringApi } from '@/features/engineering/api';
import {
  ApprovalPanel,
  HistoryView,
  JobStatus,
  PatchFileList,
  PatchHeader,
  PlanView,
  RequirementList,
  ReviewSection,
  RevisionEditor,
  SnapshotNotice,
  TaskStatusBadge,
  ValidationList,
} from '@/features/engineering/components';
import { ExecutionPanel } from '@/features/execution/components';
import { projectsApi } from '@/features/projects/api';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { useInterval } from '@/hooks/useInterval';
import { isPausedJob } from '@/lib/aiProviders';
import { selectionBlocker, useAiSelection } from '@/lib/aiSelection';
import { actionErrorMessage } from '@/lib/api';
import { TASK_TABS, isTaskTab, newRequestId, planBlockedReason, taskActions, taskPollInterval, type TaskTab } from '@/lib/engineering';

/** One engineering task: requirements, plan, proposed changes, review, validation, approval and history. */
export default function TaskPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const params = useSearchParams();
  const tabParam = params.get('tab');
  const tab: TaskTab = isTaskTab(tabParam) ? tabParam : 'requirements';

  const task = useApiData((signal) => engineeringApi.get(id, signal), [id]);
  const t = task.status === 'ready' ? task.data : null;
  const pollMs = taskPollInterval(t ?? undefined);
  useInterval(task.reload, pollMs ?? 0, pollMs !== null);
  const project = useApiData((signal) => (t ? projectsApi.get(t.project_id, signal) : Promise.resolve(null)), [t?.project_id ?? null]);
  const planVersion = t?.current_plan_version ?? null;
  const patchVersion = t?.current_patch_version ?? null;
  const settled = !t?.active_job;
  const plan = useApiData((signal) => (planVersion ? engineeringApi.plan(id, planVersion, signal) : Promise.resolve(null)), [id, planVersion]);
  const patch = useApiData((signal) => (patchVersion && settled ? engineeringApi.patch(id, patchVersion, signal) : Promise.resolve(null)),
    [id, patchVersion, settled]);
  const history = useApiData((signal) => (tab === 'history' ? engineeringApi.history(id, signal) : Promise.resolve(null)), [id, tab, t?.version ?? 0, t?.status ?? '']);

  const { pending, run } = useMutation();
  const [actionError, setActionError] = useState<string>();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [editPath, setEditPath] = useState<string | null>(null);
  // Provider/model for plan, patch, review and resume; null = server default. Never holds a key.
  // Shared with every other surface (localStorage, validated against /ai/providers); jobs keep the selection they ran with.
  const ai = useAiSelection();
  const { selection, setSelection, providers: aiProviders, status: aiStatus } = ai;
  // A chosen model that is still loading (or failed to load) must not silently become the server default.
  const aiBlocker = selectionBlocker(ai);

  async function act(fn: () => Promise<unknown>) {
    setActionError(undefined);
    const result = await run(fn);
    if (!result.ok) setActionError(actionErrorMessage(result.error));
    task.reload();
  }

  /** Model work (plan, patch, review, retry): refuses while the chosen model cannot be confirmed. */
  async function aiAct(fn: () => Promise<unknown>) {
    if (aiBlocker) {
      setActionError(aiBlocker);
      return;
    }
    setActionError(undefined);
    const result = await run(fn);
    if (!result.ok) setActionError(actionErrorMessage(result.error));
    task.reload();
  }

  if (task.status === 'loading') return <LoadingState />;
  if (task.status === 'error' || !t) {
    return (
      <div className="flex flex-col gap-4">
        <Breadcrumbs items={[{ label: 'Dashboard', href: '/dashboard' }, { label: 'Task' }]} />
        <ErrorState message={task.status === 'error' && task.error.status === 404 ? 'Task not found.' : task.status === 'error' ? task.error.message : 'Task not found.'}
          onRetry={task.status === 'error' && task.error.status !== 404 ? task.reload : undefined} />
      </div>
    );
  }
  const actions = taskActions(t);
  const p = project.status === 'ready' ? project.data : null;
  const job = t.active_job ?? (t.latest_job?.status === 'failed' ? t.latest_job : null);
  const go = (next: TaskTab) => router.replace(`/tasks/${encodeURIComponent(t.id)}?tab=${next}`);

  return (
    <div className="flex flex-col gap-6">
      <div>
        <Breadcrumbs items={[{ label: 'Dashboard', href: '/dashboard' }, p ? { label: p.name, href: `/projects/${p.id}` } : { label: 'Project', href: `/projects/${t.project_id}` }, { label: 'Task' }]} />
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="min-w-0 break-words text-2xl font-semibold tracking-tight">{t.title}</h1>
          <TaskStatusBadge status={t.status} />
          <RoleBadge role={t.role} />
        </div>
        <p className="mt-2 text-xs text-fg-muted">
          Version {t.version} · created {formatDate(t.created_at)} · updated {formatDate(t.updated_at)}
          {t.current_plan_version && ` · plan v${t.current_plan_version}`}
          {t.current_patch_version && ` · patch v${t.current_patch_version}`}
        </p>
      </div>

      <div className="flex flex-wrap gap-2">
        {actions.plan && (
          <Button variant={t.current_plan_version ? 'secondary' : 'primary'} pending={pending}
            disabled={planBlockedReason(t) !== null || aiBlocker !== null}
            title={planBlockedReason(t) ?? aiBlocker ?? undefined}
            onClick={() => void aiAct(() => engineeringApi.requestPlan(t.id, { expected_version: t.version, client_request_id: newRequestId() }, selection))}>
            {t.current_plan_version ? 'Re-plan' : 'Generate plan'}
          </Button>
        )}
        {actions.patch && t.current_plan_version && (
          <Button variant={t.current_patch_version ? 'secondary' : 'primary'} pending={pending}
            disabled={aiBlocker !== null} title={aiBlocker ?? undefined}
            onClick={() => void aiAct(() => engineeringApi.requestPatch(t.id, { plan_version: t.current_plan_version!, client_request_id: newRequestId() }, selection))}>
            {t.current_patch_version ? 'Regenerate patch' : 'Propose patch'}
          </Button>
        )}
        {actions.revise && t.current_patch_version && (
          <Button variant="secondary" pending={pending} disabled={aiBlocker !== null} title={aiBlocker ?? undefined}
            onClick={() => void aiAct(() => engineeringApi.rerunReview(t.id, t.current_patch_version!, selection))}>
            Re-run review
          </Button>
        )}
        {actions.cancel && (
          <Button variant="ghost" pending={pending} onClick={() => { if (window.confirm('Cancel this task? It cannot be resumed.')) void act(() => engineeringApi.cancel(t.id)); }}>
            Cancel task
          </Button>
        )}
      </div>
      {(actions.plan || actions.patch) && !(job && isPausedJob(job)) && (
        <ProviderPicker value={selection} onChange={setSelection} providers={aiProviders} providersStatus={aiStatus} idPrefix="task-ai" />
      )}
      {aiBlocker && (actions.plan || actions.patch || actions.revise) && (
        <p role="status" className="text-sm text-fg-muted">{aiBlocker}</p>
      )}
      <SnapshotNotice task={t} />
      {actionError && <p role="alert" className="text-sm text-danger">{actionError}</p>}
      {job && (
        <Card title="Workflow">
          <JobStatus job={job}
            onRetry={actions.edit && job.status === 'failed' ? () => void aiAct(() => engineeringApi.retryJob(t.id, job.id, selection)) : undefined}
            resumeControls={<ProviderPicker value={selection} onChange={setSelection} providers={aiProviders} providersStatus={aiStatus} idPrefix="resume-ai" />} />
        </Card>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="flex flex-col gap-6 lg:col-span-2">
          <Card>
            <div role="tablist" aria-label="Task sections" className="mb-4 flex flex-wrap gap-1">
              {TASK_TABS.map((x) => (
                <button key={x.key} type="button" role="tab" aria-selected={x.key === tab} onClick={() => go(x.key)}
                  className={x.key === tab ? 'rounded-control bg-accent px-3 py-1 text-sm font-medium text-white' : 'rounded-control px-3 py-1 text-sm text-fg-muted hover:bg-surface-muted'}>
                  {x.label}
                </button>
              ))}
            </div>
            {tab === 'requirements' && (
              !planVersion ? <EmptyState title="Not analysed yet">{t.status === 'planning' ? 'Planning…' : 'Generate a plan to extract requirements.'}</EmptyState>
                : plan.status === 'loading' ? <LoadingState />
                  : plan.status === 'error' ? <ErrorState message={plan.error.message} onRetry={plan.reload} />
                    : plan.data && <RequirementList requirements={plan.data.requirements_list} />
            )}
            {tab === 'plan' && (
              !planVersion ? <EmptyState title="No plan yet" />
                : plan.status === 'loading' ? <LoadingState />
                  : plan.status === 'error' ? <ErrorState message={plan.error.message} onRetry={plan.reload} />
                    : plan.data && <PlanView plan={plan.data} />
            )}
            {(tab === 'changes' || tab === 'review' || tab === 'validation') && (
              !patchVersion ? <EmptyState title="No proposed changes yet">{t.current_plan_version ? 'Propose a patch from the current plan.' : 'Generate a plan first.'}</EmptyState>
                : !settled ? <LoadingState label="Review and validation are running…" />
                  : patch.status === 'loading' ? <LoadingState />
                    : patch.status === 'error' ? <ErrorState message={patch.error.message} onRetry={patch.reload} />
                      : patch.data && (
                        tab === 'changes' ? (
                          editPath ? (
                            <RevisionEditor task={t} version={patch.data.version} path={editPath} onDone={() => { setEditPath(null); task.reload(); }} />
                          ) : (
                            <div className="flex flex-col gap-4">
                              <PatchHeader patch={patch.data} />
                              <PatchFileList patch={patch.data} onEdit={actions.revise ? setEditPath : undefined} />
                            </div>
                          )
                        ) : tab === 'review' ? (
                          <ReviewSection taskId={t.id} version={patch.data.version} counts={patch.data.review_counts} />
                        ) : (
                          <ValidationList results={patch.data.validation} freshness={patch.data.freshness} />
                        )
                      )
            )}
            {tab === 'execution' && (
              <ExecutionPanel task={t} patchDigest={patch.status === 'ready' && patch.data ? patch.data.digest : null} onChanged={task.reload} />
            )}
            {tab === 'history' && (
              history.status === 'loading' ? <LoadingState />
                : history.status === 'error' ? <ErrorState message={history.error.message} onRetry={history.reload} />
                  : history.data && <HistoryView history={history.data} />
            )}
          </Card>
        </div>
        <div className="flex flex-col gap-6">
          <Card title="Task description" actions={actions.edit && !editing ? <Button variant="ghost" onClick={() => { setDraft(t.description); setEditing(true); }}>Edit</Button> : undefined}>
            {editing ? (
              <div className="flex flex-col gap-2">
                <TextArea id="task-edit" label="Description" rows={10} value={draft} maxLength={10000} onChange={(e) => setDraft(e.target.value)} />
                <p className="text-xs text-fg-muted">Saving outdates the current plan and patch and invalidates any decision.</p>
                <div className="flex gap-2">
                  <Button pending={pending} disabled={!draft.trim()} onClick={() => void act(async () => { await engineeringApi.update(t.id, { description: draft, expected_version: t.version }); setEditing(false); })}>Save</Button>
                  <Button variant="ghost" onClick={() => setEditing(false)}>Cancel</Button>
                </div>
              </div>
            ) : (
              <p className="whitespace-pre-wrap break-words text-sm">{t.description}</p>
            )}
          </Card>
          {t.status === 'awaiting_approval' && actions.decide && (
            <Card title="Approval">
              {patch.status === 'ready' ? <ApprovalPanel task={t} patch={patch.data} onDecided={task.reload} /> : <LoadingState />}
            </Card>
          )}
          {t.decision && (
            <Card title="Decision">
              <p className="text-sm">
                <TaskStatusBadge status={t.decision.decision} /> plan v{t.decision.plan_version}, patch v{t.decision.patch_version} on {formatDate(t.decision.decided_at)}.
              </p>
              {t.decision.comment && <p className="mt-1 break-words text-sm text-fg-muted">“{t.decision.comment}”</p>}
              <p className="mt-2 text-xs text-fg-muted">Recorded only; ForgeOS does not apply patches. Bound to digest <code className="break-all">{t.decision.patch_digest.slice(0, 16)}…</code></p>
            </Card>
          )}
          {!(t.role === 'owner' || t.role === 'editor') && (
            <Card title="Read-only"><p className="text-sm text-fg-muted">You have viewer access to this task.</p></Card>
          )}
        </div>
      </div>
    </div>
  );
}
