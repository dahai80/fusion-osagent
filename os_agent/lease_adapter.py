import asyncio
import json
import os
from dataclasses import dataclass

from fusion_core import get_logger

from os_agent.lease_worker import LeaseDenied, LeaseSupervisor, WorkerPolicy

log = get_logger("os_agent.lease_adapter")

# Step states distinguish cancelled / executed / unknown — a cancel reply
# is never treated as proof the platform never saw the request.
STATE_QUEUED = "queued"
STATE_CANCELLED = "cancelled"
STATE_EXECUTED = "executed"
STATE_UNKNOWN = "result_unknown"


class FakeInputDaemon:
    # Stand-in for the real AX/input endpoint: a UDS newline-JSON server
    # that records executed steps and can inject latency. Tests drive the
    # actual adapter boundary through this, not through mocks of the client.

    def __init__(self, socket_path: str):
        self.socket_path = socket_path
        self._server: asyncio.Server | None = None
        self._executed: list[str] = []
        self._payloads: dict[str, dict] = {}
        self._latency = 0.0
        self._epoch = 0

    async def start(self):
        try:
            os.unlink(self.socket_path)
        except FileNotFoundError:
            pass
        self._server = await asyncio.start_unix_server(self._handle, path=self.socket_path)

    async def stop(self):
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    def set_latency(self, seconds: float):
        self._latency = seconds

    def restart_epoch(self):
        # Endpoint restart: old queue is invalid by default.
        self._epoch += 1
        self._executed.clear()
        self._payloads.clear()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        while True:
            line = await reader.readline()
            if not line:
                break
            payload = json.loads(line.decode())
            if self._epoch > 0 and payload.get("epoch") != self._epoch:
                writer.write(b'{"status":"cancelled_epoch"}\n')
                await writer.drain()
                continue
            if self._latency:
                await asyncio.sleep(self._latency)
            self._executed.append(payload.get("step_id"))
            self._payloads[payload.get("step_id")] = payload
            writer.write(b'{"status":"executed"}\n')
            await writer.drain()
        writer.close()

    def executed_steps(self) -> list:
        return list(self._executed)

    def last_payload(self) -> dict:
        return next(iter(self._payloads.values()), {})


@dataclass
class _Step:
    binding: object
    action: str
    origin: str
    field: str
    screenshot_ref: str | None = None
    element_assertion: dict | None = None
    state: str = STATE_QUEUED
    daemon_epoch: int = 0


class LeaseGuardedExecutor:
    # Sits between the model and the actual input endpoint. Every command
    # carries the lease binding; the supervisor rechecks it at submit
    # (enqueue), dispatch (dequeue) and immediately before the effect.

    def __init__(self, daemon: FakeInputDaemon, supervisor: LeaseSupervisor, policy: WorkerPolicy):
        self.daemon = daemon
        self.supervisor = supervisor
        self.policy = policy
        self._steps: dict[str, _Step] = {}
        self._seen_steps: set[str] = set()

    async def submit(
        self,
        binding,
        action: str,
        origin: str,
        field: str,
        screenshot_ref: str | None = None,
        element_assertion: dict | None = None,
    ):
        self.policy.authorize(
            action=action,
            origin=origin,
            field=field,
            screenshot_ref=screenshot_ref,
            element_assertion=element_assertion,
        )
        # Duplicate dedupe happens BEFORE the supervisor enqueue: a replayed
        # step id never re-enters any gate (matches the browser endpoint).
        if binding.step_id in self._seen_steps:
            log.info(f"duplicate step ignored: step={binding.step_id}")
            return
        self.supervisor.enqueue(binding)
        self._seen_steps.add(binding.step_id)
        self._steps[binding.step_id] = _Step(
            binding=binding,
            action=action,
            origin=origin,
            field=field,
            screenshot_ref=screenshot_ref,
            element_assertion=element_assertion,
            daemon_epoch=self.daemon._epoch,
        )
        log.info(f"step queued: step={binding.step_id} lease={binding.lease_id}")

    async def drain(self):
        for step_id, step in list(self._steps.items()):
            if step.state != STATE_QUEUED:
                continue
            try:
                # dequeue gate
                self.supervisor.dequeue(step.binding)
                # pre-effect gate, immediately before the effect
                self.supervisor.pre_effect(step.binding)
            except LeaseDenied as e:
                log.warning(f"step denied at dispatch: step={step_id} error={e}")
                step.state = STATE_CANCELLED
                continue
            if step.daemon_epoch != self.daemon._epoch:
                log.warning(f"stale epoch rejected by endpoint: step={step_id}")
                step.state = STATE_CANCELLED
                continue
            payload = {
                "session_id": step.binding.session_id,
                "epoch": step.binding.epoch,
                "lease_id": step.binding.lease_id,
                "operation_id": step.binding.operation_id,
                "step_id": step.binding.step_id,
                "expires_at": step.binding.expires_at,
                "action": step.action,
                "origin": step.origin,
                "field": step.field,
            }
            try:
                reply = await self._send(payload)
            except (TimeoutError, OSError, ValueError) as e:
                # Transport loss after send leaves the outcome unknown: the
                # step must never be re-queued (a replay would duplicate the
                # effect) and the session quarantines until operator recovery.
                log.warning(f"endpoint transport failure: step={step_id} error={e}")
                step.state = STATE_UNKNOWN
                self.supervisor.report_anomaly(step.binding.session_id, kind="transport_unknown")
                continue
            step.state = STATE_EXECUTED if reply.get("status") == "executed" else STATE_UNKNOWN
            log.info(f"endpoint reply: step={step_id} state={step.state}")

    async def _send(self, payload: dict) -> dict:
        reader, writer = await asyncio.open_unix_connection(self.daemon.socket_path)
        try:
            writer.write((json.dumps(payload) + "\n").encode())
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), timeout=5)
            return json.loads(line.decode())
        finally:
            writer.close()

    def step_states(self) -> dict:
        return {sid: s.state for sid, s in self._steps.items()}
