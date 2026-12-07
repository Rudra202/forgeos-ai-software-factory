'use client';

/** File explorer, code viewer and diff view. Source is always rendered as React text nodes (escaped). */

import { useMemo, useState, type KeyboardEvent } from 'react';

import { FileGlyph, Icon } from '@/features/appbuilder/icons';
import { cx, EmptyHint, FOCUS_RING, IconBtn, Pill } from '@/features/appbuilder/primitives';
import {
  ancestors,
  diffHunks,
  diffStats,
  FILE_KIND_LABEL,
  fileKind,
  fileTree,
  formatBytes,
  lineDiff,
  tokenizeLines,
  visibleRows,
  type AppFile,
  type TokenType,
} from '@/lib/appbuilder';

// ---- Explorer ------------------------------------------------------------------------------------

export function FileExplorer({
  files,
  selected,
  changed,
  added,
  onSelect,
  filter = '',
}: {
  files: AppFile[];
  selected: string | null;
  changed: string[];
  /** Paths new in this version (subset of changed); marked "A" instead of "M". */
  added?: string[];
  onSelect: (path: string) => void;
  filter?: string;
}) {
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const sizes = useMemo(() => new Map(files.map((f) => [f.path, f.size])), [files]);
  const changedSet = useMemo(() => new Set(changed), [changed]);
  const addedSet = useMemo(() => new Set(added ?? []), [added]);
  const q = filter.trim().toLowerCase();
  const paths = files.map((f) => f.path).filter((p) => !q || p.toLowerCase().includes(q));
  const rows = fileTree(paths);
  // A selected file is always revealed; a filter shows everything that matches.
  const effectiveCollapsed = q ? new Set<string>() : new Set([...collapsed].filter((d) => !(selected && ancestors(selected).includes(d))));
  const shown = visibleRows(rows, effectiveCollapsed);

  const toggle = (dir: string) =>
    setCollapsed((c) => {
      const n = new Set(c);
      if (n.has(dir)) n.delete(dir);
      else n.add(dir);
      return n;
    });

  const onKeyDown = (e: KeyboardEvent<HTMLUListElement>) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const items = Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>('button[data-tree-item]'));
    const i = items.indexOf(document.activeElement as HTMLButtonElement);
    const n = e.key === 'ArrowDown' ? Math.min(items.length - 1, i + 1) : Math.max(0, i - 1);
    items[n]?.focus();
    e.preventDefault();
  };

  if (paths.length === 0) {
    return <p className="px-3 py-4 text-xs text-zinc-500">{q ? 'No files match.' : 'No files in this version.'}</p>;
  }

  return (
    <ul aria-label="Generated files" className="flex flex-col py-1 text-[13px]" onKeyDown={onKeyDown}>
      {shown.map((row) => {
        const pad = { paddingLeft: `${row.depth * 14 + 8}px` };
        if (row.isDir) {
          const open = !effectiveCollapsed.has(row.path);
          return (
            <li key={`d:${row.path}`}>
              <button
                type="button"
                data-tree-item
                aria-expanded={open}
                onClick={() => toggle(row.path)}
                style={pad}
                className={cx('flex h-7 w-full items-center gap-1 pr-2 text-left text-zinc-600 transition-colors hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800/70', FOCUS_RING)}
              >
                <Icon.ChevronRight className={cx('h-3.5 w-3.5 shrink-0 text-zinc-400 transition-transform duration-150', open && 'rotate-90')} />
                {open ? <Icon.FolderOpen className="h-4 w-4 shrink-0 text-indigo-400" /> : <Icon.Folder className="h-4 w-4 shrink-0 text-indigo-400" />}
                <span className="truncate">{row.name}</span>
              </button>
            </li>
          );
        }
        const isSel = selected === row.path;
        const mark = changedSet.has(row.path) ? (addedSet.has(row.path) ? 'A' : 'M') : null;
        return (
          <li key={`f:${row.path}`}>
            <button
              type="button"
              data-tree-item
              onClick={() => onSelect(row.path)}
              aria-current={isSel ? 'true' : undefined}
              title={`${row.path} · ${FILE_KIND_LABEL[fileKind(row.path)]} · ${formatBytes(sizes.get(row.path) ?? 0)}`}
              style={{ paddingLeft: `${row.depth * 14 + 26}px` }}
              className={cx(
                'group relative flex h-7 w-full items-center gap-1.5 pr-2 text-left transition-colors duration-150',
                FOCUS_RING,
                isSel
                  ? 'bg-indigo-50 text-indigo-900 dark:bg-indigo-950/70 dark:text-indigo-100'
                  : 'text-zinc-700 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800/70',
              )}
            >
              {isSel && <span aria-hidden className="absolute inset-y-1 left-0 w-0.5 rounded-full bg-indigo-500 motion-safe:animate-fb-fade-in" />}
              <FileGlyph kind={fileKind(row.path)} />
              <span className="min-w-0 flex-1 truncate">{row.name}</span>
              {mark && (
                <span
                  title={mark === 'A' ? 'Added in this version' : 'Changed in this version'}
                  className={cx('font-mono text-[10px] font-bold', mark === 'A' ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400')}
                >
                  {mark}
                  <span className="sr-only">{mark === 'A' ? ' (added in this version)' : ' (changed in this version)'}</span>
                </span>
              )}
            </button>
          </li>
        );
      })}
    </ul>
  );
}

// ---- Code viewer ---------------------------------------------------------------------------------

const TOKEN_CLASS: Record<TokenType, string> = {
  comment: 'text-zinc-500 italic',
  string: 'text-emerald-300',
  keyword: 'text-violet-300',
  number: 'text-amber-300',
  tag: 'text-sky-300',
  plain: '',
};

export function CodeViewer({ file, wrap = false }: { file: AppFile | null; wrap?: boolean }) {
  const kind = file ? fileKind(file.path) : 'text';
  const lines = useMemo(() => (file ? tokenizeLines(file.content, kind) : []), [file, kind]);
  if (!file) {
    return (
      <EmptyHint icon={<Icon.Code className="h-5 w-5" />} title="Select a file">
        Choose a file in the explorer to read its source.
      </EmptyHint>
    );
  }
  const gutter = String(lines.length).length;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <p className="sr-only">
        {file.path}, {lines.length} lines, {formatBytes(file.size)}
      </p>
      <pre
        tabIndex={0}
        aria-label={`Source of ${file.path}`}
        className={cx(
          'min-h-0 flex-1 overflow-auto bg-zinc-950 py-3 font-mono text-[12.5px] leading-[1.6] text-zinc-100 motion-safe:animate-fb-fade-in',
          FOCUS_RING,
        )}
      >
        <code className={cx('block', !wrap && 'min-w-max')}>
          {lines.map((tokens, i) => (
            <span key={i} className={cx('flex hover:bg-white/[0.03]', wrap && 'min-w-0')}>
              <span aria-hidden className="sticky left-0 shrink-0 bg-zinc-950 pr-4 pl-3 text-right text-zinc-600 select-none" style={{ width: `${gutter + 3}ch` }}>
                {i + 1}
              </span>
              <span className={cx('pr-6', wrap ? 'break-all whitespace-pre-wrap' : 'whitespace-pre')}>
                {tokens.length === 0
                  ? '​'
                  : tokens.map((t, j) =>
                      t.type === 'plain' ? (
                        t.text
                      ) : (
                        <span key={j} className={TOKEN_CLASS[t.type]}>
                          {t.text}
                        </span>
                      ),
                    )}
              </span>
            </span>
          ))}
        </code>
      </pre>
    </div>
  );
}

/** Path breadcrumb + metadata strip above the code. */
export function FileHeader({
  file,
  changed,
  wrap,
  onToggleWrap,
  onCopy,
}: {
  file: AppFile;
  changed: boolean;
  wrap: boolean;
  onToggleWrap: () => void;
  onCopy: () => void;
}) {
  const parts = file.path.split('/');
  const lines = file.content.split('\n').length;
  return (
    <div className="flex min-h-10 shrink-0 flex-wrap items-center gap-2 border-b border-zinc-200/80 px-3 py-1.5 dark:border-zinc-800">
      <FileGlyph kind={fileKind(file.path)} />
      <nav aria-label="File path" className="flex min-w-0 items-center gap-1 font-mono text-xs text-zinc-500">
        {parts.map((p, i) => (
          <span key={i} className={cx('truncate', i === parts.length - 1 && 'font-semibold text-zinc-900 dark:text-zinc-100')}>
            {i > 0 && <span aria-hidden className="mr-1 text-zinc-300 dark:text-zinc-600">/</span>}
            {p}
          </span>
        ))}
      </nav>
      {changed && <Pill tone="amber">changed</Pill>}
      <span className="ml-auto flex items-center gap-2 text-[11px] text-zinc-400">
        <span className="hidden sm:inline">{FILE_KIND_LABEL[fileKind(file.path)]}</span>
        <span>{lines} lines</span>
        <span>{formatBytes(file.size)}</span>
        <IconBtn label={wrap ? 'Disable line wrap' : 'Wrap long lines'} aria-pressed={wrap} onClick={onToggleWrap}>
          <Icon.Wrap className="h-3.5 w-3.5" />
        </IconBtn>
        <IconBtn label="Copy file contents" onClick={onCopy}>
          <Icon.Copy className="h-3.5 w-3.5" />
        </IconBtn>
      </span>
    </div>
  );
}

// ---- Diff ----------------------------------------------------------------------------------------

/** Line diff of one file against the base version (computed in the browser). */
export function DiffViewer({
  path,
  oldContent,
  newContent,
  baseLabel,
}: {
  path: string;
  oldContent: string | null;
  newContent: string | null;
  baseLabel: string;
}) {
  const diff = useMemo(() => lineDiff(oldContent ?? '', newContent ?? ''), [oldContent, newContent]);
  if (oldContent === newContent) {
    return (
      <EmptyHint icon={<Icon.Check className="h-5 w-5" />} title="No changes">
        <span className="font-mono">{path}</span> is identical in {baseLabel}.
      </EmptyHint>
    );
  }
  if (!diff) {
    return (
      <EmptyHint icon={<Icon.Diff className="h-5 w-5" />} title="Diff too large to show">
        The file changed too much to show a line diff. Open the Code tab to read the new version.
      </EmptyHint>
    );
  }
  const stats = diffStats(diff);
  const rows = diffHunks(diff);
  const status = oldContent === null ? `New file (not in ${baseLabel})` : newContent === null ? `Deleted since ${baseLabel}` : `Compared with ${baseLabel}`;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 items-center gap-3 border-b border-zinc-200/80 px-3 py-1.5 text-xs dark:border-zinc-800">
        <span className="text-zinc-500">{status}</span>
        <span className="ml-auto font-mono text-emerald-600 dark:text-emerald-400">+{stats.added}</span>
        <span className="font-mono text-red-600 dark:text-red-400">−{stats.removed}</span>
      </div>
      <div
        tabIndex={0}
        role="table"
        aria-label={`Changes to ${path} compared with ${baseLabel}`}
        className={cx('min-h-0 flex-1 overflow-auto bg-zinc-950 py-2 font-mono text-[12.5px] leading-[1.6] text-zinc-200', FOCUS_RING)}
      >
        <div role="rowgroup" className="min-w-max">
          {rows.map((r, i) =>
            r.type === 'skip' ? (
              <div role="row" key={i} className="my-1 bg-zinc-900 px-3 py-0.5 text-[11px] text-zinc-500">
                <span role="cell">⋯ {r.count} unchanged line{r.count === 1 ? '' : 's'}</span>
              </div>
            ) : (
              <div
                role="row"
                key={i}
                className={cx('flex', r.type === 'add' && 'bg-emerald-500/10 text-emerald-100', r.type === 'del' && 'bg-red-500/10 text-red-200')}
              >
                <span role="cell" aria-hidden className="w-12 shrink-0 pr-2 text-right text-zinc-600 select-none">
                  {r.a ?? ''}
                </span>
                <span role="cell" aria-hidden className="w-12 shrink-0 pr-2 text-right text-zinc-600 select-none">
                  {r.b ?? ''}
                </span>
                <span role="cell" className={cx('w-5 shrink-0 select-none', r.type === 'add' ? 'text-emerald-400' : r.type === 'del' ? 'text-red-400' : 'text-zinc-700')}>
                  <span aria-hidden>{r.type === 'add' ? '+' : r.type === 'del' ? '−' : ' '}</span>
                  <span className="sr-only">{r.type === 'add' ? 'added' : r.type === 'del' ? 'removed' : ''}</span>
                </span>
                <span role="cell" className="pr-6 whitespace-pre">
                  {r.text || '​'}
                </span>
              </div>
            ),
          )}
        </div>
      </div>
    </div>
  );
}
