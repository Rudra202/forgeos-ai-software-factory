'use client';

/**
 * The user's preferred AI provider/model (P3.2-A): one choice shared by App Builder and engineering workflows.
 *
 * * Persisted per browser in localStorage (`forgeos.ai.selection.v1`, value `{provider, model} | null`; null = server
 *   default). No backend storage: each job/build still records the selection it actually ran with.
 * * Validated against GET /ai/providers on load with `normalizeSelection` (lib/aiProviders.ts, the single source of
 *   selection rules): an unknown, removed or unconfigured provider falls back to the server default, and a model that
 *   is no longer offered falls back to that provider's default model. Nothing is ever auto-selected: only a choice the
 *   user made is restored, and unverified models stay visibly marked by the picker.
 * * Every hook instance (and other tabs) stays in sync through a custom event and the `storage` event.
 * * Keys are never stored or shown: only provider and model identifiers.
 */

import { useCallback, useEffect, useState } from 'react';

import { useApiData } from '@/hooks/useApiData';
import { aiProvidersApi, normalizeSelection, type ProviderSelection, type ProvidersResponse } from '@/lib/aiProviders';

export const AI_SELECTION_KEY = 'forgeos.ai.selection.v1';
const CHANGE_EVENT = 'forgeos:ai-selection';
const ID = /^[A-Za-z0-9._:/-]{1,100}$/;

/** Parse a stored value strictly; anything unexpected is treated as "server default". */
export function parseStoredSelection(raw: string | null): ProviderSelection | null {
  if (!raw) return null;
  try {
    const value: unknown = JSON.parse(raw);
    if (!value || typeof value !== 'object') return null;
    const { provider, model } = value as Record<string, unknown>;
    if (typeof provider !== 'string' || !/^[a-z0-9_-]{1,32}$/.test(provider)) return null;
    if (model !== null && model !== undefined && (typeof model !== 'string' || !ID.test(model))) return null;
    return { provider, model: typeof model === 'string' ? model : null };
  } catch {
    return null;
  }
}

export function readStoredSelection(): ProviderSelection | null {
  if (typeof window === 'undefined') return null;
  try {
    return parseStoredSelection(window.localStorage.getItem(AI_SELECTION_KEY));
  } catch {
    return null; // storage disabled (privacy mode): behave as "server default"
  }
}

export function writeStoredSelection(selection: ProviderSelection | null): void {
  if (typeof window === 'undefined') return;
  try {
    if (selection) window.localStorage.setItem(AI_SELECTION_KEY, JSON.stringify({ provider: selection.provider, model: selection.model }));
    else window.localStorage.removeItem(AI_SELECTION_KEY);
  } catch {
    // storage unavailable: the choice still applies to this page until reload
  }
  window.dispatchEvent(new CustomEvent(CHANGE_EVENT));
}

export type AiSelectionStatus = 'loading' | 'ready' | 'error';

export interface AiSelectionState {
  /** The validated selection (null = server default). */
  selection: ProviderSelection | null;
  setSelection: (next: ProviderSelection | null) => void;
  /** GET /ai/providers result once loaded. */
  providers: ProvidersResponse | null;
  status: AiSelectionStatus;
  error?: string;
  refresh: () => void;
  /**
   * The user chose a provider, but the list has not loaded (or failed), so the choice cannot be confirmed yet. While
   * true, `selection` is null: callers that start model work must wait instead of silently using the server default.
   */
  unconfirmed: boolean;
}

/** Why model work cannot start yet, or null. One wording for every form that submits a selection. */
export function selectionBlocker(ai: Pick<AiSelectionState, 'unconfirmed' | 'status'>): string | null {
  if (!ai.unconfirmed) return null;
  return ai.status === 'error'
    ? 'Your chosen model cannot be confirmed (the provider list did not load). Retry, or pick Server default in the header.'
    : 'Loading your chosen model…';
}

export function useAiSelection(): AiSelectionState {
  const list = useApiData((signal) => aiProvidersApi.list(signal), []);
  // Read after mount only: the server render and the first client render agree ("server default").
  const [stored, setStored] = useState<ProviderSelection | null>(null);

  useEffect(() => {
    const sync = () => setStored(readStoredSelection());
    sync();
    const onStorage = (e: StorageEvent) => {
      if (e.key === null || e.key === AI_SELECTION_KEY) sync();
    };
    window.addEventListener(CHANGE_EVENT, sync);
    window.addEventListener('storage', onStorage);
    return () => {
      window.removeEventListener(CHANGE_EVENT, sync);
      window.removeEventListener('storage', onStorage);
    };
  }, []);

  const providers = list.status === 'ready' ? list.data : null;
  const setSelection = useCallback((next: ProviderSelection | null) => {
    setStored(next);
    writeStoredSelection(next);
  }, []);

  return {
    // Until the provider list is known nothing is sent: a stale stored choice never reaches the API unvalidated.
    selection: providers ? normalizeSelection(stored, providers) : null,
    setSelection,
    providers,
    status: list.status === 'ready' ? 'ready' : list.status === 'error' ? 'error' : 'loading',
    error: list.status === 'error' ? list.error.message : undefined,
    refresh: list.reload,
    unconfirmed: stored !== null && !providers,
  };
}
