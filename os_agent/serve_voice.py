from __future__ import annotations

import asyncio
import signal
from collections.abc import Callable

from fusion_core import get_logger

from os_agent.adapters.executor import ExecutorAdapter
from os_agent.config import OsaConfig
from os_agent.frame_bus import FrameBus
from os_agent.voice_consumer import ActionDriver, VoiceConsumer
from os_agent.voice_server import VoiceServer

log = get_logger("os_agent.serve_voice")


class StubActionDriver:
    name = "stub-voice"

    def __init__(self) -> None:
        self.dispatched: list[dict] = []

    async def execute(self, action: dict, should_continue: Callable[[], bool]) -> dict:
        self.dispatched.append(action)
        if not should_continue():
            return {"ok": False, "interrupted": True}
        return {"ok": True}

    def clear_overlays(self) -> None:
        return

    def capture_ax_snapshot_sha256(self) -> str:
        return ""


class ExecutorDriver:
    name = "executor-voice"

    def __init__(self, adapter: ExecutorAdapter) -> None:
        self._adapter = adapter

    async def execute(self, action: dict, should_continue: Callable[[], bool]) -> dict:
        try:
            await self._adapter.run(action)
        except Exception as exc:
            log.warning("voice executor dispatch failed: %s", type(exc).__name__)
            return {"ok": False, "error": str(exc)}
        if not should_continue():
            return {"ok": False, "interrupted": True}
        return {"ok": True}

    def clear_overlays(self) -> None:
        # The executor adapter has no overlay surface yet; clearing is a
        # consumer-side no-op until it does. Never raise from here: preempt
        # handlers must complete.
        log.debug("voice executor overlay clear requested (no-op)")

    def capture_ax_snapshot_sha256(self) -> str:
        capture = getattr(self._adapter, "capture_ax_snapshot_sha256", None)
        if capture is None:
            return ""
        try:
            return str(capture())
        except Exception:
            log.warning("voice executor ax snapshot capture failed", exc_info=True)
            return ""


def _driver(cfg: OsaConfig) -> ActionDriver:
    if cfg.stub_mode:
        return StubActionDriver()
    return ExecutorDriver(ExecutorAdapter(cfg))


async def serve_voice(
    socket_path: str,
    stub: bool = True,
    session_id: str = "desk-voice",
    bus: FrameBus | None = None,
    driver: ActionDriver | None = None,
) -> VoiceServer:
    cfg = OsaConfig(stub_mode=stub)
    frame_bus = bus if bus is not None else FrameBus(slots=1, stride=1)
    consumer = VoiceConsumer(
        session_id=session_id,
        driver=driver if driver is not None else _driver(cfg),
        publish_bus=lambda ev: asyncio.sleep(0),
        frame_source=frame_bus,
    )
    server = VoiceServer(socket_path, consumer)
    await server.start()
    return server


async def run_serve_voice(socket_path: str, stub: bool = True) -> int:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    server = await serve_voice(socket_path, stub=stub)
    log.info("voice service ready path=%s stub=%s", socket_path, stub)
    try:
        await stop.wait()
    finally:
        await server.close()
    return 0
