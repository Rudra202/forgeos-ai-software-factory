/**
 * Dashboard: pure helpers over real API data (GET /runs, /agents/activity, /workspaces). Nothing is invented.
 * Status labels and tones come from lib/runs.ts (`runStatusMeta`, `stepStatusMeta`), never from here.
 */

import type { AgentActiveStep, AgentActivity, RunFeedItem, RunStatus, Workspace } from '@/lib/api';

export const ACTIVE_RUN_STATUSES: RunStatus[] = ['queued', 'running', 'waiting_for_approval'];
export const DASHBOARD_POLL_MS = 5000;
export const ACTIVITY_DAYS = 7;

/** Poll while something is in flight; otherwise rely on Refresh. */
export function dashboardPollInterval(active: Pick<RunFeedItem, 'status'>[] | undefined): number | null {
  return active && active.length > 0 ? DASHBOARD_POLL_MS : null;
}

export function greeting(name: string | undefined, now: Date = new Date()): string {
  const h = now.getHours();
  const part = h < 5 ? 'Good evening' : h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening';
  return name ? `${part}, ${name}` : part;
}

export interface AttentionItem {
  kind: 'approval' | 'failed';
  run: RunFeedItem;
}

/** Runs that need a person: pending approvals first (oldest first: waiting longest), then failures (newest first). */
export function attentionItems(active: RunFeedItem[], failed: RunFeedItem[]): AttentionItem[] {
  const approvals = active
    .filter((r) => r.status === 'waiting_for_approval')
    .sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at))
    .map((run) => ({ kind: 'approval' as const, run }));
  const failures = failed
    .filter((r) => r.status === 'failed')
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
    .map((run) => ({ kind: 'failed' as const, run }));
  return [...approvals, ...failures];
}

export function workspaceTotals(workspaces: Workspace[]): { workspaces: number; projects: number; unknownCounts: number } {
  let projects = 0;
  let unknownCounts = 0;
  for (const w of workspaces) {
    if (typeof w.project_count === 'number') projects += w.project_count;
    else unknownCounts++;
  }
  return { workspaces: workspaces.length, projects, unknownCounts };
}

export interface ActiveAgentStep extends AgentActiveStep {
  agent_key: string;
}

export interface ActivitySummary {
  windowDays: number;
  active: ActiveAgentStep[];
  /** Agents with any recorded workflow-run activity in the window (active now or finished steps). */
  agentsWithActivity: number;
  /** Agents with nothing recorded: not "idle", just not recorded by workflow runs. */
  agentsWithoutActivity: number;
  totalAgents: number;
  /** Finished step runs in the window, summed over agents, by step status (largest first). */
  totals: { status: string; count: number }[];
  finishedSteps: number;
}

export function summarizeActivity(a: AgentActivity): ActivitySummary {
  const active: ActiveAgentStep[] = [];
  const totals = new Map<string, number>();
  let withActivity = 0;
  for (const agent of a.agents) {
    for (const step of agent.active) active.push({ ...step, agent_key: agent.agent_key });
    let finished = 0;
    for (const [status, n] of Object.entries(agent.counts)) {
      if (!n) continue;
      finished += n;
      totals.set(status, (totals.get(status) ?? 0) + n);
    }
    if (agent.active.length > 0 || finished > 0 || agent.last_activity_at) withActivity++;
  }
  active.sort((x, y) => (x.since ? Date.parse(x.since) : Infinity) - (y.since ? Date.parse(y.since) : Infinity));
  const list = [...totals.entries()].map(([status, count]) => ({ status, count })).sort((x, y) => y.count - x.count || x.status.localeCompare(y.status));
  return {
    windowDays: a.window_days,
    active,
    agentsWithActivity: withActivity,
    agentsWithoutActivity: a.agents.length - withActivity,
    totalAgents: a.agents.length,
    totals: list,
    finishedSteps: list.reduce((s, t) => s + t.count, 0),
  };
}

/** Short relative time ("just now", "5 min ago", "3 h ago", "2 d ago"). */
export function timeAgo(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return '';
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return '';
  const s = Math.round((now - t) / 1000);
  if (s < 45) return 'just now';
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

export function runHref(run: Pick<RunFeedItem, 'id'>): string {
  return `/runs/${encodeURIComponent(run.id)}`;
}

/** Query for GET /runs. */
export function runsQuery(statuses: RunStatus[] | null, limit: number): Record<string, string> {
  const q: Record<string, string> = { limit: String(Math.max(1, Math.min(100, Math.round(limit)))) };
  if (statuses && statuses.length > 0) q.status = statuses.join(',');
  return q;
}
