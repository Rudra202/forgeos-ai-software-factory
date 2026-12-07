"""Mid-job failed-step recovery (lead audit): a model failure AFTER earlier steps completed pauses the job; resuming on
another provider runs only the failed step and later ones, never the completed ones, and keeps the approval gate."""

from __future__ import annotations

from forge_control.engineering.generation import PATCH_SYSTEM_INSTRUCTIONS
from forge_control.providers import ProviderError
from test_ai_providers_api import pool, valid_edit  # noqa: F401
from test_engineering_api import API, planned, repo, settings, wait_idle  # noqa: F401

AUDITOR = "You are an application security auditor."


def _system(request) -> str:
    return request.messages[0].content


def test_failure_mid_job_resumes_at_the_failed_step_without_rerunning_completed_steps(repo, pool, app, user_a,
                                                                                     sync_engine) -> None:
    worker = app.state.engineering_worker
    worker.use_llm = True
    default = worker.provider

    def audit_breaks(request):
        if _system(request).startswith(AUDITOR):
            raise ProviderError("rate limited", kind="rate_limit", retryable=True)
        return valid_edit(request)

    _ws, _proj, _snap, task = planned(user_a, "MidJob")
    tid = task["id"]
    default._responder = audit_breaks
    try:
        assert user_a.post(f"{API}/engineering-tasks/{tid}/patches",
                           json={"plan_version": task["current_plan_version"]}).status_code == 202
        task = wait_idle(user_a, tid)
    finally:
        default._responder = None

    job = task["latest_job"]
    cp = job["checkpoint"]
    assert job["status"] == "failed" and job["stage"] == "awaiting_provider"
    assert cp["failed_step"] == "security_audit" and cp["resumable"] is True and cp["error_kind"] == "rate_limit"
    # Completed steps before the failure are kept with their results.
    assert job["steps"]["patch"]["status"] == "succeeded" and job["steps"]["code_review"]["status"] == "succeeded"
    patch_calls_before = sum(_system(c).startswith(PATCH_SYSTEM_INSTRUCTIONS) for c in default.calls)
    assert patch_calls_before == 1

    res = user_a.post(f"{API}/engineering-tasks/{tid}/jobs/{job['id']}/retry", json={"provider": "groq"})
    assert res.status_code == 202, res.text
    task = wait_idle(user_a, tid)
    groq = pool.built[("groq", "openai/gpt-oss-20b")]

    # No duplicate work: the patch was generated exactly once overall, and never by the new provider.
    assert not any(_system(c).startswith(PATCH_SYSTEM_INSTRUCTIONS) for c in groq.calls)
    assert sum(_system(c).startswith(PATCH_SYSTEM_INSTRUCTIONS) for c in default.calls) == 1
    # The failed step (and later ones) ran on the newly selected provider.
    assert any(_system(c).startswith(AUDITOR) for c in groq.calls)
    final = task["latest_job"]
    assert final["status"] == "completed" and final["steps"]["security_audit"]["status"] == "succeeded"
    assert final["steps"]["security_audit"]["reasoning"]["provider"] == "groq"
    # Exactly one patch version; approval gate unchanged (nothing approved or applied).
    assert task["current_patch_version"] == 1 and task["status"] == "awaiting_approval"
    from sqlalchemy import text
    with sync_engine.connect() as c:
        assert c.execute(text("select count(*) from proposed_patches")).scalar() == 1
        assert c.execute(text("select count(*) from patch_applications")).scalar() == 0
        assert c.execute(text("select count(*) from approval_records")).scalar() == 0
