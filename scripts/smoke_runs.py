"""Smoke test for workflow runs against an already running forge-api.

Standard library only. Registers two throwaway users, drives a feature_development run through
approval to completion, checks cross-tenant isolation (404 for a non-member), and cancels a second run.

Usage:
    python scripts/smoke_runs.py [--base http://127.0.0.1:8000] [--timeout 60]

Prints one PASS/FAIL line per check and exits 1 if any check fails. Passwords and cookies are never printed.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import secrets
import sys
import time
import urllib.error
import urllib.request
import uuid

API = "/api/v1"
# Mutating requests need this header (CSRF middleware). We send no Origin/Referer, like any non-browser client.
CSRF_HEADER = {"X-Forge-Request": "1"}
WORKFLOW = "feature_development"
TERMINAL = {"completed", "failed", "cancelled", "rejected"}


class Client:
    """One user's session: its own cookie jar, so users A and B never share a session."""

    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Accept": "application/json", **CSRF_HEADER}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + API + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=30) as res:
                return res.status, _decode(res.read())
        except urllib.error.HTTPError as err:
            return err.code, _decode(err.read())

    def get(self, path: str) -> tuple[int, object]:
        return self.request("GET", path)

    def post(self, path: str, body: dict | None = None) -> tuple[int, object]:
        return self.request("POST", path, body if body is not None else {})


def _decode(raw: bytes) -> object:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return raw[:200].decode(errors="replace")


class Checks:
    def __init__(self) -> None:
        self.failures = 0

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        if ok:
            print(f"PASS  {name}")
        else:
            self.failures += 1
            print(f"FAIL  {name}" + (f" -- {detail}" if detail else ""))
        return ok


def _detail(status: int, body: object) -> str:
    if isinstance(body, dict) and "detail" in body:
        return f"HTTP {status}: {body['detail']}"
    return f"HTTP {status}"


def wait_for(client: Client, run_id: str, wanted: set[str], timeout: float) -> tuple[str | None, dict | None]:
    """Poll the run until its status is in `wanted` or terminal. Returns (status, run) or (last status, None)."""
    deadline = time.monotonic() + timeout
    status: str | None = None
    while time.monotonic() < deadline:
        code, run = client.get(f"/runs/{run_id}")
        if code == 200 and isinstance(run, dict):
            status = run.get("status")
            if status in wanted:
                return status, run
            if status in TERMINAL:
                return status, None
        time.sleep(0.5)
    return status, None


def register(client: Client, label: str) -> tuple[int, object]:
    email = f"smoke-{label}-{uuid.uuid4().hex[:12]}@example.com"
    password = secrets.token_urlsafe(24)  # random, at least 10 chars; never printed
    return client.post("/auth/register", {"email": email, "password": password, "display_name": f"Smoke {label.upper()}"})


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke-test forge-api workflow runs.")
    parser.add_argument("--base", default="http://127.0.0.1:8000", help="API base URL (default: %(default)s)")
    parser.add_argument("--timeout", type=float, default=60.0, help="Seconds to wait for each run state")
    args = parser.parse_args()

    c = Checks()
    a, b = Client(args.base), Client(args.base)

    try:
        # --- users ------------------------------------------------------------------------------
        code, body = register(a, "a")
        if not c.check("register user A", code == 201, _detail(code, body)):
            return 1
        code, body = register(b, "b")
        if not c.check("register user B", code == 201, _detail(code, body)):
            return 1

        # --- tenancy + catalog -----------------------------------------------------------------
        suffix = uuid.uuid4().hex[:6]
        code, ws = a.post("/workspaces", {"name": f"Smoke WS {suffix}"})
        if not c.check("A creates workspace", code == 201 and isinstance(ws, dict), _detail(code, ws)):
            return 1
        code, project = a.post(f"/workspaces/{ws['id']}/projects", {"name": f"Smoke Project {suffix}"})
        if not c.check("A creates project", code == 201 and isinstance(project, dict), _detail(code, project)):
            return 1
        pid = project["id"]

        code, workflows = a.get("/workflows")
        keys = [w.get("key") for w in workflows] if code == 200 and isinstance(workflows, list) else []
        c.check(f"workflow catalog lists '{WORKFLOW}'", WORKFLOW in keys, _detail(code, workflows))

        # --- run 1: approve -> completed -------------------------------------------------------
        code, run = a.post(f"/projects/{pid}/runs", {"workflow_key": WORKFLOW, "task": "Smoke test: add a health badge"})
        if not c.check("A starts run 1", code == 201 and isinstance(run, dict), _detail(code, run)):
            return 1
        rid = run["id"]

        status, _ = wait_for(a, rid, {"waiting_for_approval"}, args.timeout)
        if c.check("run 1 reaches waiting_for_approval", status == "waiting_for_approval", f"last status: {status}"):
            # Isolation: a non-member must not learn the run exists.
            code, body = b.get(f"/runs/{rid}")
            c.check("B gets 404 on GET /runs/{id}", code == 404, _detail(code, body))
            code, body = b.get(f"/runs/{rid}/events")
            c.check("B gets 404 on GET /runs/{id}/events", code == 404, _detail(code, body))
            code, body = b.post(f"/runs/{rid}/approve", {"step_key": "review"})
            c.check("B gets 404 on POST /runs/{id}/approve", code == 404, _detail(code, body))

            code, body = a.post(f"/runs/{rid}/approve", {"step_key": "review", "comment": "Smoke approval"})
            if c.check("A approves step 'review'", code == 200, _detail(code, body)):
                status, _ = wait_for(a, rid, {"completed"}, args.timeout)
                c.check("run 1 completes", status == "completed", f"last status: {status}")

        # --- run 2: cancel while waiting -------------------------------------------------------
        code, run2 = a.post(f"/projects/{pid}/runs", {"workflow_key": WORKFLOW, "task": "Smoke test: cancel me"})
        if c.check("A starts run 2", code == 201 and isinstance(run2, dict), _detail(code, run2)):
            rid2 = run2["id"]
            status, _ = wait_for(a, rid2, {"waiting_for_approval"}, args.timeout)
            if c.check("run 2 reaches waiting_for_approval", status == "waiting_for_approval", f"last status: {status}"):
                code, body = a.post(f"/runs/{rid2}/cancel")
                got = body.get("status") if isinstance(body, dict) else None
                c.check("A cancels run 2 -> cancelled", code == 200 and got == "cancelled",
                        f"{_detail(code, body)}, status: {got}")
    except urllib.error.URLError as err:
        c.check("API reachable", False, f"{args.base}: {err.reason}")
    except (KeyError, TypeError) as err:
        c.check("response shape", False, f"unexpected response: {err!r}")

    print(f"\n{'FAILED' if c.failures else 'OK'}: {c.failures} failure(s)")
    return 1 if c.failures else 0


if __name__ == "__main__":
    sys.exit(main())
