from __future__ import annotations

import asyncio
import json
import time

import pytest

from os_agent.adapters.base import Locator, Screenshot
from os_agent.api import DesktopAgent
from os_agent.config import OsaConfig
from os_agent.contracts import ActRequest, ActStatus, Postcondition, SideEffect, Tier
from os_agent.drivers import project_browser_nodes
from os_agent.targets import StaleTargetError


def request(verb: str = "click", target=None, **kwargs) -> ActRequest:
    return ActRequest(
        task_id="browser:example",
        action_id=kwargs.pop("action_id", "browser-action"),
        idempotency_key=kwargs.pop("idempotency_key", "browser-action"),
        verb=verb,
        deadline=time.time() + 10,
        target=target,
        side_effect_class=SideEffect.REVERSIBLE,
        **kwargs,
    )


def test_browser_projection_is_bounded_and_keeps_typed_identity():
    nodes = [
        {
            "node_id": f"e{index}",
            "role": "button",
            "name": f"Button {index}",
            "current_value": "Ready",
            "bbox": {"x": 10, "y": 20, "width": 100, "height": 30},
        }
        for index in range(300)
    ]
    document, elements = project_browser_nodes(nodes, max_elements=100)
    assert len(elements) == 100
    assert len(document["children"]) == 100
    assert document["children"][0] == {
        "role": "AXButton",
        "label": "Button 0",
        "title": "Button 0",
        "value": "Ready",
        "identifier": "e0",
        "frame": [10.0, 20.0, 100.0, 30.0],
    }
    assert elements[-1]["node_id"] == "e99"
    assert "frame" not in document


@pytest.mark.asyncio
async def test_browser_task_selects_l1_and_url_postcondition():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        observation = await agent.observe(task_id="browser:example")
        assert observation.tier is Tier.L1
        assert observation.driver_id == "browser-stub"
        assert observation.elements[0]["node_id"] == "e1"
        result = await agent.execute(
            request(
                "navigate",
                text="https://example.com/next",
                postconditions=(Postcondition(kind="url_equals", expected="https://example.com/next"),),
            )
        )
        assert result.status is ActStatus.SUCCEEDED
        assert result.postcondition_results[0]["kind"] == "url_equals"
        assert result.postcondition_results[0]["status"] == "PASSED"
        assert result.next_observation.page_id == "https://example.com/next"
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_navigation_invalidates_old_browser_target():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        before = await agent.observe(task_id="browser:example")
        locator, _ = agent.perception._find_in_ax(before.screenshot, "Search")
        assert locator is not None
        target = agent.targets.issue(before, locator)
        await agent.browser.navigate("https://example.com/next")
        fresh = await agent.observe(task_id="browser:example")
        with pytest.raises(StaleTargetError, match="ERR_GENERATION_CHANGED"):
            agent.targets.validate(target, fresh)
        result = await agent.execute(request(target=target), target=target)
        assert result.status is ActStatus.STALE_TARGET
        assert result.error_code == "ERR_GENERATION_CHANGED"
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_unsupported_browser_action_does_not_write_desktop():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        observation = await agent.observe(task_id="browser:example")
        locator, _ = agent.perception._find_in_ax(observation.screenshot, "Search")
        target = agent.targets.issue(observation, locator)
        result = await agent.execute(request("key", target=target, parameters={"key": "ENTER"}))
        assert result.status is ActStatus.FAILED
        assert result.error_code == "ERR_UNSUPPORTED_BROWSER_ACTION"
        assert not [call for call in agent.executor.calls if call["kind"] not in {"inspect_tree", "screenshot"}]
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_browser_projection_does_not_fabricate_viewport_dimensions():
    from fusion_browser_client import AXTreeNode, BBox, SessionInfo

    from os_agent.adapters.browser import _browser_screenshot

    state = SessionInfo(
        sessionId="s1",
        url="https://example.com",
        title="Example",
        interactiveNodes=[AXTreeNode("e1", "link", "Search", bbox=BBox(20, 20, 100, 32))],
    )
    shot = _browser_screenshot(state)
    assert shot.width is None
    assert shot.height is None
    assert shot.meta["coordinate_space_status"] == "protocol_dimensions_required"
    assert "frame" not in json.loads(shot.node_tree)


@pytest.mark.asyncio
async def test_browser_without_protocol_dimensions_downgrades_before_observation():
    from fusion_browser_client import AXTreeNode, BBox, SessionInfo

    from os_agent.adapters.browser import _browser_screenshot

    agent = DesktopAgent(OsaConfig(stub_mode=True))
    state = SessionInfo(
        sessionId="s1",
        url="https://example.com",
        title="Example",
        interactiveNodes=[AXTreeNode("e1", "link", "Search", bbox=BBox(20, 20, 100, 32))],
    )

    async def protocol_without_dimensions():
        return _browser_screenshot(state)

    agent.browser.screenshot = protocol_without_dimensions
    try:
        observation = await agent.observe(task_id="browser:example")
        assert observation.driver_id == "stub-executor"
        assert observation.tier is Tier.L2
        assert agent.metrics.snapshot()["counters"]["perception.browser_downgrade"] == 1
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_browser_root_target_rejects_viewport_geometry_change():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    original = agent.browser.screenshot

    async def changed_dimensions():
        shot = await original()
        return Screenshot(
            png_b64=shot.png_b64,
            width=1440,
            height=900,
            scale_factor=shot.scale_factor,
            node_tree=shot.node_tree,
            meta=shot.meta,
        )

    try:
        before = await agent.observe(task_id="browser:example")
        target = agent.targets.issue(
            before,
            Locator(
                kind="ax",
                x=640,
                y=400,
                ax_role="AXWebArea",
                ax_identifier="browser-root",
            ),
        )
        after = await agent.observe(task_id="browser:example")
        agent.targets.validate(target, after)
        agent.browser.screenshot = changed_dimensions
        changed = await agent.observe(task_id="browser:example")
        with pytest.raises(StaleTargetError, match="ERR_FINGERPRINT_DRIFT|ERR_COORDINATE_SPACE"):
            agent.targets.validate(target, changed)
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_browser_rpc_serializes_official_client_calls(monkeypatch):
    from os_agent.adapters.browser import BrowserAdapter

    adapter = BrowserAdapter(OsaConfig(browser_token="test-token"))
    active = 0
    maximum = 0

    class Client:
        def create_session(self):
            return "s1"

        def screenshot(self, session_id):
            nonlocal active, maximum
            assert session_id == "s1"
            active += 1
            maximum = max(maximum, active)
            time.sleep(0.02)
            active -= 1
            return state()

        def close(self):
            pass

    def state():
        from fusion_browser_client import SessionInfo

        return SessionInfo(sessionId="s1", url="https://example.com", title="Example")

    adapter._client = Client()
    await asyncio.gather(*(adapter.screenshot() for _ in range(8)))
    assert maximum == 1


@pytest.mark.asyncio
async def test_browser_unavailable_records_downgrade_before_desktop():
    agent = DesktopAgent(OsaConfig(stub_mode=True))

    async def unavailable():
        raise OSError("browser socket unavailable")

    agent.browser.screenshot = unavailable
    try:
        observation = await agent.observe(task_id="browser:example")
        assert observation.driver_id == "stub-executor"
        assert observation.tier is Tier.L2
        assert agent.metrics.snapshot()["counters"]["perception.browser_downgrade"] == 1
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_url_postcondition_requires_structured_url_evidence():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        observation = await agent.observe(task_id="browser:example")
        condition = Postcondition(kind="url_equals", expected="about:blank")
        document = json.loads(observation.screenshot.node_tree)
        assert document["url"] == "about:blank"
        result = await agent.verifier.evaluate(condition, observation)
        assert result.status.value == "PASSED"
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_browser_scroll_sends_scroll_delta_y_to_official_client():
    from os_agent.adapters.browser import BrowserAdapter

    adapter = BrowserAdapter(OsaConfig(browser_token="test-token"))
    calls = []

    class Client:
        def create_session(self):
            return "s1"

        def scroll(self, session_id, payload_text=None, scroll_delta_y=None):
            calls.append((session_id, payload_text, scroll_delta_y))
            from fusion_browser_client import SessionInfo

            return SessionInfo(sessionId="s1", url="https://example.com", title="Example")

        def close(self):
            pass

    adapter._client = Client()
    result = await adapter.scroll(delta_y=420.0)
    assert result["ok"] is True
    assert calls == [("s1", None, 420.0)]


def _state_with_coordinate_space():
    from fusion_browser_client import AXTreeNode, BBox, SessionInfo

    return SessionInfo(
        sessionId="s1",
        url="https://example.com",
        title="Example",
        interactiveNodes=[AXTreeNode("e1", "link", "Search", bbox=BBox(20, 20, 100, 32))],
        viewportWidth=1440,
        viewportHeight=900,
        screenshotWidth=2880,
        screenshotHeight=1800,
        deviceScaleFactor=2.0,
        bboxCoordinateSpace="css_pixels",
    )


@pytest.mark.asyncio
async def test_browser_screenshot_with_coordinate_space_evidence_binds_l1():
    from os_agent.adapters.browser import _browser_screenshot

    shot = _browser_screenshot(_state_with_coordinate_space())
    assert shot.width == 2880
    assert shot.height == 1800
    assert shot.scale_factor == 2.0
    assert shot.meta["coordinate_space_status"] == "css_pixels_verified"
    assert shot.meta["bbox_coordinate_space"] == "css_pixels"
    assert shot.meta["viewport_width"] == 1440
    assert shot.meta["viewport_height"] == 900
    assert shot.meta["screenshot_width"] == 2880
    assert shot.meta["screenshot_height"] == 1800
    assert shot.meta["device_scale_factor"] == 2.0


@pytest.mark.asyncio
async def test_browser_l1_selected_when_coordinate_space_verified():
    from os_agent.adapters.browser import _browser_screenshot

    agent = DesktopAgent(OsaConfig(stub_mode=True))
    state = _state_with_coordinate_space()

    async def verified():
        return _browser_screenshot(state)

    agent.browser.screenshot = verified
    try:
        observation = await agent.observe(task_id="browser:example")
        assert observation.driver_id == "browser"
        assert observation.tier is Tier.L1
        assert agent.metrics.snapshot()["counters"].get("perception.browser_downgrade", 0) == 0
    finally:
        await agent.close()
