'use client';

/** Plan and Review tabs: what the agent planned, and what inspection/review found. */

import { Icon } from '@/features/appbuilder/icons';
import { cx, EmptyHint, FOCUS_RING, Pill } from '@/features/appbuilder/primitives';
import { findingCounts, sortFindings, type Finding, type ReviewOutcome, type VersionDetail } from '@/lib/appbuilder';

const REQ_KIND: Record<string, string> = { functional: 'Functional', non_functional: 'Non-functional', assumption: 'Assumption' };

export function PlanView({ version, existing, onOpenFile }: { version: VersionDetail; existing: Set<string>; onOpenFile: (path: string) => void }) {
  const reqs = version.requirements ?? [];
  const plan = version.plan ?? null;
  if (reqs.length === 0 && !plan) {
    return (
      <EmptyHint icon={<Icon.List className="h-5 w-5" />} title="No plan recorded">
        {version.kind === 'restore'
          ? 'Restored versions copy files from an earlier version without a new plan.'
          : 'This version was built without a recorded plan (for example, before the agent pipeline existed).'}
      </EmptyHint>
    );
  }
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-6 overflow-y-auto p-4 motion-safe:animate-fb-fade-in">
      {version.simulated && (
        <p className="rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-xs text-warning">
          Demo mode: this plan was produced deterministically from your prompt and the demo template, not by AI.
        </p>
      )}
      {reqs.length > 0 && (
        <section aria-labelledby="plan-reqs">
          <h3 id="plan-reqs" className="mb-2 text-sm font-semibold">
            Requirements <span className="font-normal text-fg-subtle">({reqs.length})</span>
          </h3>
          <ul className="flex flex-col gap-1.5">
            {reqs.map((r) => (
              <li key={r.id} className="flex items-start gap-2 rounded-lg border border-line px-3 py-2 text-sm">
                <span className="mt-0.5 font-mono text-[11px] text-fg-subtle">{r.id}</span>
                <span className="flex-1">{r.text}</span>
                <Pill tone={r.kind === 'assumption' ? 'amber' : r.kind === 'non_functional' ? 'neutral' : 'indigo'}>{REQ_KIND[r.kind] ?? r.kind}</Pill>
              </li>
            ))}
          </ul>
        </section>
      )}
      {plan && (
        <>
          {plan.summary && (
            <section aria-labelledby="plan-summary">
              <h3 id="plan-summary" className="mb-1 text-sm font-semibold">
                Approach
              </h3>
              <p className="text-sm whitespace-pre-line text-fg-muted">{plan.summary}</p>
            </section>
          )}
          {plan.files.length > 0 && (
            <section aria-labelledby="plan-files">
              <h3 id="plan-files" className="mb-2 text-sm font-semibold">
                Planned files <span className="font-normal text-fg-subtle">({plan.files.length})</span>
              </h3>
              <ul className="divide-y divide-line rounded-lg border border-line">
                {plan.files.map((f) => (
                  <li key={f.path} className="flex flex-col gap-0.5 px-3 py-2 text-sm sm:flex-row sm:items-baseline sm:gap-3">
                    {existing.has(f.path) ? (
                      <button type="button" onClick={() => onOpenFile(f.path)} className={cx('shrink-0 text-left font-mono text-xs text-accent hover:underline', FOCUS_RING)}>
                        {f.path}
                      </button>
                    ) : (
                      <span className="shrink-0 font-mono text-xs text-fg-subtle" title="Not in this version's files">
                        {f.path}
                      </span>
                    )}
                    <span className="text-fg-muted">{f.purpose}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {plan.decisions.length > 0 && (
            <section aria-labelledby="plan-decisions">
              <h3 id="plan-decisions" className="mb-2 text-sm font-semibold">
                Key decisions
              </h3>
              <ul className="flex list-disc flex-col gap-1 pl-5 text-sm text-fg-muted">
                {plan.decisions.map((d, i) => (
                  <li key={i}>{d}</li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  );
}

const SEV_STYLE = {
  error: { tone: 'red' as const, icon: Icon.XCircle, cls: 'text-danger', label: 'Error' },
  warning: { tone: 'amber' as const, icon: Icon.Alert, cls: 'text-warning', label: 'Warning' },
  info: { tone: 'neutral' as const, icon: Icon.Info, cls: 'text-fg-subtle', label: 'Info' },
};

function FindingList({ findings, existing, onOpenFile }: { findings: Finding[]; existing: Set<string>; onOpenFile: (p: string) => void }) {
  return (
    <ul className="flex flex-col gap-1.5">
      {sortFindings(findings).map((f) => {
        const s = SEV_STYLE[f.severity] ?? SEV_STYLE.info;
        const Glyph = s.icon;
        const canOpen = f.path !== null && existing.has(f.path);
        const body = (
          <>
            <Glyph className={cx('mt-0.5 h-4 w-4 shrink-0', s.cls)} />
            <span className="min-w-0 flex-1">
              <span className="block text-sm text-fg">{f.message}</span>
              {f.path && <span className={cx('mt-0.5 block font-mono text-[11px]', canOpen ? 'text-accent' : 'text-fg-subtle')}>{f.path}</span>}
            </span>
            <span className="sr-only">Severity: {s.label}.</span>
            <span className="font-mono text-[10px] text-fg-subtle">{f.id}</span>
          </>
        );
        return (
          <li key={`${f.source}:${f.id}`}>
            {canOpen ? (
              <button
                type="button"
                onClick={() => onOpenFile(f.path!)}
                title={`Open ${f.path}`}
                className={cx('flex w-full items-start gap-2 rounded-lg border border-line px-3 py-2 text-left transition-colors hover:border-accent hover:bg-accent-soft', FOCUS_RING)}
              >
                {body}
              </button>
            ) : (
              <div className="flex items-start gap-2 rounded-lg border border-line px-3 py-2">{body}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export function SeverityCounts({ findings }: { findings: Finding[] }) {
  const c = findingCounts(findings);
  return (
    <span className="flex items-center gap-1">
      {c.error > 0 && <Pill tone="red">{c.error} error{c.error === 1 ? '' : 's'}</Pill>}
      {c.warning > 0 && <Pill tone="amber">{c.warning} warning{c.warning === 1 ? '' : 's'}</Pill>}
      {c.info > 0 && <Pill>{c.info} info</Pill>}
    </span>
  );
}

export function ReviewView({
  version,
  existing,
  aiReviewEnabled,
  reviewed,
  onOpenFile,
}: {
  version: VersionDetail;
  existing: Set<string>;
  aiReviewEnabled: boolean | undefined;
  /** From the review stage's events; anything but `reviewed` is shown as "Not reviewed". */
  reviewed: ReviewOutcome;
  onOpenFile: (path: string) => void;
}) {
  const inspection = version.inspection ?? [];
  const review = version.review ?? [];
  const recorded = version.inspection !== undefined || version.review !== undefined;
  if (!recorded) {
    return (
      <EmptyHint icon={<Icon.Shield className="h-5 w-5" />} title="No review recorded">
        This version was built before inspection and review were recorded.
      </EmptyHint>
    );
  }
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-6 overflow-y-auto p-4 motion-safe:animate-fb-fade-in">
      {version.improved && (
        <p className="flex items-center gap-2 rounded-lg border border-success/30 bg-success-soft px-3 py-2 text-xs text-success">
          <Icon.Sparkles className="h-3.5 w-3.5" /> The agent improved the files after review. Findings below are from the final files.
        </p>
      )}
      <section aria-labelledby="rv-inspection">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <h3 id="rv-inspection" className="text-sm font-semibold">
            Static inspection
          </h3>
          <SeverityCounts findings={inspection} />
        </div>
        <p className="mb-2 text-xs text-fg-subtle">Deterministic checks of the source. Nothing was executed.</p>
        {inspection.length === 0 ? (
          <p className="flex items-center gap-2 text-sm text-success">
            <Icon.Check className="h-4 w-4" /> No issues found by inspection.
          </p>
        ) : (
          <FindingList findings={inspection} existing={existing} onOpenFile={onOpenFile} />
        )}
      </section>
      <section aria-labelledby="rv-review">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <h3 id="rv-review" className="text-sm font-semibold">
            AI code review
          </h3>
          {reviewed === 'reviewed' ? <Pill tone="green">Reviewed</Pill> : <Pill tone="amber">Not reviewed</Pill>}
          <SeverityCounts findings={review} />
        </div>
        {reviewed !== 'reviewed' ? (
          <p className="text-sm text-warning">
            {version.simulated || reviewed === 'skipped'
              ? 'The code was not reviewed: AI review needs a configured provider (this version is demo output).'
              : aiReviewEnabled === false
                ? 'The code was not reviewed: AI review is turned off for this server.'
                : 'The code was not reviewed: the AI review was unavailable for this build.'}
          </p>
        ) : review.length === 0 ? (
          <p className="text-sm text-fg-subtle">The AI review reported no findings.</p>
        ) : (
          <FindingList findings={review} existing={existing} onOpenFile={onOpenFile} />
        )}
      </section>
    </div>
  );
}
