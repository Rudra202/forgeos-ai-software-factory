import { describe, expect, it } from 'vitest';

import {
  analysisPollInterval,
  canAnalyze,
  confidenceLabel,
  evidenceHref,
  formatLineRange,
  isSectionKey,
  kindInfo,
  latestAnalyzableSnapshot,
  lineInRange,
  orderedAgents,
  parseLineRange,
  unavailableSummary,
} from '../lib/intelligence';

describe('evidence links', () => {
  it('point at the exact lines of the analysed snapshot', () => {
    expect(evidenceHref('s1', { path: 'app/api/routes.py', line_start: 6, line_end: 6 })).toBe(
      '/snapshots/s1?path=app%2Fapi&file=app%2Fapi%2Froutes.py&lines=6-6',
    );
    expect(evidenceHref('s1', { path: 'README.md', line_start: 3, line_end: 9 })).toBe('/snapshots/s1?file=README.md&lines=3-9');
    expect(evidenceHref('s1', { path: 'pyproject.toml', line_start: null, line_end: null })).toBe('/snapshots/s1?file=pyproject.toml');
    expect(evidenceHref('s1', { path: null, line_start: null, line_end: null })).toBeNull();
  });

  it('encode hostile paths and snapshot ids instead of injecting them', () => {
    const href = evidenceHref('../x?y', { path: 'docs/<b>weird</b> name&x=1.md', line_start: 1, line_end: 1 })!;
    expect(href.startsWith('/snapshots/..%2Fx%3Fy?')).toBe(true);
    const q = new URLSearchParams(href.split('?').slice(1).join('?'));
    expect(q.get('file')).toBe('docs/<b>weird</b> name&x=1.md');
    expect(q.get('x')).toBeNull();
  });

  it('parse only sane line ranges from the URL', () => {
    expect(parseLineRange('12')).toEqual({ start: 12, end: 12 });
    expect(parseLineRange('3-9')).toEqual({ start: 3, end: 9 });
    for (const bad of [null, '', '0', '9-3', '-4', '1-', 'a-b', '1-2-3', '99999999999', '1;alert(1)']) {
      expect(parseLineRange(bad)).toBeNull();
    }
    expect(lineInRange(4, { start: 3, end: 9 })).toBe(true);
    expect(lineInRange(10, { start: 3, end: 9 })).toBe(false);
    expect(lineInRange(1, null)).toBe(false);
  });

  it('format line ranges', () => {
    expect(formatLineRange({ line_start: 5, line_end: 5 })).toBe('line 5');
    expect(formatLineRange({ line_start: 5, line_end: 8 })).toBe('lines 5–8');
    expect(formatLineRange({ line_start: null, line_end: null })).toBeNull();
  });
});

describe('labels and permissions', () => {
  it('describes kinds and confidence honestly', () => {
    expect(kindInfo('fact').label).toBe('Fact');
    expect(kindInfo('ai').help).toMatch(/unverified/);
    expect(kindInfo('something-else').label).toBe('Unknown');
    expect(confidenceLabel(1)).toBe('100% (high)');
    expect(confidenceLabel(0.6)).toBe('60% (medium)');
    expect(confidenceLabel(0)).toBe('0% (none)');
    expect(confidenceLabel(Number.NaN)).toBe('unknown confidence');
  });

  it('lets only editors and owners of active projects analyze', () => {
    expect(canAnalyze('owner')).toBe(true);
    expect(canAnalyze('editor')).toBe(true);
    expect(canAnalyze('viewer')).toBe(false);
    expect(canAnalyze('owner', 'archived')).toBe(false);
  });

  it('polls only while an analysis can change', () => {
    expect(analysisPollInterval([{ status: 'completed' }, { status: 'running' }])).toBe(1500);
    expect(analysisPollInterval([{ status: 'queued' }])).toBe(1500);
    expect(analysisPollInterval([{ status: 'completed' }, { status: 'failed' }])).toBeNull();
    expect(analysisPollInterval(undefined)).toBeNull();
  });

  it('picks the newest completed snapshot of the linked repository', () => {
    const snaps = [
      { id: 'a', status: 'completed', repository_active: true, created_at: '2026-12-01T00:00:00Z' },
      { id: 'b', status: 'failed', repository_active: true, created_at: '2026-12-05T00:00:00Z' },
      { id: 'c', status: 'completed', repository_active: false, created_at: '2026-12-06T00:00:00Z' },
      { id: 'd', status: 'completed', repository_active: true, created_at: '2026-12-03T00:00:00Z' },
    ];
    expect(latestAnalyzableSnapshot(snaps)?.id).toBe('d');
    expect(latestAnalyzableSnapshot([])).toBeNull();
  });

  it('lists agents in workflow order whatever order the database returns', () => {
    const fromDb = { test_analyst: 1, code_understanding: 2, zzz_custom: 3, repository_explorer: 4, documentation_analyst: 5 };
    expect(orderedAgents(fromDb).map(([k]) => k)).toEqual(['repository_explorer', 'code_understanding', 'test_analyst', 'documentation_analyst', 'zzz_custom']);
    expect(orderedAgents(undefined)).toEqual([]);
  });

  it('validates section keys and summarises unreadable files', () => {
    expect(isSectionKey('security')).toBe(true);
    expect(isSectionKey('everything')).toBe(false);
    expect(isSectionKey(null)).toBe(false);
    expect(unavailableSummary({ too_large: 2, binary: 3, missing: 0 })).toBe('3 binary, 2 too large');
    expect(unavailableSummary(undefined)).toBe('none');
  });
});
