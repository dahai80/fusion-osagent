from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path

import pytest

from os_agent.serve_voice import ExecutorDriver, StubActionDriver, serve_voice


def _tmp_sock(name: str) -> str:
    return str(Path(tempfile.mkdtemp(prefix="fvstest")) / f"{name}.sock")


@pytest.mark.asyncio
async def test_stub_serve_voice_executes_actions_and_relays_events():
    sock = _tmp_sock("serve")
    driver = StubActionDriver()
    server = await serve_voice(sock, stub=True, driver=driver)
    try:
        assert os.path.exists(sock)
        reader, writer = await asyncio.open_unix_connection(sock)
        writer.write(
            (
                json.dumps(
                    {
                        "type": "os.action",
                        "schema_version": "1.0",
                        "event_id": "evt00001",
                        "session_id": "s1",
                        "seq": 1,
                        "ts_ms": 1,
                        "plan_epoch": 0,
                        "step_id": "st1",
                        "op": "click",
                        "target": {"ax_id": "AXButton-1", "xy": [0.5, 0.5]},
                    }
                )
                + "\n"
            ).encode()
        )
        await writer.drain()
        for _ in range(50):
            if driver.dispatched:
                break
            await asyncio.sleep(0.05)
        assert driver.dispatched, "valid os.action must reach the driver"
        assert driver.dispatched[0]["op"] == "click"
        writer.close()
    finally:
        await server.close()
    assert not os.path.exists(sock), "socket file removed on close"


@pytest.mark.asyncio
async def test_serve_voice_rejects_non_contract_events():
    sock = _tmp_sock("reject")
    driver = StubActionDriver()
    server = await serve_voice(sock, stub=True, driver=driver)
    try:
        reader, writer = await asyncio.open_unix_connection(sock)
        writer.write((json.dumps({"type": "heartbeat"}) + "\n").encode())
        writer.write(
            (
                json.dumps(
                    {
                        "type": "os.action",
                        "schema_version": "1.0",
                        "event_id": "bad",
                        "session_id": "s1",
                        "seq": 1,
                        "ts_ms": 1,
                        "plan_epoch": 0,
                        "step_id": "st1",
                        "op": "click",
                        "target": {"x": 1, "y": 2},
                    }
                )
                + "\n"
            ).encode()
        )
        await writer.drain()
        await asyncio.sleep(0.3)
        assert not driver.dispatched, "invalid events must be rejected before dispatch"
        writer.close()
    finally:
        await server.close()


@pytest.mark.asyncio
async def test_drivers_satisfy_full_action_driver_protocol():
    class BareAdapter:
        async def run(self, action: dict) -> dict:
            return {"ok": True}

    for driver in (StubActionDriver(), ExecutorDriver(BareAdapter())):
        driver.clear_overlays()
        assert isinstance(driver.capture_ax_snapshot_sha256(), str)


@pytest.mark.asyncio
async def test_remote_preempt_with_clear_overlay_never_kills_the_loop():
    class NoOverlayDriver(StubActionDriver):
        clear_overlays = None  # type: ignore[assignment]

    sock = _tmp_sock("preempt")
    driver = StubActionDriver()
    server = await serve_voice(sock, stub=True, driver=driver)
    try:
        reader, writer = await asyncio.open_unix_connection(sock)
        writer.write(
            (
                json.dumps(
                    {
                        "type": "control.preempt",
                        "schema_version": "1.0",
                        "event_id": "pre00001",
                        "session_id": "desk-voice",
                        "seq": 1,
                        "ts_ms": 1,
                        "source": "remote_stop",
                        "new_plan_epoch": 1,
                        "cancel_before_seq": 1,
                        "clear_overlay": True,
                    }
                )
                + "\n"
            ).encode()
        )
        await writer.drain()
        await asyncio.sleep(0.2)
        # The lane must survive and keep consuming contract events.
        writer.write(
            (
                json.dumps(
                    {
                        "type": "os.action",
                        "schema_version": "1.0",
                        "event_id": "after0001",
                        "session_id": "desk-voice",
                        "seq": 2,
                        "ts_ms": 1,
                        "plan_epoch": 1,
                        "step_id": "st2",
                        "op": "click",
                        "target": {"ax_id": "AXButton-1", "xy": [0.5, 0.5]},
                    }
                )
                + "\n"
            ).encode()
        )
        await writer.drain()
        for _ in range(50):
            if driver.dispatched:
                break
            await asyncio.sleep(0.05)
        assert driver.dispatched, "connection must survive a preempt whose overlay clear fails"
        writer.close()
    finally:
        await server.close()


@pytest.mark.asyncio
async def test_stub_driver_records_dispatch_and_honors_cancel():
    driver = StubActionDriver()
    result = await driver.execute({"op": "click"}, lambda: True)
    assert result["ok"] is True
    assert driver.dispatched == [{"op": "click"}]
    result = await driver.execute({"op": "click"}, lambda: False)
    assert result == {"ok": False, "interrupted": True}


@pytest.mark.asyncio
async def test_executor_driver_wraps_adapter_run():
    class FakeAdapter:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def run(self, action: dict) -> dict:
            self.calls.append(action)
            return {"ok": True, "node_tree": "{}"}

    adapter = FakeAdapter()
    driver = ExecutorDriver(adapter)
    result = await driver.execute({"op": "click"}, lambda: True)
    assert result["ok"] is True
    assert adapter.calls == [{"op": "click"}]
    interrupted = await driver.execute({"op": "click"}, lambda: False)
    assert interrupted == {"ok": False, "interrupted": True}


@pytest.mark.asyncio
async def test_executor_driver_swallows_adapter_errors():
    class BrokenAdapter:
        async def run(self, action: dict) -> dict:
            raise RuntimeError("executor down")

    driver = ExecutorDriver(BrokenAdapter())
    result = await driver.execute({"op": "click"}, lambda: True)
    assert result["ok"] is False
    assert "executor down" in result["error"]
