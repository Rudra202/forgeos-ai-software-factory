"""Live restart-persistence check for workflow runs against a running forge-api.

Standard library only. Phase 1 registers a throwaway user, starts a feature_development run and waits
until it pauses at the approval checkpoint. The script then waits for the API to go DOWN and come back
UP (restart it yourself in another terminal). Phase 2 checks, with the same session cookie,
that the session survived, that the run is still ``waiting_for_approval`` with the same steps, outputs
and events, and that approving it after the restart completes the run.

Usage:
    python scripts/restart_check.py [--base http://127.0.0.1:8000] [--down-timeout 120] [--up-timeout 120]

Prints PASS/FAIL per check and exits 1 on any failure. Passwords and cookies are never printed.
Run it against the development API only. It never touches forgeos_test.
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.error
import urllib.request

from smoke_runs import API, Checks, Client, _detail, register, wait_for

WORKFLOW = "feature_development"


def healthy(base: str) -> bool:
    try:
        with urllib.request.urlopen(base.rstrip("/") + API + "/health", timeout=2) as res:
            return res.status == 200
    except (urllib.error.URLError, OSError):
        return False


def wait_until(predicate, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.5)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Check that paused runs survive a forge-api restart.")
    parser.add_argument("--base", default="http://127.0.0.1:8000", help="API base URL (default: %(default)s)")
    parser.add_argument("--down-timeout", type=float, default=120.0, help="Seconds to wait for the API to stop")
    parser.add_argument("--up-timeout", type=float, default=120.0, help="Seconds to wait for the API to return")
    parser.add_argument("--timeout", type=float, default=60.0, help="Seconds to wait for each run state")
    args = parser.parse_args()

    c = Checks()
    a = Client(args.base)
    try:
        code, body = register(a, "restart")
        if not c.check("register user", code == 201, _detail(code, body)):
            return 1
        code, ws = a.post("/workspaces", {"name": "Restart check WS"})
        code, project = a.post(f"/workspaces/{ws['id']}/projects", {"name": "Restart check"})
        code, run = a.post(f"/projects/{project['id']}/runs", {"workflow_key": WORKFLOW, "task": "Restart check: add audit export"})
        if not c.check("start run", code == 201, _detail(code, run)):
            return 1
        rid = run["id"]
        status, before = wait_for(a, rid, {"waiting_for_approval"}, args.timeout)
        if not c.check("run pauses at approval before restart", status == "waiting_for_approval", f"status: {status}"):
            return 1
        code, events_before = a.get(f"/runs/{rid}/events")
        event_ids_before = [e["id"] for e in events_before] if isinstance(events_before, list) else []
    except urllib.error.URLError as err:
        c.check("API reachable", False, f"{args.base}: {err.reason}")
        return 1

    print(f"\n>>> Restart the API now (run id {rid}). Waiting for it to stop...", flush=True)
    if not c.check("API went down", wait_until(lambda: not healthy(args.base), args.down_timeout)):
        return 1
    print(">>> API is down. Waiting for it to come back...", flush=True)
    if not c.check("API came back up", wait_until(lambda: healthy(args.base), args.up_timeout)):
        return 1

    code, after = a.get(f"/runs/{rid}")
    if not c.check("session cookie still valid after restart", code == 200, _detail(code, after)):
        return 1
    c.check("run still waiting_for_approval after restart", after.get("status") == "waiting_for_approval",
            f"status: {after.get('status')}")

    def snapshot(r):
        return [(s["step_key"], s["status"], s.get("output")) for s in sorted(r["steps"], key=lambda s: s["position"])]

    c.check("steps, statuses and outputs unchanged by restart", snapshot(after) == snapshot(before))
    code, events_after = a.get(f"/runs/{rid}/events")
    ids_after = [e["id"] for e in events_after] if isinstance(events_after, list) else []
    c.check("pre-restart events all still present", ids_after[: len(event_ids_before)] == event_ids_before,
            f"{len(event_ids_before)} before, {len(ids_after)} after")

    code, body = a.post(f"/runs/{rid}/approve", {"step_key": "review", "comment": "Approved after restart"})
    if c.check("approve after restart", code == 200, _detail(code, body)):
        status, _ = wait_for(a, rid, {"completed"}, args.timeout)
        c.check("run completes after restart", status == "completed", f"status: {status}")

    print(f"\n{'FAILED' if c.failures else 'OK'}: {c.failures} failure(s)")
    return 1 if c.failures else 0


if __name__ == "__main__":
    sys.exit(main())
