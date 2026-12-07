'use client';

/** Version history, compare and restore, and the ZIP export button. */

import { useState } from 'react';

import { appBuilderApi } from '@/features/appbuilder/api';
import { Icon } from '@/features/appbuilder/icons';
import { BuildStatusPill, Btn, cx, FOCUS_RING, Pill } from '@/features/appbuilder/primitives';
import { useToast } from '@/features/appbuilder/toast';
import { useMutation } from '@/hooks/useApiData';
import { actionErrorMessage } from '@/lib/api';
import {
  buildDuration,
  changedPathsDiff,
  compareVersions,
  kindLabel,
  sourceLabel,
  timeAgo,
  type VersionSummary,
} from '@/lib/appbuilder';

export function VersionHistory({
  versions,
  current,
  viewing,
  canEdit,
  busy,
  onView,
  onRestore,
  now = Date.now(),
}: {
  versions: VersionSummary[];
  current: number | null;
  viewing: number | null;
  canEdit: boolean;
  busy: boolean;
  onView: (v: number) => void;
  onRestore: (v: number) => void;
  now?: number;
}) {
  const [confirming, setConfirming] = useState<number | null>(null);
  const ordered = [...versions].sort((a, b) => b.version - a.version);
  return (
    <ol aria-label="Versions" className="flex flex-col">
      {ordered.map((v, i) => {
        const isCurrent = v.version === current;
        const isViewing = v.version === viewing;
        const label = sourceLabel(v);
        const canRestore = canEdit && v.status === 'succeeded' && current !== null && !isCurrent;
        return (
          <li key={v.version} className="relative flex gap-3 pb-4 pl-1 last:pb-0">
            {i < ordered.length - 1 && <span aria-hidden className="absolute top-5 left-[13px] h-[calc(100%-1rem)] w-px bg-zinc-200 dark:bg-zinc-800" />}
            <span
              aria-hidden
              className={cx(
                'relative z-10 mt-1.5 h-3 w-3 shrink-0 rounded-full ring-4 ring-white dark:ring-zinc-900',
                isCurrent ? 'bg-emerald-500' : v.status === 'failed' ? 'bg-red-400' : v.status === 'succeeded' ? 'bg-zinc-400' : 'bg-indigo-400',
              )}
            />
            <div
              className={cx(
                'min-w-0 flex-1 rounded-lg border px-3 py-2 transition-colors',
                isViewing ? 'border-indigo-300 bg-indigo-50/50 dark:border-indigo-800 dark:bg-indigo-950/30' : 'border-zinc-200/80 dark:border-zinc-800',
              )}
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-sm font-semibold">v{v.version}</span>
                <span className="text-xs text-zinc-500">
                  {kindLabel(v.kind)}
                  {v.source_version ? ` from v${v.source_version}` : ''}
                </span>
                {isCurrent && <Pill tone="green">current</Pill>}
                {isViewing && <Pill tone="indigo">viewing</Pill>}
                <span className="ml-auto">
                  <BuildStatusPill status={v.status} />
                </span>
              </div>
              <p className="mt-1 line-clamp-2 text-xs text-zinc-600 dark:text-zinc-400">{v.prompt}</p>
              <p className="mt-1 flex flex-wrap gap-x-2 text-[11px] text-zinc-400">
                <time dateTime={v.created_at} title={new Date(v.created_at).toLocaleString()}>
                  {timeAgo(v.created_at, now)}
                </time>
                {label && <span className={v.simulated ? 'text-amber-600 dark:text-amber-400' : ''}>{label}</span>}
                {v.status === 'succeeded' && (
                  <span>
                    {v.changed_paths.length} changed{v.deleted_paths.length ? ` · ${v.deleted_paths.length} deleted` : ''}
                  </span>
                )}
                {v.finished_at && <span>{buildDuration(v)}</span>}
              </p>
              {v.status === 'failed' && v.error && <p className="mt-1 text-xs text-red-700 dark:text-red-300">{v.error}</p>}
              {(v.status === 'succeeded' && !isViewing) || canRestore ? (
                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  {v.status === 'succeeded' && !isViewing && (
                    <Btn size="sm" variant="ghost" onClick={() => onView(v.version)}>
                      View
                    </Btn>
                  )}
                  {canRestore &&
                    (confirming === v.version ? (
                      <span className="flex flex-wrap items-center gap-1.5 text-xs motion-safe:animate-fb-fade-in">
                        <span className="text-zinc-600 dark:text-zinc-400">Create v{Math.max(...versions.map((x) => x.version)) + 1} with v{v.version}&apos;s files?</span>
                        <Btn
                          size="sm"
                          variant="primary"
                          disabled={busy}
                          onClick={() => {
                            setConfirming(null);
                            onRestore(v.version);
                          }}
                        >
                          Restore
                        </Btn>
                        <Btn size="sm" variant="ghost" onClick={() => setConfirming(null)}>
                          Cancel
                        </Btn>
                      </span>
                    ) : (
                      <Btn
                        size="sm"
                        variant="secondary"
                        disabled={busy}
                        title={busy ? 'Wait for the current build to finish.' : `Restore v${v.version} as a new version`}
                        onClick={() => setConfirming(v.version)}
                      >
                        <Icon.Restore className="h-3 w-3" /> Restore…
                      </Btn>
                    ))}
                </div>
              ) : null}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

export function CompareVersions({ versions }: { versions: VersionSummary[] }) {
  const ordered = [...versions].sort((a, b) => b.version - a.version);
  const [aNum, setA] = useState<number | null>(ordered[1]?.version ?? null);
  const [bNum, setB] = useState<number | null>(ordered[0]?.version ?? null);
  if (ordered.length < 2) return <p className="text-xs text-zinc-500">Compare needs at least two versions.</p>;
  const a = ordered.find((v) => v.version === aNum) ?? ordered[1]!;
  const b = ordered.find((v) => v.version === bNum) ?? ordered[0]!;
  const rows = compareVersions(a, b);
  const paths = changedPathsDiff(a, b);
  const select = (id: string, value: number, onChange: (n: number) => void, label: string) => (
    <label htmlFor={id} className="flex items-center gap-1 text-xs text-zinc-500">
      <span className="sr-only">{label}</span>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className={cx('h-7 rounded-md border border-zinc-200 bg-white px-1.5 text-xs text-zinc-800 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100', FOCUS_RING)}
      >
        {ordered.map((v) => (
          <option key={v.version} value={v.version}>
            v{v.version} · {kindLabel(v.kind).toLowerCase()}
          </option>
        ))}
      </select>
    </label>
  );
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-2">
        {select('cmp-a', a.version, setA, 'First version')}
        <span className="text-xs text-zinc-400">vs</span>
        {select('cmp-b', b.version, setB, 'Second version')}
      </div>
      <table className="w-full table-fixed text-xs">
        <caption className="sr-only">
          Metadata of v{a.version} and v{b.version}
        </caption>
        <thead>
          <tr className="text-left text-zinc-400">
            <th scope="col" className="w-1/3 py-1 font-medium">
              Field
            </th>
            <th scope="col" className="py-1 font-medium">
              v{a.version}
            </th>
            <th scope="col" className="py-1 font-medium">
              v{b.version}
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
          {rows.map((r) => (
            <tr key={r.label} className={r.differs ? 'text-zinc-900 dark:text-zinc-100' : 'text-zinc-500'}>
              <th scope="row" className="py-1 pr-2 text-left font-normal text-zinc-500">
                {r.label}
              </th>
              <td className={cx('py-1 pr-2 break-words', r.differs && 'font-medium')}>{r.a}</td>
              <td className={cx('py-1 break-words', r.differs && 'font-medium')}>{r.b}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {(paths.onlyA.length > 0 || paths.onlyB.length > 0 || paths.both.length > 0) && (
        <div className="grid gap-2 text-[11px] sm:grid-cols-3">
          {[
            [`Only v${a.version} touched`, paths.onlyA],
            [`Both touched`, paths.both],
            [`Only v${b.version} touched`, paths.onlyB],
          ].map(([title, list]) => (
            <div key={title as string}>
              <p className="mb-0.5 font-medium text-zinc-500">{title as string}</p>
              <ul className="font-mono text-zinc-600 dark:text-zinc-400">
                {(list as string[]).length === 0 ? <li className="text-zinc-400">—</li> : (list as string[]).map((p) => <li key={p} className="truncate" title={p}>{p}</li>)}
              </ul>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** Download a version as ZIP via fetch, so success and failure are both reported. */
export function ExportButton({ projectId, version, appName }: { projectId: string; version: number | null; appName: string }) {
  const toast = useToast();
  const { pending, run } = useMutation();
  const disabledReason = version === null ? 'No successful version to download yet.' : null;
  return (
    <Btn
      variant="primary"
      pending={pending}
      disabled={disabledReason !== null}
      title={disabledReason ?? `Download v${version} as a ZIP`}
      onClick={async () => {
        if (version === null) return;
        const res = await run(() => appBuilderApi.downloadZip(projectId, version));
        if (!res.ok) {
          toast.push('error', 'Download failed', actionErrorMessage(res.error));
          return;
        }
        const url = URL.createObjectURL(res.data.blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = res.data.filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
        toast.push('success', `Downloaded ${appName} v${version}`, `${res.data.filename} · run it with npm install && npm run dev`);
      }}
    >
      <Icon.Download className="h-3.5 w-3.5" />
      <span className="hidden sm:inline">Download ZIP</span>
      <span className="sm:hidden">ZIP</span>
      {version !== null && <span className="opacity-70">v{version}</span>}
    </Btn>
  );
}
