'use client';

/** User-controlled sign-off on one succeeded version. Recording a decision never runs, previews or deploys code. */

import { useState } from 'react';

import { appBuilderApi } from '@/features/appbuilder/api';
import { Icon } from '@/features/appbuilder/icons';
import { Btn, cx, FOCUS_RING, Pill } from '@/features/appbuilder/primitives';
import { useToast } from '@/features/appbuilder/toast';
import { useMutation } from '@/hooks/useApiData';
import { actionErrorMessage } from '@/lib/api';
import { timeAgo, type Approval, type VersionDetail } from '@/lib/appbuilder';

const LABEL: Record<Approval['decision'], string> = {
  approved: 'Approved',
  changes_requested: 'Changes requested',
  pending: 'Awaiting review',
};
const TONE = { approved: 'green', changes_requested: 'red', pending: 'amber' } as const;

export function ApprovalBar({
  projectId,
  version,
  canEdit,
  onDecided,
  onShowReview,
}: {
  projectId: string;
  version: VersionDetail;
  canEdit: boolean;
  onDecided: () => void;
  /** Opens the Review tab (findings) next to the decision. */
  onShowReview?: () => void;
}) {
  const toast = useToast();
  const { pending, run } = useMutation();
  const [note, setNote] = useState('');
  const approval: Approval = version.approval ?? { version: version.version, decision: 'pending', note: null, by: null, at: null };
  const findings = [...(version.inspection ?? []), ...(version.review ?? [])];
  const errors = findings.filter((f) => f.severity === 'error').length;

  async function decide(decision: 'approved' | 'changes_requested') {
    const res = await run(() =>
      appBuilderApi.decide(projectId, version.version, { decision, note: note.trim() || undefined, expected: approval.decision }),
    );
    if (res.ok) {
      toast.push(decision === 'approved' ? 'success' : 'info', `v${version.version}: ${LABEL[decision].toLowerCase()}`, 'Recorded in the audit log. Nothing was run or deployed.');
      setNote('');
      onDecided();
    } else {
      toast.push('error', 'Could not record the decision', actionErrorMessage(res.error));
      // Someone else decided first: reload so the bar shows their decision and the next click sends the current one.
      if (res.error.status === 409) onDecided();
    }
  }

  return (
    <section
      aria-label={`Review decision for v${version.version}`}
      className="flex shrink-0 flex-wrap items-center gap-2 text-xs"
    >
      <Icon.Shield className="h-3.5 w-3.5 text-fg-subtle" />
      <span className="font-medium">v{version.version} review</span>
      <Pill tone={TONE[approval.decision]}>{LABEL[approval.decision]}</Pill>
      {approval.by && (
        <span className="text-fg-subtle">
          by {approval.by}
          {approval.at ? ` · ${timeAgo(approval.at)}` : ''}
          {approval.note ? ` · “${approval.note}”` : ''}
        </span>
      )}
      {version.simulated && <span className="text-warning">Demo template output, not AI.</span>}
      {errors > 0 && approval.decision !== 'approved' && (
        <span className="text-danger">
          {errors} error finding{errors === 1 ? '' : 's'}:{' '}
          {onShowReview ? (
            <button type="button" onClick={onShowReview} className={cx('underline underline-offset-2', FOCUS_RING)}>
              check the Review tab first.
            </button>
          ) : (
            'check the Review tab first.'
          )}
        </span>
      )}
      {canEdit && (
        <div className="ml-auto flex items-center gap-2">
          <label className="sr-only" htmlFor="approval-note">Review note (optional)</label>
          <input
            id="approval-note"
            value={note}
            maxLength={2000}
            onChange={(e) => setNote(e.target.value)}
            placeholder="Note (optional)"
            className={cx('h-7 w-44 rounded-control border border-line-strong bg-surface px-2 text-xs placeholder:text-fg-subtle', FOCUS_RING)}
          />
          <Btn size="sm" variant="secondary" pending={pending} disabled={approval.decision === 'changes_requested' && !note.trim()} onClick={() => decide('changes_requested')}>
            Request changes
          </Btn>
          <Btn size="sm" variant="primary" pending={pending} disabled={approval.decision === 'approved'} onClick={() => decide('approved')}>
            <Icon.Check className="h-3 w-3" /> Approve
          </Btn>
        </div>
      )}
    </section>
  );
}
