"""DesktopAgent API tests — stub mode, no live siblings required."""

from __future__ import annotations

import asyncio

import pytest

from os_agent.api import DesktopAgent
from os_agent.config import OsaConfig
from os_agent.contracts import ActRequest, SideEffect


def reversible_request(verb: str, text: str | None = None) -> ActRequest:
    import time

    return ActRequest(
        task_id="test",
        action_id=f"test-{verb}",
        idempotency_key=f"test-{verb}",
        verb=verb,
        deadline=time.time() + 60.0,
        text=text,
        side_effect_class=SideEffect.REVERSIBLE,
    )


@pytest.mark.asyncio
async def test_screenshot_stub_returns_frame():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        shot = await agent.screenshot()
        assert shot.png_b64 is not None
        assert shot.width == 1440
        assert shot.scale_factor == 2.0
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_click_compatibility_result_preserves_measured_latency():
    agent = DesktopAgent(OsaConfig(stub_mode=True))

    async def delayed_observe(task_id=""):
        await asyncio.sleep(0.002)
        return await agent.perception.observe(task_id=task_id)

    agent.observe = delayed_observe
    try:
        result = await agent.click(100.0, 200.0)
        assert result.ok is True
        assert result.latency_ms >= 2
        assert result.latency_ms == result.meta["latency_ms"]
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_click_logs_and_returns_ok():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        res = await agent.click(100.0, 200.0)
        assert res.ok is True
        assert res.action == "click"
        assert res.latency_ms >= 0
        assert res.latency_ms == res.meta["latency_ms"]
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_click_by_uses_ax_track():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        res = await agent.click_by("OK")
        assert res.ok is True
        assert res.track in ("ax", "visual")
        assert res.meta.get("query") == "OK"
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_type_and_key():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        r1 = await agent.type_text("hello", request=reversible_request("type", "hello"))
        r2 = await agent.key("Return", modifiers=["command"])
        assert r1.ok and r2.ok
        assert r1.action == "type"
        assert r2.action == "key"
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_scroll_and_drag():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        rs = await agent.scroll(100.0, 200.0, dx=0.0, dy=-10.0)
        rd = await agent.drag(10.0, 10.0, 50.0, 50.0)
        assert rs.ok and rd.ok
        assert rs.action == "scroll"
        assert rd.action == "drag"
    finally:
        await agent.close()


@pytest.mark.asyncio
async def test_executor_stub_records_calls():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        await agent.click(1.0, 2.0)
        await agent.type_text("x", request=reversible_request("type", "x"))
        calls = agent.executor.calls
        kinds = [c.get("kind") for c in calls]
        assert "click" in kinds
        assert "type_text" in kinds
    finally:
        await agent.close()
