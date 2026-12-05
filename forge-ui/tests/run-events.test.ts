import { afterEach, describe, expect, it, vi } from 'vitest';

import { runsApi } from '../features/runs/api';
import type { RunEvent } from '../lib/api';
import { EVENT_PAGE_SIZE, fetchEventPages, mergeEvents, singleFlight } from '../lib/runs';

const ev = (id: number): RunEvent => ({ id, step_key: null, level: 'info', message: `event ${id}`, created_at: '2026-12-05T10:00:00Z' });
const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => ev(from + i));

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('event paging', () => {
  it('pages with after= until a short page, through the real API client', async () => {
    // Fake server holding 1203 events, answering limit/after like forge-api.
    const all = range(1, 1203);
    const fetchMock = vi.fn(async (input: string) => {
      const q = new URL(input, 'http://ui.test').searchParams;
      const after = Number(q.get('after') ?? 0);
      const limit = Number(q.get('limit'));
      const page = all.filter((e) => e.id > after).slice(0, limit);
      return new Response(JSON.stringify(page), { status: 200, headers: { 'Content-Type': 'application/json' } });
    });
    vi.stubGlobal('fetch', fetchMock);

    const events = await fetchEventPages((after, limit) => runsApi.events('r1', undefined, { after, limit }));

    expect(events.map((e) => e.id)).toEqual(all.map((e) => e.id));
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual([
      `/api/v1/runs/r1/events?limit=${EVENT_PAGE_SIZE}`,
      `/api/v1/runs/r1/events?limit=${EVENT_PAGE_SIZE}&after=500`,
      `/api/v1/runs/r1/events?limit=${EVENT_PAGE_SIZE}&after=1000`,
    ]);
  });

  it('a poll tick asks only for events after the last seen id', async () => {
    const fetchPage = vi.fn().mockResolvedValueOnce([ev(43), ev(44)]);
    expect(await fetchEventPages(fetchPage, 42, 500)).toEqual([ev(43), ev(44)]);
    expect(fetchPage).toHaveBeenCalledTimes(1);
    expect(fetchPage).toHaveBeenCalledWith(42, 500);
  });

  it('fetches the next page when a page is exactly full, and stops on an empty one', async () => {
    const fetchPage = vi.fn().mockResolvedValueOnce([ev(1), ev(2)]).mockResolvedValueOnce([]);
    expect(await fetchEventPages(fetchPage, 0, 2)).toEqual([ev(1), ev(2)]);
    expect(fetchPage.mock.calls).toEqual([
      [0, 2],
      [2, 2],
    ]);
  });

  it('stops if a full page does not advance the cursor', async () => {
    const fetchPage = vi.fn().mockResolvedValue([ev(5), ev(5)]);
    await fetchEventPages(fetchPage, 5, 2);
    expect(fetchPage).toHaveBeenCalledTimes(1);
  });

  it('propagates API errors so the log can show them', async () => {
    const fetchPage = vi.fn().mockRejectedValue(new Error('boom'));
    await expect(fetchEventPages(fetchPage)).rejects.toThrow('boom');
  });
});

describe('mergeEvents', () => {
  it('dedupes by id and keeps ascending order', () => {
    const { events, truncated } = mergeEvents([ev(1), ev(2), ev(3)], [ev(3), ev(5), ev(4)]);
    expect(events.map((e) => e.id)).toEqual([1, 2, 3, 4, 5]);
    expect(truncated).toBe(false);
  });

  it('keeps only the newest events beyond the cap', () => {
    const { events, truncated } = mergeEvents(range(1, 1500), range(1501, 2600), 2000);
    expect(events).toHaveLength(2000);
    expect(events[0]!.id).toBe(601);
    expect(events.at(-1)!.id).toBe(2600);
    expect(truncated).toBe(true);
  });
});

describe('singleFlight (event fetch coalescing)', () => {
  function deferred() {
    let resolve!: () => void;
    const promise = new Promise<void>((r) => (resolve = r));
    return { promise, resolve };
  }

  it('runs once more when called during a fetch, so a status-change refetch is not lost', async () => {
    const gates = [deferred(), deferred()];
    let calls = 0;
    const task = vi.fn(() => gates[calls++]!.promise);
    const fetchNew = singleFlight(task);

    const first = fetchNew(); // poll tick
    const second = fetchNew(); // status changed while the tick is in flight
    const third = fetchNew(); // coalesces with the second
    expect(task).toHaveBeenCalledTimes(1);

    gates[0]!.resolve();
    await vi.waitFor(() => expect(task).toHaveBeenCalledTimes(2));
    gates[1]!.resolve();
    await Promise.all([first, second, third]);
    expect(task).toHaveBeenCalledTimes(2);
  });

  it('never overlaps runs and starts fresh after finishing', async () => {
    let active = 0;
    let maxActive = 0;
    const task = vi.fn(async () => {
      active += 1;
      maxActive = Math.max(maxActive, active);
      await Promise.resolve();
      active -= 1;
    });
    const fetchNew = singleFlight(task);
    await Promise.all([fetchNew(), fetchNew()]);
    await fetchNew();
    expect(maxActive).toBe(1);
    expect(task).toHaveBeenCalledTimes(3);
  });

  it('recovers after a failing run', async () => {
    const task = vi.fn().mockRejectedValueOnce(new Error('boom')).mockResolvedValue(undefined);
    const fetchNew = singleFlight(task);
    await expect(fetchNew()).rejects.toThrow('boom');
    await expect(fetchNew()).resolves.toBeUndefined();
    expect(task).toHaveBeenCalledTimes(2);
  });
});
