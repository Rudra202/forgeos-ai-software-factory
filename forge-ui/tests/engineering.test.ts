import { describe, expect, it } from 'vitest';

import {
  approvalBlockers,
  checkTone,
  isTaskTab,
  lineRef,
  newRequestId,
  parseUnifiedDiff,
  severitySummary,
  statusInfo,
  taskActions,
  taskListPollInterval,
  taskPollInterval,
  type Patch,
  type Task,
} from '../lib/engineering';

const task = (o: Partial<Task> = {}): Task => ({
  id: 't1', project_id: 'p1', title: 'x', status: 'awaiting_approval', version: 3, current_plan_version: 1,
  current_patch_version: 1, created_by: 'u', created_at: '', updated_at: '', description: 'd', cancelled_at: null,
  role: 'editor', project_status: 'active', active_job: null, latest_job: null, decision: null, ...o,
});

describe('task actions mirror the API rules', () => {
  it('lets editors act on idle, active tasks', () => {
    expect(taskActions(task())).toEqual({ edit: true, plan: true, patch: true, revise: true, decide: true, cancel: true });
  });

  it('keeps viewers read-only', () => {
    expect(Object.values(taskActions(task({ role: 'viewer' })))).toEqual([false, false, false, false, false, false]);
  });

  it('allows no changes while a job runs, except cancelling', () => {
    const running = taskActions(task({ active_job: { id: 'j' } as Task['active_job'] }));
    expect(running).toEqual({ edit: false, plan: false, patch: false, revise: false, decide: false, cancel: true });
  });

  it('allows nothing on cancelled tasks or archived projects', () => {
    for (const t of [task({ status: 'cancelled' }), task({ project_status: 'archived' })]) {
      expect(Object.values(taskActions(t)).some(Boolean)).toBe(false);
    }
  });

  it('only decides when awaiting approval and needs a plan before a patch', () => {
    expect(taskActions(task({ status: 'awaiting_review' })).decide).toBe(false);
    expect(taskActions(task({ current_plan_version: null, current_patch_version: null })).patch).toBe(false);
  });
});

describe('approval blockers', () => {
  const patch = (o: Partial<Patch> = {}) => ({
    validation: [{ kind: 'patch_integrity', status: 'passed' }, { kind: 'path_policy', status: 'passed' }],
    freshness: { status: 'current', reason: 'ok', conflicts: [] },
    ...o,
  }) as Patch;

  it('blocks failed integrity, unsafe paths, stale or unvalidated patches', () => {
    expect(approvalBlockers(patch())).toEqual([]);
    expect(approvalBlockers(null)).toEqual(['No patch to approve']);
    expect(approvalBlockers(patch({ validation: [] }))).toContain('Validation has not run');
    expect(approvalBlockers(patch({ validation: [{ kind: 'patch_integrity', status: 'failed' } as Patch['validation'][0]] })))
      .toContain('Patch integrity failed');
    expect(approvalBlockers(patch({ freshness: { status: 'stale', reason: 'files changed', conflicts: [] } }))).toContain('Stale: files changed');
  });
});

describe('diff parsing', () => {
  it('numbers both sides, strips CR and keeps markers', () => {
    const rows = parseUnifiedDiff('--- a/x.py\r\n+++ b/x.py\r\n@@ -1,2 +1,3 @@\r\n+new\r\n a\r\n-b\r\n+c\r\n\\ No newline at end of file\n');
    expect(rows.map((r) => [r.kind, r.oldNo, r.newNo, r.text])).toEqual([
      ['header', null, null, '--- a/x.py'], ['header', null, null, '+++ b/x.py'], ['hunk', null, null, '@@ -1,2 +1,3 @@'],
      ['add', null, 1, 'new'], ['context', 1, 2, 'a'], ['del', 2, null, 'b'], ['add', null, 3, 'c'],
      ['note', null, null, '\\ No newline at end of file'],
    ]);
  });
});

describe('labels and polling', () => {
  it('describes statuses, checks and severities', () => {
    expect(statusInfo('awaiting_approval').label).toBe('Awaiting approval');
    expect(statusInfo('weird').label).toBe('weird');
    expect(checkTone('blocked')).toBe('amber');
    expect(severitySummary({ info: 1, critical: 2, medium: 0 })).toBe('2 critical, 1 info');
    expect(severitySummary({})).toBe('none');
    expect(lineRef({ path: 'a.py', line_start: 2, line_end: 4, side: 'new' })).toBe('a.py:2–4 (proposed)');
    expect(lineRef({ path: 'a.py', line_start: 2, line_end: 2, side: 'old' })).toBe('a.py:2 (removed)');
    expect(lineRef({ path: null, line_start: null, line_end: null, side: null })).toBeNull();
    expect(isTaskTab('review')).toBe(true);
    expect(isTaskTab('apply')).toBe(false);
  });

  it('polls only while something can change', () => {
    expect(taskPollInterval(task({ active_job: { id: 'j' } as Task['active_job'] }))).toBe(1500);
    expect(taskPollInterval(task())).toBeNull();
    expect(taskListPollInterval([{ status: 'planning' }])).toBe(1500);
    expect(taskListPollInterval([{ status: 'approved' }])).toBeNull();
  });

  it('makes v4 request ids', () => {
    expect(newRequestId()).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    expect(newRequestId()).not.toBe(newRequestId());
  });
});
