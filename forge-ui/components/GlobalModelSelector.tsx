'use client';

/**
 * The header's AI provider/model selector. Same shared selection (useAiSelection: localStorage, validated against
 * GET /ai/providers) and the same ProviderPicker as every page, so a choice made here is what Engineering and the App
 * Builder use next, and vice versa. Jobs and builds keep the selection they ran with.
 */

import { ProviderPicker } from '@/features/ai/components';
import { useAiSelection } from '@/lib/aiSelection';

export function GlobalModelSelector() {
  const { selection, setSelection, providers, status } = useAiSelection();
  return (
    <div className="flex min-w-0 items-center gap-2" role="group" aria-label="AI model for new work">
      <span className="hidden text-xs font-medium text-fg-subtle lg:inline">Model</span>
      <ProviderPicker
        compact
        idPrefix="global-ai"
        value={selection}
        onChange={setSelection}
        providers={providers}
        providersStatus={status}
      />
    </div>
  );
}
