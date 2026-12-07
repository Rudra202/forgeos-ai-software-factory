'use client';

/**
 * "Rebuild with another provider" for a failed or cancelled latest build. Creates a new version; the failed one is kept.
 * This bar is the one place the full failure is stated (chat and the toast show only the headline).
 */

import { useState } from 'react';

import { ProviderPicker } from '@/features/ai/components';
import { appBuilderApi } from '@/features/appbuilder/api';
import { Icon } from '@/features/appbuilder/icons';
import { Btn } from '@/features/appbuilder/primitives';
import { useMutation } from '@/hooks/useApiData';
import { selectionBody } from '@/lib/aiProviders';
import { selectionBlocker, useAiSelection } from '@/lib/aiSelection';
import { actionErrorMessage } from '@/lib/api';
import { splitError, type VersionSummary } from '@/lib/appbuilder';

export function RebuildBar({ projectId, version, onQueued }: { projectId: string; version: VersionSummary; onQueued: (v: VersionSummary) => void }) {
  const { pending, run } = useMutation();
  const ai = useAiSelection();
  const [error, setError] = useState<string>();
  const used = version.provider ? `${version.provider}${version.model ? ` / ${version.model}` : ''}` : 'the default provider';
  const { headline, detail } = splitError(version.error);
  const cancelled = version.status === 'cancelled';
  const blocker = selectionBlocker(ai);
  return (
    <section aria-label={`Rebuild v${version.version}`} className="flex shrink-0 flex-col gap-2 rounded-card border border-danger/30 bg-surface px-3 py-2 text-xs">
      <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
        <Icon.XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-danger" />
        <div className="min-w-0 flex-1">
          <p className="text-fg">
            <strong className="text-danger">v{version.version} {cancelled ? 'was cancelled' : 'failed'}</strong>
            {!cancelled && <span className="text-fg-muted"> with {used}</span>}
            {!cancelled && version.error ? <>: {headline}</> : null}
          </p>
          <p className="text-fg-muted">
            {detail ? `${detail} ` : ''}Nothing was saved. Rebuild it as a new version, optionally with another provider.
          </p>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2 pl-6">
        <div className="min-w-0 flex-1">
          <ProviderPicker
            value={ai.selection}
            onChange={ai.setSelection}
            providers={ai.providers}
            providersStatus={ai.status}
            compact
            disabled={pending}
            idPrefix="ab-rebuild-ai"
          />
        </div>
        <Btn
          size="sm"
          variant="primary"
          pending={pending}
          disabled={blocker !== null}
          title={blocker ?? undefined}
          onClick={async () => {
            const res = await run(() => appBuilderApi.rebuild(projectId, version.version, selectionBody(ai.selection)));
            if (res.ok) {
              setError(undefined);
              onQueued(res.data);
            } else setError(actionErrorMessage(res.error));
          }}
        >
          <Icon.Refresh className="h-3 w-3" /> Rebuild v{version.version}
        </Btn>
      </div>
      {blocker && !error && <p className="pl-6 text-fg-muted">{blocker}</p>}
      {error && (
        <p role="alert" className="pl-6 text-danger">
          {error}
        </p>
      )}
    </section>
  );
}
