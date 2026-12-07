"""Lead integration test: the REAL forge-control agent + the REAL worker + the events API, end to end.

Gate: a failed or malformed AI review must reach the API (and so the UI) as a warning with ``data.reviewed == false``,
the version must not claim review findings, and no event may say the code was reviewed. The provider is scripted
(``simulated=False``) so the AI path runs without any network or paid call. Nothing is executed.
"""

from __future__ import annotations

import json
import time

import pytest
from forge_control.providers import Completion, LLMProvider, ProviderError

API = "/api/v1"

PLAN = json.dumps({
    "purpose": "A greeting page",
    "requirements": [{"kind": "functional", "category": "ui", "text": "Show a greeting"}],
    "plan": {"summary": "One page", "decisions": ["App Router"],
             "files": [{"path": "package.json", "purpose": "manifest"}, {"path": "app/page.tsx", "purpose": "home"},
                       {"path": "app/layout.tsx", "purpose": "layout"}]},
})
FILES = json.dumps({"summary": "Built a greeting page", "delete": [], "files": [
    {"path": "package.json", "content": json.dumps({"name": "hello", "scripts": {"dev": "next dev", "build": "next build"},
                                                    "dependencies": {"next": "15.0.0", "react": "19.0.0"}})},
    {"path": "app/page.tsx", "content": "export default function Page() { return <h1>Hello</h1>; }\n"},
    {"path": "app/layout.tsx", "content": "export default function L({ children }: { children: React.ReactNode }) "
                                          "{ return <html><body>{children}</body></html>; }\n"},
]})


class Scripted(LLMProvider):
    """Call 1 = understand/plan, call 2 = generate, later calls (the review) = ``review``."""

    name = "anthropic"
    model = "claude-test"

    def __init__(self, review):
        self.review = review
        self.calls = 0

    def complete(self, request):
        self.calls += 1
        if self.calls == 1:
            text = PLAN
        elif self.calls == 2:
            text = FILES
        elif isinstance(self.review, Exception):
            raise self.review
        else:
            text = self.review
        return Completion(text=text, provider="anthropic", model=self.model, usage={"output_tokens": 1})


def _build(app, client, provider):
    worker = app.state.appbuilder_worker
    worker.provider, worker.simulated = provider, False
    ws = client.post(f"{API}/workspaces", json={"name": "WS", "description": ""}).json()
    pid = client.post(f"{API}/app-builder/apps", json={"workspace_id": ws["id"], "name": "Hello",
                                                       "prompt": "A page that greets the visitor"}).json()["project"]["id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = client.get(f"{API}/projects/{pid}/app").json()
        if state["active_version"] is None:
            return pid, state["versions"][0]
        time.sleep(0.05)
    raise AssertionError("build did not finish")


@pytest.mark.parametrize("review", [
    ProviderError("Anthropic API error (HTTP 529)", kind="server"),
    "this is not JSON at all",
], ids=["provider-error", "malformed"])
def test_unavailable_ai_review_reaches_the_api_as_not_reviewed(app, user_a, review):
    provider = Scripted(review)
    pid, version = _build(app, user_a, provider)
    # The build still succeeds (review failure is non-fatal), with real AI provenance.
    assert version["status"] == "succeeded" and version["simulated"] is False and version["provider"] == "anthropic"
    detail = user_a.get(f"{API}/projects/{pid}/app/versions/1").json()
    assert detail["review"] == [] and detail["requirements"] and detail["plan"]["source"] == "model"
    page = user_a.get(f"{API}/projects/{pid}/app/versions/1/events", params={"limit": 500}).json()
    review_events = [e for e in page["events"] if e["stage"] == "review"]
    completed = [e for e in review_events if e["kind"] == "stage_completed"]
    assert len(completed) == 1
    assert completed[0]["level"] == "warning" and completed[0]["data"]["reviewed"] is False
    assert "not reviewed" in completed[0]["message"].lower()
    assert any(e["level"] == "warning" and e["kind"] == "message" for e in review_events)
    # Nothing anywhere claims a review happened, and no event is labelled simulated.
    assert not any(e["data"].get("reviewed") is True for e in page["events"])
    assert not any(e["simulated"] for e in page["events"])
    assert provider.calls == 3  # plan, generate, review (no improve: no error findings)


def test_successful_ai_review_is_reported_as_reviewed(app, user_a):
    review = json.dumps({"findings": [{"severity": "info", "path": "app/page.tsx", "message": "Consider a title"}]})
    pid, version = _build(app, user_a, Scripted(review))
    assert version["status"] == "succeeded"
    page = user_a.get(f"{API}/projects/{pid}/app/versions/1/events", params={"limit": 500}).json()
    completed = [e for e in page["events"] if e["stage"] == "review" and e["kind"] == "stage_completed"]
    assert completed and completed[0]["data"].get("reviewed") is True and completed[0]["level"] == "info"
