"""Smoke test for workflow runs against an already running forge-api.

Standard library only. Registers two throwaway users and then checks:
* a feature_development run through approval to completion, with the step input snapshot propagated
  between steps and incremental event polling (``after=``);
* cross-tenant isolation (404 for a non-member), then viewer access (read 200, approve 403);
* CSRF: a mutation without ``X-Forge-Request``, or from a foreign ``Origin``, gets 403;
* rejection (comment required) and cancellation of further runs;
* retry refused (409) on a completed run. A live *failed* run can't be produced without a provider hook,
  so the retry-success path is reported as SKIP; pytest covers it (test_runs.py).

Usage:
    python scripts/smoke_runs.py [--base http://127.0.0.1:8000] [--timeout 60]
    python scripts/smoke_runs.py --ui-base http://localhost:3000   # same flow through the Next.js /api proxy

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

    def request(self, method: str, path: str, body: dict | None = None, *, csrf: bool = True,
                origin: str | None = None) -> tuple[int, object]:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Accept": "application/json", **(CSRF_HEADER if csrf else {})}
        if origin:
            headers["Origin"] = origin
        if data is not None:
            headers["Content-Type"] = "application/json"
        # Windows can abort a client socket (WinError 10053/10054) when the server answers and closes early,
        # e.g. a CSRF 403 sent before the request body is read. Retry once; if it happens again, report it as
        # status 0 so the check prints FAIL instead of crashing the script. A retried mutation is safe here:
        # the server rejects a duplicate decision with 409, and the checks assert on the final answer.
        last_error: BaseException | None = None
        for _attempt in range(2):
            req = urllib.request.Request(self.base + API + path, data=data, headers=headers, method=method)
            try:
                with self.opener.open(req, timeout=30) as res:
                    return res.status, _decode(res.read())
            except urllib.error.HTTPError as err:
                return err.code, _decode(err.read())
            except (ConnectionResetError, ConnectionAbortedError) as err:
                last_error = err
            except urllib.error.URLError as err:
                if not isinstance(err.reason, (ConnectionResetError, ConnectionAbortedError)):
                    raise
                last_error = err.reason
        return 0, {"detail": f"connection dropped twice ({type(last_error).__name__}: {last_error})"}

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

    def skip(self, name: str, reason: str) -> None:
        print(f"SKIP  {name} -- {reason}")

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
    parser.add_argument("--ui-base", default=None,
                        help="Run the whole flow through the forge-ui proxy instead, e.g. http://localhost:3000")
    parser.add_argument("--timeout", type=float, default=60.0, help="Seconds to wait for each run state")
    args = parser.parse_args()

    base = args.ui_base or args.base
    print(f"Target: {base}{API} ({'via forge-ui proxy' if args.ui_base else 'direct to forge-api'})")
    c = Checks()
    a, b = Client(base), Client(base)

    try:
        # --- users ------------------------------------------------------------------------------
        code, body = register(a, "a")
        if not c.check("register user A", code == 201, _detail(code, body)):
            return 1
        code, body = register(b, "b")
        if not c.check("register user B", code == 201, _detail(code, body)):
            return 1
        b_email = body["email"]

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

        status, paused = wait_for(a, rid, {"waiting_for_approval"}, args.timeout)
        if c.check("run 1 reaches waiting_for_approval", status == "waiting_for_approval", f"last status: {status}"):
            # Ordered execution and structured input propagation.
            steps = paused["steps"]
            order = [s["step_key"] for s in sorted(steps, key=lambda s: s["position"])]
            done = [s["step_key"] for s in steps if s["status"] == "succeeded"]
            c.check("steps before the checkpoint succeeded in order", done == order[:len(done)] and len(done) >= 2,
                    f"order {order}, succeeded {done}")
            code, arch = a.get(f"/runs/{rid}/steps/architecture")
            received = [p.get("step_key") for p in ((arch or {}).get("input") or {}).get("previous_steps", [])] \
                if code == 200 and isinstance(arch, dict) else None
            c.check("step 'architecture' input lists 'requirements' as received", received == ["requirements"],
                    f"{_detail(code, arch)}, received: {received}")
            output = arch.get("output") if isinstance(arch, dict) else None
            c.check("step 'architecture' has structured output", isinstance(output, dict) and len(output) > 0)

            # Isolation: a non-member must not learn the run exists.
            code, body = b.get(f"/runs/{rid}")
            c.check("B gets 404 on GET /runs/{id}", code == 404, _detail(code, body))
            code, body = b.get(f"/runs/{rid}/events")
            c.check("B gets 404 on GET /runs/{id}/events", code == 404, _detail(code, body))
            code, body = b.post(f"/runs/{rid}/approve", {"step_key": "review"})
            c.check("B gets 404 on POST /runs/{id}/approve", code == 404, _detail(code, body))

            # CSRF: same session, no X-Forge-Request header.
            code, body = a.request("POST", f"/runs/{rid}/approve", {"step_key": "review"}, csrf=False)
            c.check("approve without CSRF header -> 403", code == 403, _detail(code, body))
            code, body = a.request("POST", f"/runs/{rid}/approve", {"step_key": "review"}, origin="https://evil.example")
            c.check("approve from a foreign Origin -> 403", code == 403, _detail(code, body))

            # Viewer: can read, cannot decide.
            code, body = a.post(f"/workspaces/{ws['id']}/members", {"email": b_email, "role": "viewer"})
            if c.check("A adds B as viewer", code == 201, _detail(code, body)):
                code, body = b.get(f"/runs/{rid}")
                c.check("viewer B can read the run", code == 200, _detail(code, body))
                code, body = b.post(f"/runs/{rid}/approve", {"step_key": "review"})
                c.check("viewer B gets 403 on approve", code == 403, _detail(code, body))

            code, events = a.get(f"/runs/{rid}/events")
            last_id = events[-1]["id"] if code == 200 and isinstance(events, list) and events else 0
            c.check("run 1 has persisted events", last_id > 0, _detail(code, events))

            code, body = a.post(f"/runs/{rid}/approve", {"step_key": "review", "comment": "Smoke approval"})
            if c.check("A approves step 'review'", code == 200, _detail(code, body)):
                status, final = wait_for(a, rid, {"completed"}, args.timeout)
                c.check("run 1 completes", status == "completed", f"last status: {status}")
                approvals = final.get("approvals", []) if isinstance(final, dict) else []
                c.check("approval recorded with comment",
                        len(approvals) == 1 and approvals[0].get("comment") == "Smoke approval", f"{approvals}")
                code, newer = a.get(f"/runs/{rid}/events?after={last_id}")
                c.check("event polling with after= returns only newer events",
                        code == 200 and isinstance(newer, list) and newer and all(e["id"] > last_id for e in newer),
                        _detail(code, newer))
                code, body = a.post(f"/runs/{rid}/retry")
                c.check("retry of a completed run -> 409", code == 409, _detail(code, body))
        c.skip("retry of a failed run", "no live failure trigger without a provider hook; covered by pytest")

        # --- run 2: cancel while waiting -------------------------------------------------------
        code, run2 = a.post(f"/projects/{pid}/runs", {"workflow_key": WORKFLOW, "task": "Smoke test: cancel me"})
        if c.check("A starts run 2", code == 201 and isinstance(run2, dict), _detail(code, run2)):
            rid2 = run2["id"]
            status, _ = wait_for(a, rid2, {"waiting_for_approval"}, args.timeout)
            if c.check("run 2 reaches waiting_for_approval", status == "waiting_for_approval", f"last status: {status}"):
                code, body = b.post(f"/runs/{rid2}/cancel")
                c.check("viewer B gets 403 on cancel", code == 403, _detail(code, body))
                code, body = a.post(f"/runs/{rid2}/cancel")
                got = body.get("status") if isinstance(body, dict) else None
                c.check("A cancels run 2 -> cancelled", code == 200 and got == "cancelled",
                        f"{_detail(code, body)}, status: {got}")

        # --- run 3: reject (reason required) ---------------------------------------------------
        code, run3 = a.post(f"/projects/{pid}/runs", {"workflow_key": WORKFLOW, "task": "Smoke test: reject me"})
        if c.check("A starts run 3", code == 201 and isinstance(run3, dict), _detail(code, run3)):
            rid3 = run3["id"]
            status, _ = wait_for(a, rid3, {"waiting_for_approval"}, args.timeout)
            if c.check("run 3 reaches waiting_for_approval", status == "waiting_for_approval", f"last status: {status}"):
                code, body = a.post(f"/runs/{rid3}/reject", {"step_key": "review", "comment": ""})
                c.check("reject without a reason -> 422", code == 422, _detail(code, body))
                code, body = a.post(f"/runs/{rid3}/reject", {"step_key": "review", "comment": "Smoke rejection"})
                got = body.get("status") if isinstance(body, dict) else None
                c.check("A rejects run 3 -> rejected", code == 200 and got == "rejected",
                        f"{_detail(code, body)}, status: {got}")

        code, runs = a.get(f"/projects/{pid}/runs")
        statuses = sorted(r.get("status") for r in runs) if code == 200 and isinstance(runs, list) else None
        c.check("run history lists all three runs", statuses == ["cancelled", "completed", "rejected"], f"{statuses}")
    except urllib.error.URLError as err:
        c.check("API reachable", False, f"{base}: {err.reason}")
    except (KeyError, TypeError) as err:
        c.check("response shape", False, f"unexpected response: {err!r}")

    print(f"\n{'FAILED' if c.failures else 'OK'}: {c.failures} failure(s)")
    return 1 if c.failures else 0


if __name__ == "__main__":
    sys.exit(main())
