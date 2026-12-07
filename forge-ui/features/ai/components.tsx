'use client';

import { useId, useState } from 'react';

import { Badge, Button, FOCUS_RING, cx } from '@/components/ui';
import { useApiData, useMutation } from '@/hooks/useApiData';
import { actionErrorMessage } from '@/lib/api';
import {
  FREE_TIER_LABELS,
  aiProvidersApi,
  connectionLabel,
  connectionTone,
  compactDefaultLabel,
  defaultLabel,
  freeTierTone,
  normalizeSelection,
  type ConnectionTest,
  type ProviderSelection,
  type ProvidersResponse,
} from '@/lib/aiProviders';

/**
 * THE provider/model picker (P3.2-B): every surface uses it, no other AI dropdowns exist.
 * Controlled: `value`/`onChange` (normally from `useAiSelection`). Pass `providers` (the hook's list) to avoid a second
 * request; omit it and the picker loads `/ai/providers` itself. `compact` renders one dense line for headers/toolbars.
 */

const SELECT_BASE = cx('min-w-0 rounded-control border border-line bg-surface text-fg disabled:cursor-not-allowed disabled:opacity-50', FOCUS_RING);
const SELECT = cx(SELECT_BASE, 'max-w-full px-2 py-1 text-sm');
const SELECT_COMPACT = cx(SELECT_BASE, 'max-w-[14rem] truncate px-1.5 py-0.5 text-xs');

const SHORT_TIER = { verified: 'Free · verified', attested: 'Free · attested', unverified: 'Free tier unverified' } as const;

export interface ProviderPickerViewProps {
  data: ProvidersResponse;
  value: ProviderSelection | null;
  onChange: (next: ProviderSelection | null) => void;
  disabled?: boolean;
  compact?: boolean;
  testing?: boolean;
  test?: ConnectionTest | null;
  testError?: string;
  onTest?: () => void;
  idPrefix?: string;
}

/** Pure view: provider/model selects, free-tier badge, note and connection-test state. */
export function ProviderPickerView({
  data, value, onChange, disabled, compact, testing, test, testError, onTest, idPrefix = 'ai',
}: ProviderPickerViewProps) {
  // Several pickers can share a page (global header + a form): a per-instance suffix keeps ids and labels unique
  // even when two callers pass the same (or no) idPrefix.
  const uid = `${idPrefix}-${useId().replace(/[^A-Za-z0-9_-]/g, '')}`;
  if (!data.selection_available) {
    return (
      <p className={cx('text-xs text-fg-muted', compact && 'truncate')} title={defaultLabel(data.default)}>
        {compact ? compactDefaultLabel(data.default, data.providers) : `${defaultLabel(data.default)}. Provider selection is not available on this server.`}
      </p>
    );
  }
  const selected = normalizeSelection(value, data);
  const info = selected ? data.providers.find((p) => p.key === selected.provider) ?? null : null;
  // Only while it still describes the current choice: another picker on the page may have changed provider or model.
  const showTest = test && test.provider === selected?.provider && (!selected?.model || test.model === selected.model);
  const select = compact ? SELECT_COMPACT : SELECT;

  return (
    <div className={compact ? 'flex min-w-0 flex-col gap-0.5 text-xs' : 'flex min-w-0 flex-col gap-1 text-sm'}>
      <div className={compact ? 'flex min-w-0 flex-wrap items-center gap-1.5' : 'flex min-w-0 flex-wrap items-center gap-2'}>
        <label htmlFor={`${uid}-provider`}
          className={compact ? 'sr-only' : 'text-xs font-medium text-fg-muted'}>AI provider</label>
        <select id={`${uid}-provider`} className={select} disabled={disabled} value={selected?.provider ?? ''}
          title={info ? info.label : defaultLabel(data.default)}
          onChange={(e) => {
            const next = data.providers.find((p) => p.key === e.target.value);
            onChange(next ? { provider: next.key, model: next.default_model } : null);
          }}>
          <option value="">{compact ? compactDefaultLabel(data.default, data.providers) : defaultLabel(data.default)}</option>
          {data.providers.map((p) => (
            <option key={p.key} value={p.key} disabled={!p.configured}>
              {p.label}{p.configured ? '' : ' (not configured)'}{p.configured && p.free_tier === 'unverified' ? ' (free tier unverified)' : ''}
            </option>
          ))}
        </select>
        {info && (
          <>
            <label htmlFor={`${uid}-model`} className="sr-only">Model</label>
            <select id={`${uid}-model`} className={select} disabled={disabled} value={selected?.model ?? info.default_model}
              title={selected?.model ?? info.default_model}
              onChange={(e) => onChange({ provider: info.key, model: e.target.value })}>
              {info.models.map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
            <span title={info.note ?? undefined}>
              <Badge tone={freeTierTone(info.free_tier)}>{compact ? SHORT_TIER[info.free_tier] : FREE_TIER_LABELS[info.free_tier]}</Badge>
            </span>
            {onTest && (
              <Button variant="ghost" size="sm" pending={testing} disabled={disabled} onClick={onTest}
                aria-label="Test connection to the selected provider">
                {compact ? 'Test' : 'Test connection'}
              </Button>
            )}
            {compact && showTest && (
              <span role="status" title={`${test.model} · ${test.latency_ms} ms${test.message ? ` · ${test.message}` : ''}`}>
                <Badge tone={connectionTone(test)}>{connectionLabel(test.kind)}</Badge>
              </span>
            )}
          </>
        )}
      </div>
      {!compact && info?.note && <p className="text-xs text-fg-muted">{info.note}</p>}
      {!compact && showTest && (
        <p role="status" className="flex flex-wrap items-center gap-2 text-xs">
          <Badge tone={connectionTone(test)}>{connectionLabel(test.kind)}</Badge>
          <span className="min-w-0 break-words text-fg-muted">{test.model} · {test.latency_ms} ms{test.message ? ` · ${test.message}` : ''}</span>
        </p>
      )}
      {testError && <p role="alert" className="text-xs text-danger">{testError}</p>}
    </div>
  );
}

export interface ProviderPickerProps {
  value: ProviderSelection | null;
  onChange: (next: ProviderSelection | null) => void;
  /** The `/ai/providers` list when the caller already has it (e.g. `useAiSelection().providers`); `null` = still loading. */
  providers?: ProvidersResponse | null;
  /** With `providers`: the caller's load state, so an error is not shown as "loading". */
  providersStatus?: 'loading' | 'ready' | 'error';
  compact?: boolean;
  disabled?: boolean;
  idPrefix?: string;
}

function usePickerTest(selected: ProviderSelection | null) {
  const { pending, run } = useMutation();
  const [test, setTest] = useState<ConnectionTest | null>(null);
  const [testError, setTestError] = useState<string>();
  return {
    pending, test, testError,
    reset: () => { setTest(null); setTestError(undefined); },
    // 0 tokens: the server only lists the provider's models.
    run: async () => {
      if (!selected) return;
      setTestError(undefined);
      setTest(null);
      const result = await run(() => aiProvidersApi.test(selected.provider, selected.model));
      if (result.ok) setTest(result.data);
      else setTestError(actionErrorMessage(result.error));
    },
  };
}

function PickerState({ status, compact }: { status: 'loading' | 'error'; compact?: boolean }) {
  const text = status === 'loading' ? 'Loading AI providers…' : 'AI providers unavailable; the server default is used.';
  return <p role="status" className={cx('text-xs text-fg-muted', compact && 'truncate')}>{text}</p>;
}

function PickerWithData({ data, value, onChange, compact, disabled, idPrefix }: Omit<ProviderPickerProps, 'providers'> & { data: ProvidersResponse }) {
  const selected = normalizeSelection(value, data);
  const t = usePickerTest(selected);
  return (
    <ProviderPickerView data={data} value={selected} disabled={disabled} compact={compact} idPrefix={idPrefix}
      testing={t.pending} test={t.test} testError={t.testError} onTest={() => void t.run()}
      onChange={(next) => { t.reset(); onChange(next); }} />
  );
}

function SelfLoadingPicker(props: Omit<ProviderPickerProps, 'providers'>) {
  const list = useApiData((signal) => aiProvidersApi.list(signal), []);
  if (list.status !== 'ready') return <PickerState status={list.status} compact={props.compact} />;
  return <PickerWithData {...props} data={list.data} />;
}

export function ProviderPicker({ providers, providersStatus, ...rest }: ProviderPickerProps) {
  if (providers === undefined) return <SelfLoadingPicker {...rest} />;
  if (providers === null) return <PickerState status={providersStatus === 'error' ? 'error' : 'loading'} compact={rest.compact} />;
  return <PickerWithData {...rest} data={providers} />;
}
