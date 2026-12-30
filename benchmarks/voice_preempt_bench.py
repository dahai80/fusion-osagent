from __future__ import annotations

import asyncio
import json
import os
import statistics
import tempfile

from os_agent.serve_voice import serve_voice
from os_agent.voice_consumer import ActionDriver

ITERATIONS = 200


class PollDriver(ActionDriver):
    name = "bench-poll"

    def __init__(self) -> None:
        self.interrupt_latencies: list[float] = []
        self.dispatched: list[dict] = []
        self._t_preempt = 0.0
        self._loop = asyncio.get_running_loop()

    async def execute(self, action: dict, should_continue) -> dict:
        while True:
            if not should_continue():
                self.interrupt_latencies.append((self._loop.time() - self._t_preempt) * 1000.0)
                return {"ok": False, "interrupted": True}
            await asyncio.sleep(0.005)


def line(payload: dict) -> bytes:
    return (json.dumps(payload) + "\n").encode()


def action(eid: str, seq: int, epoch: int) -> dict:
    return {
        "type": "os.action",
        "schema_version": "1.0",
        "event_id": eid,
        "session_id": "desk-voice",
        "seq": seq,
        "ts_ms": 1,
        "plan_epoch": epoch,
        "step_id": f"st{seq}",
        "op": "click",
        "target": {"ax_id": "AXButton-1", "xy": [0.5, 0.5]},
    }


def preempt(eid: str, seq: int) -> dict:
    return {
        "type": "control.preempt",
        "schema_version": "1.0",
        "event_id": eid,
        "session_id": "desk-voice",
        "seq": seq,
        "ts_ms": 1,
        "source": "remote_stop",
        "new_plan_epoch": seq,
        "cancel_before_seq": seq,
        "flush_tts": True,
        "clear_overlay": False,
    }


async def main() -> None:
    sock = os.path.join(tempfile.mkdtemp(prefix="fvbench"), "b.sock")
    driver = PollDriver()
    server = await serve_voice(sock, stub=True, driver=driver)
    drain_violations = 0
    reader, writer = await asyncio.open_unix_connection(sock)
    try:
        for i in range(1, ITERATIONS + 1):
            epoch = i * 10 + 5
            # Backlog: 5 queued actions behind the in-flight one.
            for k in range(5):
                writer.write(line(action(f"act{i}{k:02d}xxxx", i * 10 + k, epoch)))
            writer.write(line(action(f"acthead{i}xxxxx", i * 10 + 5, epoch)))
            await writer.drain()
            await asyncio.sleep(0.01)
            before = len(driver.dispatched)
            driver._t_preempt = asyncio.get_running_loop().time()
            writer.write(line(preempt(f"pre{i}xxxxxxx", i * 10 + 5)))
            await writer.drain()
            await asyncio.sleep(0.05)
            if len(driver.dispatched) != before:
                drain_violations += 1
    finally:
        writer.close()
        await server.close()
    lat = sorted(driver.interrupt_latencies)

    def p(q: float) -> float:
        return lat[min(len(lat) - 1, int(q * len(lat)))]

    print(f"iters={len(lat)} interrupted={len(lat)}")
    print(
        f"interrupt p50={p(0.50):.2f}ms p95={p(0.95):.2f}ms "
        f"p99={p(0.99):.2f}ms max={max(lat):.2f}ms mean={statistics.mean(lat):.2f}ms"
    )
    print(f"queue drain violations={drain_violations} (must be 0)")


asyncio.run(main())
