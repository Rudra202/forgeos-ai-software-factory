'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';

import { Badge, Button, Card, EmptyState, ErrorState, LoadingState, StatusPill, cx, FOCUS_RING, formatDate } from '@/components/ui';
import { useApiData } from '@/hooks/useApiData';
import { timeAgo } from '@/lib/appbuilder';

import {
  ACTIVITY_FILTERS,
  SOURCE_LABEL,
  activityHref,
  activityTone,
  describeActivity,
  type ActivityFilter,
  type ActivityItem,
} from './activity';
import { workspacesApi } from './api';

const PAGE = 25;

/** Read-only team activity for any member of the workspace: who did what, newest first, with "Load older". */
export function ActivityPanel({ workspaceId }: { workspaceId: string }) {
  const [filter, setFilter] = useState<ActivityFilter>('all');
  const sources = ACTIVITY_FILTERS.find((f) => f.key === filter)?.sources ?? [];
  const first = useApiData((signal) => workspacesApi.activity(workspaceId, { limit: PAGE, sources }, signal), [workspaceId, filter]);
  const [older, setOlder] = useState<{ items: ActivityItem[]; cursor: string | null } | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<string>();

  // A new first page (filter change, refresh) starts the list over.
  useEffect(() => {
    setOlder(null);
    setMoreError(undefined);
  }, [first.status, first.status === 'ready' ? first.data : null]);

  const items = first.status === 'ready' ? [...first.data.items, ...(older?.items ?? [])] : [];
  const cursor = older ? older.cursor : first.status === 'ready' ? first.data.next_cursor : null;

  async function loadOlder() {
    if (!cursor || loadingMore) return;
    setLoadingMore(true);
    setMoreError(undefined);
    try {
      const page = await workspacesApi.activity(workspaceId, { limit: PAGE, sources, cursor });
      setOlder((prev) => ({ items: [...(prev?.items ?? []), ...page.items], cursor: page.next_cursor }));
    } catch (e) {
      setMoreError(e instanceof Error ? e.message : 'Could not load older activity');
    } finally {
      setLoadingMore(false);
    }
  }

  return (
    <Card title="Activity" actions={<Button variant="ghost" size="sm" onClick={first.reload}>Refresh</Button>}>
      <div role="group" aria-label="Filter activity" className="mb-3 flex flex-wrap gap-1">
        {ACTIVITY_FILTERS.map((f) => (
          <button
            key={f.key}
            type="button"
            aria-pressed={filter === f.key}
            onClick={() => setFilter(f.key)}
            className={cx(
              'rounded-full px-2.5 py-1 text-xs font-medium transition-colors',
              FOCUS_RING,
              filter === f.key ? 'bg-accent-soft text-accent-soft-fg' : 'text-fg-muted hover:bg-surface-muted hover:text-fg',
            )}
          >
            {f.label}
          </button>
        ))}
      </div>
      {first.status === 'loading' && <LoadingState label="Loading activity…" />}
      {first.status === 'error' && <ErrorState message={first.error.message} onRetry={first.reload} />}
      {first.status === 'ready' &&
        (items.length === 0 ? (
          <EmptyState title="No activity yet">Workflow runs, engineering tasks, App Builder builds and team changes appear here.</EmptyState>
        ) : (
          <ol aria-label="Workspace activity" className="divide-y divide-line">
            {items.map((item) => (
              <ActivityRow key={item.id} item={item} />
            ))}
          </ol>
        ))}
      {moreError && <p role="alert" className="mt-2 text-sm text-danger">{moreError}</p>}
      {first.status === 'ready' && cursor && (
        <div className="mt-3 flex justify-center">
          <Button variant="secondary" size="sm" pending={loadingMore} onClick={() => void loadOlder()}>
            Load older
          </Button>
        </div>
      )}
    </Card>
  );
}

export function ActivityRow({ item, now }: { item: ActivityItem; now?: number }) {
  const href = activityHref(item);
  const tone = activityTone(item);
  const text = describeActivity(item);
  return (
    <li className="flex flex-wrap items-start gap-x-3 gap-y-1 py-2.5 text-sm">
      <div className="min-w-0 flex-1">
        <p className="break-words text-fg">
          <span className="font-medium">{item.actor?.display_name ?? 'System'}</span>{' '}
          {href ? (
            <Link href={href} className={cx('text-fg-muted underline-offset-2 hover:text-fg hover:underline', FOCUS_RING)}>
              {text}
            </Link>
          ) : (
            <span className="text-fg-muted">{text}</span>
          )}
          {item.source === 'engineering' && item.label && <span className="text-fg-muted"> · {item.label}</span>}
        </p>
        <p className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-fg-subtle">
          <Badge>{SOURCE_LABEL[item.source]}</Badge>
          {item.project && <span className="truncate">{item.project.name}</span>}
          <time dateTime={item.created_at} title={formatDate(item.created_at)}>
            {timeAgo(item.created_at, now)}
          </time>
        </p>
      </div>
      {tone && item.status && <StatusPill tone={tone}>{item.status.replace(/_/g, ' ')}</StatusPill>}
    </li>
  );
}
