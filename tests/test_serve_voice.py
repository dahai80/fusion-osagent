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
