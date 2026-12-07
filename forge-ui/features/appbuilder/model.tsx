'use client';

/**
 * One line stating which provider/model a build will use. The choice itself is made in the global model selector
 * (header; mobile menu) so App Builder and workflows share it; this avoids a second dropdown next to every form.
 */

import { defaultLabel } from '@/lib/aiProviders';
import { selectionBlocker, useAiSelection } from '@/lib/aiSelection';

export function ModelNote({ className }: { className?: string }) {
  const ai = useAiSelection();
  const { selection, providers, status } = ai;
  const blocker = selectionBlocker(ai);
  let text: string;
  if (blocker) text = blocker;
  else if (status === 'loading') text = 'Model: loading…';
  else if (status === 'error' || !providers) text = 'Model: server default (provider list unavailable)';
  else if (selection) {
    const info = providers.providers.find((p) => p.key === selection.provider);
    const tier = info && info.free_tier !== 'verified' ? ` · free tier ${info.free_tier}` : '';
    text = `Model: ${info?.label ?? selection.provider} / ${selection.model ?? info?.default_model ?? 'default'}${tier}`;
  } else text = `Model: ${defaultLabel(providers.default).replace(/^Server default: /, 'server default, ')}`;
  return (
    <p className={className ?? 'text-[11px] text-fg-subtle'} title="Change the model in the header (Model). The choice applies to App Builder and workflows.">
      {text} · change it in the header
    </p>
  );
}
