/** Persisted provider/model choice (P3.2-A) and the build-error splitter. Pure functions; no network. */

import { beforeEach, describe, expect, it } from 'vitest';

import { normalizeSelection, type ProvidersResponse } from '../lib/aiProviders';
import { AI_SELECTION_KEY, parseStoredSelection, readStoredSelection, selectionBlocker, writeStoredSelection } from '../lib/aiSelection';
import { splitError } from '../lib/appbuilder';

const providers: ProvidersResponse = {
  selection_available: true,
  default: { mode: 'real', provider: 'groq', model: 'openai/gpt-oss-120b' },
  providers: [
    { key: 'groq', label: 'Groq', configured: true, models: ['openai/gpt-oss-20b', 'openai/gpt-oss-120b'], default_model: 'openai/gpt-oss-120b', free_tier: 'verified', note: null },
    { key: 'gemini', label: 'Gemini', configured: false, models: ['gemini-2.5-flash'], default_model: 'gemini-2.5-flash', free_tier: 'unverified', note: null },
  ],
};

describe('stored AI selection', () => {
  it('parses only well-formed {provider, model} values', () => {
    expect(parseStoredSelection(JSON.stringify({ provider: 'groq', model: 'openai/gpt-oss-20b' }))).toEqual({ provider: 'groq', model: 'openai/gpt-oss-20b' });
    expect(parseStoredSelection(JSON.stringify({ provider: 'groq' }))).toEqual({ provider: 'groq', model: null });
    for (const bad of [null, '', 'not json', '[]', '{"provider":"GROQ!"}', '{"provider":"groq","model":"x y"}', '{"provider":"groq","model":5}', '{"model":"m"}']) {
      expect(parseStoredSelection(bad)).toBeNull();
    }
  });

  it('never keeps a choice the server no longer offers, and never invents one', () => {
    expect(normalizeSelection(null, providers)).toBeNull(); // no stored choice: server default, nothing auto-picked
    expect(normalizeSelection({ provider: 'gemini', model: 'gemini-2.5-flash' }, providers)).toBeNull(); // unconfigured
    expect(normalizeSelection({ provider: 'openrouter', model: 'x:free' }, providers)).toBeNull(); // not offered
    expect(normalizeSelection({ provider: 'groq', model: 'paid/model' }, providers)).toEqual({ provider: 'groq', model: 'openai/gpt-oss-120b' });
    expect(normalizeSelection({ provider: 'groq', model: 'openai/gpt-oss-20b' }, { ...providers, selection_available: false })).toBeNull();
  });

  describe('localStorage round trip', () => {
    const store = new Map<string, string>();
    beforeEach(() => {
      store.clear();
      const events: string[] = [];
      Object.assign(globalThis, {
        window: {
          localStorage: {
            getItem: (k: string) => store.get(k) ?? null,
            setItem: (k: string, v: string) => void store.set(k, v),
            removeItem: (k: string) => void store.delete(k),
          },
          dispatchEvent: (e: Event) => events.push(e.type),
        },
        CustomEvent: class extends Event {},
      });
    });

    it('stores only identifiers under the versioned key and clears on null', () => {
      writeStoredSelection({ provider: 'groq', model: 'openai/gpt-oss-20b' });
      expect(JSON.parse(store.get(AI_SELECTION_KEY)!)).toEqual({ provider: 'groq', model: 'openai/gpt-oss-20b' });
      expect(readStoredSelection()).toEqual({ provider: 'groq', model: 'openai/gpt-oss-20b' });
      writeStoredSelection(null);
      expect(store.has(AI_SELECTION_KEY)).toBe(false);
      expect(readStoredSelection()).toBeNull();
    });
  });
});

describe('splitError', () => {
  it('separates the headline from the hint so the failure is stated in full only once', () => {
    const e = 'AI provider error (truncated): Model output was truncated (max_tokens reached) The model hit its output-token cap. Describe a smaller app.';
    expect(splitError(e)).toEqual({
      headline: 'AI provider error (truncated): Model output was truncated (max_tokens reached)',
      detail: 'The model hit its output-token cap. Describe a smaller app.',
    });
    expect(splitError('Internal error (RuntimeError)')).toEqual({ headline: 'Internal error (RuntimeError)', detail: '' });
    expect(splitError(null)).toEqual({ headline: 'Failed', detail: '' });
  });
});

describe('selectionBlocker', () => {
  it('lets model work start when nothing is pending', () => {
    expect(selectionBlocker({ unconfirmed: false, status: 'ready' })).toBeNull();
    expect(selectionBlocker({ unconfirmed: false, status: 'error' })).toBeNull();
  });

  it('blocks while a chosen model cannot be confirmed, never falling back silently', () => {
    expect(selectionBlocker({ unconfirmed: true, status: 'loading' })).toMatch(/Loading your chosen model/);
    expect(selectionBlocker({ unconfirmed: true, status: 'error' })).toMatch(/cannot be confirmed.*Server default/);
  });
});
