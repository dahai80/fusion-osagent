from __future__ import annotations

import json
import time
from dataclasses import replace

import pytest

from os_agent.adapters.base import Screenshot
from os_agent.api import DesktopAgent
from os_agent.config import OsaConfig
from os_agent.contracts import ActRequest, ActStatus, Observation, Postcondition, SideEffect, Target, Tier
from os_agent.policy import ActionPolicy, ApprovalToken

SECRET = "unit-test-approval-secret"


def make_target(tier: Tier = Tier.L2) -> Target:
    shot = Screenshot(
        png_b64="aW1hZ2U=",
        width=800,
        height=600,
        scale_factor=2.0,
        node_tree=json.dumps(
            {
                "role": "AXWindow",
                "frame": [0, 0, 800, 600],
                "children": [{"role": "AXButton", "label": "Send", "frame": [40, 60, 80, 40]}],
            }
        ),
    )
    observation = Observation.from_screenshot(shot, "executor", tier, now=100.0)
    return Target.from_locator(observation, "send-1", x=80.0, y=80.0)


def make_request(side_effect: SideEffect = SideEffect.REVERSIBLE) -> ActRequest:
    return ActRequest(
        task_id="task-1",
        action_id="action-1",
        idempotency_key="request-1",
        verb="click",
        deadline=time.time() + 3600.0,
        parameters={"button": "left"},
        side_effect_class=side_effect,
    )


def configured_policy(**overrides) -> ActionPolicy:
    cfg = OsaConfig(stub_mode=True, approval_secret=SECRET, external_commit_allowlist=frozenset({"click"}))
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return ActionPolicy(cfg)


@pytest.mark.parametrize("side_effect", [SideEffect.READ, SideEffect.REVERSIBLE])
def test_read_and_reversible_actions_do_not_need_approval(side_effect: SideEffect):
    request = make_request(side_effect)
    assert configured_policy().authorize(request, make_target(), None, now=100.0) is None


def test_external_commit_needs_explicit_allowlist_and_approval():
    request = make_request(SideEffect.EXTERNAL_COMMIT)
    target = make_target()
    denied = configured_policy(external_commit_allowlist=frozenset()).authorize(request, target, None, now=100.0)
    assert denied is not None and denied.status is ActStatus.DENIED
    assert denied.error_code == "ERR_ACTION_NOT_ALLOWLISTED"
    missing = configured_policy().authorize(request, target, None, now=100.0)
    assert missing is not None and missing.status is ActStatus.NEEDS_APPROVAL
    token = ApprovalToken.issue(request, target, SECRET, expires_at=150.0, now=100.0)
    assert configured_policy().authorize(request, target, token, now=100.0) is None


def test_expired_mismatched_forged_and_unknown_requests_are_rejected():
    policy = configured_policy()
    request = make_request(SideEffect.EXTERNAL_COMMIT)
    target = make_target()
    token = ApprovalToken.issue(request, target, SECRET, expires_at=150.0, now=100.0)
    expired = policy.authorize(request, target, token, now=150.0)
    assert expired is not None and expired.status is ActStatus.DENIED
    assert expired.error_code == "ERR_APPROVAL_EXPIRED"
    mismatched = policy.authorize(request, replace(target, semantic_fingerprint="different"), token, now=100.0)
    assert mismatched is not None and mismatched.error_code == "ERR_APPROVAL_MISMATCH"
    forged = policy.authorize(request, target, replace(token, signature="0" * 64), now=100.0)
    assert forged is not None and forged.error_code == "ERR_APPROVAL_INVALID"
    unknown_request = make_request(SideEffect.UNKNOWN)
    unknown_token = ApprovalToken.issue(unknown_request, target, SECRET, expires_at=150.0, now=100.0)
    unknown = policy.authorize(unknown_request, target, unknown_token, now=100.0)
    assert unknown is not None and unknown.status is ActStatus.DENIED
    assert unknown.error_code == "ERR_SIDE_EFFECT_UNKNOWN"


def test_missing_secret_denies_even_structurally_valid_approval():
    request = make_request(SideEffect.EXTERNAL_COMMIT)
    target = make_target()
    token = ApprovalToken.issue(request, target, SECRET, expires_at=150.0, now=100.0)
    result = configured_policy(approval_secret="").authorize(request, target, token, now=100.0)
    assert result is not None and result.status is ActStatus.DENIED
    assert result.error_code == "ERR_APPROVAL_UNAVAILABLE"


def test_l3_external_commit_requires_handoff_even_with_approval():
    request = make_request(SideEffect.EXTERNAL_COMMIT)
    target = make_target(Tier.L3)
    token = ApprovalToken.issue(request, target, SECRET, expires_at=150.0, now=100.0)
    result = configured_policy().authorize(request, target, token, now=100.0)
    assert result is not None and result.status is ActStatus.HANDOFF_REQUIRED
    assert result.error_code == "ERR_L3_COMMIT_HANDOFF"


def test_raw_approval_string_is_not_accepted_as_authorization():
    request = make_request(SideEffect.EXTERNAL_COMMIT)
    result = configured_policy().authorize(request, make_target(), "yes", now=100.0)
    assert result is not None and result.error_code == "ERR_APPROVAL_INVALID"


async def test_legacy_unbound_text_entry_cannot_bypass_commit_policy():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        result = await agent.type_text("now publish this")
        assert result.ok is False
        assert result.meta["status"] == ActStatus.DENIED.value
        assert agent.executor.calls == []
        allowlisted = DesktopAgent(OsaConfig(stub_mode=True, external_commit_allowlist=frozenset({"type"})))
        missing = await allowlisted.type_text("now publish this")
        assert missing.ok is False
        assert missing.meta["status"] == ActStatus.DENIED.value
        assert missing.meta["error_code"] == "ERR_SIDE_EFFECT_UNKNOWN"
        assert allowlisted.executor.calls == []
        await allowlisted.close()
    finally:
        await agent.close()


async def test_all_direct_writes_share_policy_and_audit_without_secret_leaks():
    agent = DesktopAgent(
        OsaConfig(
            stub_mode=True,
            approval_secret=SECRET,
            external_commit_allowlist=frozenset({"click", "type", "key", "scroll", "drag"}),
        )
    )
    try:
        requests = []
        for index, action in enumerate(("click", "type", "key", "scroll", "drag")):
            requests.append(
                ActRequest(
                    task_id="task-1",
                    action_id=f"action-{index}",
                    idempotency_key=f"request-{index}",
                    verb=action,
                    deadline=time.time() + 3600.0,
                    parameters={"sensitive_parameter": "not-for-audit"},
                    side_effect_class=SideEffect.EXTERNAL_COMMIT,
                )
            )
        blocked = await agent.click(10.0, 20.0, request=replace(requests[0], verb="paste"))
        assert blocked.ok is False
        assert blocked.meta["status"] == ActStatus.DENIED.value
        assert blocked.meta["error_code"] == "ERR_ACTION_NOT_ALLOWLISTED"
        assert agent.executor.calls == []
        original = await agent.observe()
        located = await agent.perception.locate("OK", original.screenshot)
        target = agent.targets.issue(original, located.locator)
        token = ApprovalToken.issue(requests[0], target, SECRET)
        allowed = await agent.execute(requests[0], target, token)
        assert allowed.status is ActStatus.FAILED
        assert allowed.error_code == "ERR_BUSINESS_POSTCONDITION_REQUIRED"
        assert [call["kind"] for call in agent.executor.calls].count("click") == 1
        for request in requests[1:]:
            result = await agent.execute(request, target)
            assert result.status is ActStatus.NEEDS_APPROVAL
        assert [
            call["kind"] for call in agent.executor.calls if call["kind"] not in {"inspect_tree", "screenshot"}
        ] == ["click"]
        policy_rows = agent.audit.query("policy")
        assert len(policy_rows) == 5
        serialized = json.dumps([row.to_jsonl() for row in policy_rows])
        assert SECRET not in serialized
        assert "not-for-audit" not in serialized
        counters = agent.metrics_snapshot()["counters"]
        assert counters.get("policy.handoff", 0) == 0
        assert counters["policy.denied"] == 1
        assert counters.get("policy.commit", 0) == 0
    finally:
        await agent.close()


async def test_located_commit_accepts_only_matching_target_and_parameters():
    agent = DesktopAgent(
        OsaConfig(stub_mode=True, approval_secret=SECRET, external_commit_allowlist=frozenset({"click"}))
    )
    try:
        observation = await agent.observe()
        located = await agent.perception.locate("OK", observation.screenshot)
        target = agent.targets.issue(observation, located.locator)
        request = replace(make_request(SideEffect.EXTERNAL_COMMIT), target=target)
        token = ApprovalToken.issue(request, target, SECRET)
        original_locate = agent.perception.locate
        original_observe = agent.observe

        async def changed_observe(task_id=""):
            return replace(observation, generation=observation.generation + 1)

        agent.observe = changed_observe
        wrong_target = await agent.click_by("OK", request=request, approval=token)
        assert wrong_target.ok is False
        assert wrong_target.meta["error_code"] == "ERR_GENERATION_CHANGED"
        assert not any(call["kind"] == "click" for call in agent.executor.calls)
        agent.observe = original_observe
        changed = replace(target, semantic_fingerprint="Cancel")
        mismatched = configured_policy().authorize(request, changed, token)
        assert mismatched is not None and mismatched.error_code == "ERR_APPROVAL_MISMATCH"

        async def matching_locate(query: str, screenshot=None):
            return await original_locate(query, observation.screenshot)

        agent.perception.locate = matching_locate
        allowed = await agent.click_by("OK", request=request, approval=token)
        assert allowed.ok is False
        assert allowed.meta["error_code"] == "ERR_BUSINESS_POSTCONDITION_REQUIRED"
        assert [call["kind"] for call in agent.executor.calls].count("click") == 1
    finally:
        await agent.close()


async def test_external_commit_requires_applicable_business_post_submit_evidence():
    agent = DesktopAgent(
        OsaConfig(stub_mode=True, approval_secret=SECRET, external_commit_allowlist=frozenset({"click"}))
    )
    try:
        observation = await agent.observe()
        target = agent.targets.issue(observation, (await agent.perception.locate("OK", observation.screenshot)).locator)
        request = replace(
            make_request(SideEffect.EXTERNAL_COMMIT),
            postconditions=(Postcondition(kind="ax_exists", path="AXButton:OK", expected=True),),
        )
        approval = ApprovalToken.issue(request, target, SECRET)
        result = await agent.execute(request, target, approval)
        assert result.status is ActStatus.SUCCEEDED
        assert result.postcondition_results[0]["status"] == "PASSED"

        pixel_request = replace(
            make_request(SideEffect.EXTERNAL_COMMIT),
            action_id="pixel-only",
            idempotency_key="pixel-only",
            postconditions=(Postcondition(kind="pixel_changed", expected=True),),
        )
        pixel_approval = ApprovalToken.issue(pixel_request, target, SECRET)
        pixel = await agent.execute(pixel_request, target, pixel_approval)
        assert pixel.status is ActStatus.FAILED
        assert pixel.error_code == "ERR_BUSINESS_POSTCONDITION_REQUIRED"
    finally:
        await agent.close()


async def test_expired_approval_and_deadline_are_rechecked_before_dispatch():
    agent = DesktopAgent(
        OsaConfig(stub_mode=True, approval_secret=SECRET, external_commit_allowlist=frozenset({"click"}))
    )
    try:
        request = replace(make_request(SideEffect.EXTERNAL_COMMIT), deadline=time.time() + 60)
        observation = await agent.observe()
        target = agent.targets.issue(observation, (await agent.perception.locate("OK", observation.screenshot)).locator)
        approval = ApprovalToken.issue(request, target, SECRET, lifetime_s=0.01)

        async def delayed_observe(task_id=""):
            import asyncio

            await asyncio.sleep(0.02)
            return await agent.perception.observe(task_id=task_id)

        agent.observe = delayed_observe
        result = await agent.execute(request, target, approval)
        assert result.status is ActStatus.DENIED
        assert result.error_code == "ERR_APPROVAL_EXPIRED"
        assert not any(call["kind"] == "click" for call in agent.executor.calls)
    finally:
        await agent.close()


async def test_request_deadline_is_rechecked_before_reversible_dispatch():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        request = replace(make_request(), deadline=time.time() + 0.01)

        async def delayed_observe(task_id=""):
            import asyncio

            await asyncio.sleep(0.02)
            return await agent.perception.observe(task_id=task_id)

        agent.observe = delayed_observe
        result = await agent.execute(request)
        assert result.status is ActStatus.DENIED
        assert result.error_code == "ERR_REQUEST_DEADLINE_EXCEEDED"
        assert not any(call["kind"] == "click" for call in agent.executor.calls)
    finally:
        await agent.close()


async def test_definitive_executor_failure_is_not_retryable():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        request = replace(make_request(), verb="unsupported")
        result = await agent.execute(request)
        assert result.status is ActStatus.FAILED
        assert result.retryable is False
    finally:
        await agent.close()


async def test_focus_app_reversible_executes_once_after_fresh_validation():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        result = await agent.focus_app("Safari")
        assert result.ok is True, result.error
        assert [call["kind"] for call in agent.executor.calls].count("focus_app") == 1
    finally:
        await agent.close()


async def test_located_and_humanlike_commit_writes_cannot_bypass_policy():
    agent = DesktopAgent(
        OsaConfig(stub_mode=True, approval_secret=SECRET, external_commit_allowlist=frozenset({"click"}))
    )
    try:
        request = ActRequest(
            task_id="task-1",
            action_id="humanlike-commit",
            idempotency_key="humanlike-commit",
            verb="click",
            deadline=time.time() + 60.0,
            side_effect_class=SideEffect.EXTERNAL_COMMIT,
        )
        result = await agent.click_humanlike(10.0, 20.0, request=request)
        assert result.ok is False
        assert result.meta["status"] == ActStatus.DENIED.value
        focused = await agent.focus_app("Safari", side_effect=SideEffect.EXTERNAL_COMMIT)
        assert focused.ok is False
        assert focused.meta["status"] == ActStatus.DENIED.value
        assert not any(call["kind"] == "focus_app" for call in agent.executor.calls)
        located_commit = await agent.click_by("OK", side_effect=SideEffect.EXTERNAL_COMMIT)
        assert located_commit.ok is False
        assert located_commit.meta["status"] == ActStatus.NEEDS_APPROVAL.value
        assert not any(call["kind"] in {"click", "hover"} for call in agent.executor.calls)
        original = await agent.observe()
        located = await agent.perception.locate("OK", original.screenshot)
        target = agent.targets.issue(original, located.locator)
        blocked = await agent.click_target(target, side_effect=SideEffect.EXTERNAL_COMMIT)
        assert blocked.status is ActStatus.NEEDS_APPROVAL
        assert not any(call["kind"] in {"click", "hover"} for call in agent.executor.calls)
    finally:
        await agent.close()
