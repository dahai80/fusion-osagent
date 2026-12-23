from __future__ import annotations

import asyncio
import base64
import io
import json
import time

import pytest
from PIL import Image

from os_agent.adapters.base import Locator, Screenshot
from os_agent.adapters.browser import BrowserAdapter
from os_agent.adapters.executor import ExecutorAdapter
from os_agent.adapters.vm_executor import VmExecutorAdapter
from os_agent.api import DesktopAgent
from os_agent.config import OsaConfig
from os_agent.contracts import ActRequest, ActStatus, Postcondition, SideEffect
from os_agent.verification import PostconditionEvaluator, VerificationStatus


def png(color: tuple[int, int, int]) -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


def tree(label: str = "Saved", **extra) -> str:
    return json.dumps(
        {
            "role": "AXWindow",
            "title": label,
            **extra,
            "children": [{"role": "AXStaticText", "label": label, "value": label, "frame": [0, 0, 40, 20]}],
        }
    )


def request(*conditions: Postcondition, action_id: str = "verify-click") -> ActRequest:
    return ActRequest(
        task_id="verification",
        action_id=action_id,
        idempotency_key=action_id,
        verb="click",
        deadline=time.time() + 30.0,
        parameters={"x": 1.0, "y": 2.0},
        side_effect_class=SideEffect.REVERSIBLE,
        postconditions=conditions,
    )


@pytest.mark.asyncio
async def test_business_postcondition_overrides_pixel_change():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    before = tree("Before")
    after = tree("Error: payment rejected", document={"status": "rejected"})
    shots = iter(
        [
            Screenshot(png((255, 255, 255)), 1440, 900, 2.0, before),
            Screenshot(png((0, 0, 0)), 1440, 900, 2.0, after),
        ]
    )

    async def capture(prefer_ax=True):
        try:
            return next(shots)
        except StopIteration:
            return Screenshot(png((0, 0, 0)), 1440, 900, 2.0, after)

    agent.perception.capture = capture

    async def observe():
        return agent.perception.observation_for(await capture())

    agent.observe = observe
    try:
        result = await agent.execute(
            request(
                Postcondition(kind="pixel_changed", expected=True),
                Postcondition(kind="ax_equals", path="AXWindow:title", expected="Payment complete", timeout_s=0.15),
            )
        )
        assert result.status is ActStatus.FAILED
        assert result.error_code == "ERR_POSTCONDITION_FAILED"
        assert result.postcondition_results[0]["status"] == VerificationStatus.PASSED.value
        assert result.postcondition_results[1]["status"] == VerificationStatus.FAILED.value
        assert result.next_observation.screenshot.node_tree == after

        shots = iter(
            [
                Screenshot(png((255, 255, 255)), 1440, 900, 2.0, before),
                Screenshot(png((0, 0, 0)), 1440, 900, 2.0, after),
            ]
        )
        success = await agent.execute(
            request(
                Postcondition(kind="ax_equals", path="AXWindow:title", expected="Error: payment rejected"),
                action_id="verify-click-rejected",
            )
        )
        assert success.status is ActStatus.SUCCEEDED
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_timeout_is_unknown_and_not_retryable(monkeypatch):
    adapter = ExecutorAdapter(OsaConfig())
    calls = 0

    class FakeExecutor:
        def gui_action(self, action):
            nonlocal calls
            calls += 1
            time.sleep(10.0)

    monkeypatch.setattr(adapter, "_ensure", lambda: FakeExecutor())
    monkeypatch.setattr(adapter.cfg, "step_timeout_ms", 1)

    async def immediate(awaitable, timeout):
        if hasattr(awaitable, "close"):
            awaitable.close()
        adapter._ensure().gui_action({"kind": "probe"})
        raise TimeoutError

    monkeypatch.setattr(asyncio, "wait_for", immediate)
    result = await adapter.click(Locator(kind="point", x=1.0, y=2.0))
    assert result["ok"] is False
    assert result["outcome"] == "unknown"
    assert result["retryable"] is False
    assert calls == 1

    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:

        async def ambiguous(loc, button="left"):
            return {"ok": False, "outcome": "unknown", "error": "executor timeout", "retryable": False}

        agent.executor.click = ambiguous
        result = await agent.execute(request())
        projected = agent._action_result("click", result)
        assert result.status is ActStatus.UNKNOWN_OUTCOME
        assert result.retryable is False
        assert result.error_code == "ERR_UNKNOWN_OUTCOME"
        assert projected.ok is False
        assert projected.meta["status"] == ActStatus.UNKNOWN_OUTCOME.value
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_malformed_verifier_evidence_fails_closed():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    evaluator = PostconditionEvaluator(agent.asserter)
    observation = await agent.observe()
    for condition, payload in (
        (Postcondition(kind="ax_equals", path="AXWindow:title", expected="Saved"), "{broken"),
        (Postcondition(kind="url_equals", expected="https://example.com"), json.dumps({"url": ["bad"]})),
        (
            Postcondition(kind="url_equals", expected="https://example.com"),
            json.dumps({"document": {"url": "https://example.com"}}),
        ),
        (Postcondition(kind="document_equals", path="status", expected="saved"), json.dumps({"document": []})),
        (Postcondition(kind="visual_contains", expected="Saved"), json.dumps({"visual": {"contains": "yes"}})),
    ):
        observation.screenshot.node_tree = payload
        result = await evaluator.evaluate(condition, observation, before=observation)
        assert result.status is VerificationStatus.ERROR
        assert result.matched is False
        assert result.evidence["reason"] == "malformed evidence"
    await agent.close()


@pytest.mark.asyncio
async def test_ax_exists_and_business_state_are_structured():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    agent.executor._tree = tree("Saved", url="https://example.com/done", document={"status": "saved"})
    evaluator = PostconditionEvaluator(agent.asserter)
    observation = await agent.observe()
    conditions = (
        Postcondition(kind="ax_exists", path="AXStaticText:Saved", expected=True),
        Postcondition(kind="url_equals", expected="https://example.com/done"),
        Postcondition(kind="document_equals", path="status", expected="saved"),
    )
    for condition in conditions:
        assert (await evaluator.evaluate(condition, observation)).status is VerificationStatus.PASSED
    await agent.close()


@pytest.mark.asyncio
async def test_browser_write_does_not_retry_empty_reply(monkeypatch):
    adapter = BrowserAdapter(OsaConfig())
    adapter._session = "session"
    calls = 0

    def empty_reply(sock, payload):
        nonlocal calls
        calls += 1
        return b""

    monkeypatch.setattr("os_agent.adapters.browser._send_recv", empty_reply)
    monkeypatch.setattr(adapter, "_connect", lambda: object())
    result = adapter._rpc_sync("execute", {"action": {"kind": "click"}})
    assert calls == 1
    assert result == {"ok": False, "outcome": "unknown", "error": "empty reply", "retryable": False}


@pytest.mark.asyncio
async def test_pixel_fallback_rejects_unchanged_write():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    before = Screenshot(png((255, 255, 255)), 1440, 900, 2.0, tree("Before"))
    shots = iter([before, before])

    async def observe():
        try:
            shot = next(shots)
        except StopIteration:
            shot = before
        return agent.perception.observation_for(shot)

    agent.observe = observe
    try:
        result = await agent.execute(request(Postcondition(kind="pixel_changed", expected=True, timeout_s=0.05)))
        assert result.status is ActStatus.FAILED
        assert result.error_code == "ERR_POSTCONDITION_FAILED"
        assert result.retryable is False
        assert result.postcondition_results[0]["evidence"]["changed"] is False
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_vm_timeout_is_unknown_and_not_retryable(monkeypatch):
    adapter = VmExecutorAdapter(OsaConfig())

    async def immediate(awaitable, timeout):
        if hasattr(awaitable, "close"):
            awaitable.close()
        raise TimeoutError

    monkeypatch.setattr(asyncio, "wait_for", immediate)
    result = await adapter._run(lambda: None, timeout_s=1.0)
    assert result["ok"] is False
    assert result["outcome"] == "unknown"
    assert result["retryable"] is False


@pytest.mark.asyncio
async def test_definitive_adapter_failure_is_explicitly_retryable():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:

        async def failed(loc, button="left"):
            return {"ok": False, "error": "element not found"}

        agent.executor.click = failed
        result = await agent.execute(request())
        assert result.status is ActStatus.FAILED
        assert result.error_code == "ERR_EXECUTOR_ACTION"
        assert result.retryable is True
        assert agent._action_result("click", result).ok is False
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_api_malformed_evidence_cannot_report_success():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    agent.executor._tree = "{broken"
    try:
        result = await agent.execute(request(Postcondition(kind="ax_exists", path="AXWindow", expected=True)))
        assert result.status is ActStatus.FAILED
        assert result.error_code == "ERR_POSTCONDITION_FAILED"
        assert result.postcondition_results[0]["status"] == VerificationStatus.ERROR.value
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_success_without_conditions_captures_post_action_observation():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    before = Screenshot(png((255, 255, 255)), 1440, 900, 2.0, tree("Before"))
    after = Screenshot(png((0, 0, 0)), 1440, 900, 2.0, tree("Saved"))
    shots = iter([before, after])

    async def observe():
        return agent.perception.observation_for(next(shots))

    agent.observe = observe
    try:
        result = await agent.execute(request())
        assert result.status is ActStatus.SUCCEEDED
        assert result.next_observation.screenshot.node_tree == tree("Saved")
        assert result.next_observation.snapshot_id != result.observed_effect["validated_snapshot_id"]
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_postcondition_timeout_waits_on_shared_observations():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    before = Screenshot(png((255, 255, 255)), 1440, 900, 2.0, tree("Before"))
    pending = Screenshot(png((0, 0, 0)), 1440, 900, 2.0, tree("Pending"))
    saved = Screenshot(png((0, 0, 0)), 1440, 900, 2.0, tree("Saved"))
    shots = iter([before, pending, saved])

    async def observe():
        return agent.perception.observation_for(next(shots))

    agent.observe = observe
    try:
        result = await agent.execute(
            request(
                Postcondition(kind="pixel_changed", expected=True),
                Postcondition(kind="ax_exists", path="AXStaticText:Saved", expected=True, timeout_s=0.5),
            )
        )
        assert result.status is ActStatus.SUCCEEDED
        assert result.next_observation.screenshot.node_tree == tree("Saved")
        assert all(item["status"] == VerificationStatus.PASSED.value for item in result.postcondition_results)
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_post_action_capture_failure_is_unknown_and_not_retryable():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:

        async def capture_failed():
            raise OSError("capture unavailable after dispatch")

        original_observe = agent.observe
        calls = 0

        async def observe():
            nonlocal calls
            calls += 1
            if calls == 1:
                return await original_observe()
            return await capture_failed()

        agent.observe = observe
        result = await agent.execute(request())
        assert result.status is ActStatus.UNKNOWN_OUTCOME
        assert result.retryable is False
        assert result.error_code == "ERR_POSTCONDITION_UNAVAILABLE"
        assert result.next_observation is None
        assert agent._action_result("click", result).ok is False
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_read_success_does_not_require_second_capture():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    read_request = ActRequest(
        task_id="verification",
        action_id="verify-read",
        idempotency_key="verify-read",
        verb="read",
        deadline=time.time() + 30.0,
        parameters={"x": 1.0, "y": 2.0},
        side_effect_class=SideEffect.READ,
    )

    async def dispatch(request, target):
        return {"ok": True}

    agent._dispatch_request = dispatch
    original_observe = agent.observe
    calls = 0

    async def observe():
        nonlocal calls
        calls += 1
        if calls > 1:
            raise AssertionError("READ must not require a post-action capture")
        return await original_observe()

    agent.observe = observe
    try:
        result = await agent.execute(read_request)
        assert result.status is ActStatus.SUCCEEDED
        assert calls == 1
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_browser_missing_action_kind_fails_closed(monkeypatch):
    adapter = BrowserAdapter(OsaConfig())
    adapter._session = "session"
    calls = 0

    def empty_reply(sock, payload):
        nonlocal calls
        calls += 1
        return b""

    monkeypatch.setattr("os_agent.adapters.browser._send_recv", empty_reply)
    monkeypatch.setattr(adapter, "_connect", lambda: object())
    result = adapter._rpc_sync("execute", {"action": {}})
    assert calls == 1
    assert result["outcome"] == "unknown"
    assert result["retryable"] is False
