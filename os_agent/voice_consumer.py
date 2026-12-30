"""Voice control plane consumer (review-1230 Phase 2).

Single-direction consumer of the unified voice contract (voice_events.py):
os.action / os.overlay / control.preempt in, control.preempt /
vla.correction_captured out. Transport is NDJSON over a local UDS; the same
handler is reused for events arriving via the fusion-desk WSS channel.

Race safety rides the existing EpochGate execution fence (fusion-gateway#946)
extended with the cancel_before_seq seq fence. Every os.action passes three
gates: enqueue (admit_action), dequeue (admit_action again — the queue wait
window), and mid-action (is_epoch_current polled by the driver between
steps). Actions are dispatched through an injected driver that wraps the
fusion-executor adapter — no direct CGEvent injection here.

Physical preemption freezes the latest masked-frame metadata plus an AX-tree
snapshot digest, publishes a control.preempt, and arms a 5 s correction
window: a human correction trace inside the window becomes a
vla.correction_captured training sample (privacy_masked is a hard literal
and is re-verified before publish).
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from fusion_core import get_logger

from os_agent.epoch_gate import EpochGate, FenceDecision
from os_agent.voice_events import (
    ControlPreemptEvent,
    FusionDeskEvent,
    HumanActionTrace,
    OsActionEvent,
    OsOverlayEvent,
    VlaCorrectionCapturedEvent,
    parse_event,
)
from os_agent.voice_overlay import OverlayManager, StubOverlayDriver

log = get_logger("os_agent.voice_consumer")

CORRECTION_CAPTURE_WINDOW_S = 5.0
ACTION_QUEUE_MAX = 64

BusPublishFn = Callable[[Any], Awaitable[None]]


class ActionDriver(Protocol):
    """Thin dispatch seam over the fusion-executor adapter (no CGEvent here)."""

    async def execute(self, action: dict, should_continue: Callable[[], bool]) -> dict: ...

    def clear_overlays(self) -> None: ...

    def capture_ax_snapshot_sha256(self) -> str: ...


class FrameMetaSource(Protocol):
    def latest_frame_meta(self) -> dict | None: ...


class _PreemptContext:
    __slots__ = ("ts_monotonic", "rejected_step_id", "frame_meta", "ax_snapshot_sha256")

    def __init__(self, rejected_step_id: str | None, frame_meta: dict, ax_snapshot_sha256: str) -> None:
        self.ts_monotonic = time.monotonic()
        self.rejected_step_id = rejected_step_id
        self.frame_meta = frame_meta
        self.ax_snapshot_sha256 = ax_snapshot_sha256


class VoiceConsumer:
    def __init__(
        self,
        session_id: str,
        driver: ActionDriver,
        publish_bus: BusPublishFn,
        frame_source: FrameMetaSource | None = None,
        overlay_manager: OverlayManager | None = None,
    ) -> None:
        self._session_id = session_id
        self._driver = driver
        self._publish_bus = publish_bus
        self._frame_source = frame_source
        self._overlays = overlay_manager or OverlayManager(StubOverlayDriver())
        self._gate = EpochGate()
        self._queue: asyncio.Queue[OsActionEvent] = asyncio.Queue(maxsize=ACTION_QUEUE_MAX)
        self._seq = 0
        self._current_step_id: str | None = None
        self._pending_correction: _PreemptContext | None = None
        self._busy = False
        self._closed = False
        self._worker: asyncio.Task[None] | None = None

    # -- lifecycle ---------------------------------------------------------

    def _ensure_worker(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.get_running_loop().create_task(self._action_worker_loop())

    async def close(self) -> None:
        self._closed = True
        self._gate.cancel(cancel_before_seq=self._seq, reason="consumer_close")
        self._drain_queue()
        self._overlays.clear_all()
        if self._worker is not None:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)

    async def drain_idle(self) -> None:
        # Test/verification helper: wait until the queue is empty and no
        # dispatch is in flight.
        self._ensure_worker()
        while not self._queue.empty() or self._busy:
            await asyncio.sleep(0.01)

    # -- ingest ------------------------------------------------------------

    async def handle_raw_line(self, raw_json: str | bytes) -> None:
        # Transport-level guard: a malformed line must never kill the socket
        # loop or the worker.
        try:
            event = parse_event(raw_json)
        except Exception as e:
            log.warning("voice event rejected: %s", e)
            return
        await self.handle_event(event)

    async def handle_event(self, event: FusionDeskEvent) -> None:
        self._ensure_worker()
        if isinstance(event, ControlPreemptEvent):
            self._on_remote_preempt(event)
            return
        if isinstance(event, OsOverlayEvent):
            await self._overlays.handle(event)
            return
        if isinstance(event, OsActionEvent):
            # Gate 1: enqueue-time epoch/seq check — stale plans never queue.
            # PASS_ADVANCE is a legal newer-epoch command (reordering tolerated).
            decision = self._gate.admit_action(event.plan_epoch, event.seq)
            if decision is FenceDecision.DROP_STALE or decision is FenceDecision.DROP_SUSPENDED:
                return
            try:
                self._queue.put_nowait(event)
            except asyncio.QueueFull:
                log.warning("action queue full, dropping step=%s seq=%d", event.step_id, event.seq)
            return
        log.info("voice event type=%s not handled by consumer", getattr(event, "type", "?"))

    # -- preempt paths -----------------------------------------------------

    def _on_remote_preempt(self, event: ControlPreemptEvent) -> None:
        new_epoch = self._gate.cancel(
            cancel_before_seq=event.cancel_before_seq,
            reason=event.reason or event.source,
            new_plan_epoch=event.new_plan_epoch,
        )
        dropped = self._drain_queue()
        if event.clear_overlay:
            # Overlay cleanup must never abort the preempt path mid-flight.
            try:
                self._driver.clear_overlays()
            except Exception:
                log.warning("voice driver overlay clear failed", exc_info=True)
            self._overlays.clear_all()
        log.info("remote preempt applied source=%s new_epoch=%d dropped=%d", event.source, new_epoch, dropped)

    async def on_physical_preempt(self, source: str = "physical_input", reason: str | None = None) -> None:
        # CGEventTap / barge-in path: bump the fence, wipe state, freeze the
        # evidence needed to bind a correction sample to the preempted frame.
        rejected_step = self._current_step_id
        new_epoch = self._gate.cancel(cancel_before_seq=self._seq, reason=reason or source)
        dropped = self._drain_queue()
        self._driver.clear_overlays()
        self._overlays.clear_all()

        meta = self._frame_source.latest_frame_meta() if self._frame_source is not None else None
        if meta is not None:
            try:
                ax_sha = self._driver.capture_ax_snapshot_sha256()
            except Exception:
                ax_sha = ""
                log.warning("voice driver ax snapshot capture failed", exc_info=True)
            self._pending_correction = _PreemptContext(
                rejected_step_id=rejected_step,
                frame_meta=meta,
                ax_snapshot_sha256=ax_sha,
            )
        preempt_ev = ControlPreemptEvent(
            event_id=uuid.uuid4().hex,
            session_id=self._session_id,
            seq=self._next_seq(),
            ts_ms=int(time.time() * 1000),
            source=source,  # type: ignore[arg-type]
            new_plan_epoch=new_epoch,
            cancel_before_seq=self._seq,
            flush_tts=True,
            clear_overlay=True,
            reason=reason or "local_physical_takeover",
        )
        log.info(
            "physical preempt source=%s new_epoch=%d dropped=%d frame_meta=%s",
            source,
            new_epoch,
            dropped,
            meta is not None,
        )
        await self._publish_bus(preempt_ev)

    async def on_human_correction_recorded(self, trace: dict) -> None:
        # Called by the physical-input tap when a human correction lands.
        ctx = self._pending_correction
        if ctx is None:
            return
        self._pending_correction = None
        if (time.monotonic() - ctx.ts_monotonic) > CORRECTION_CAPTURE_WINDOW_S:
            log.info("correction outside %.0fs window, dropped", CORRECTION_CAPTURE_WINDOW_S)
            return
        human = HumanActionTrace(**trace)
        correction_ev = VlaCorrectionCapturedEvent(
            event_id=uuid.uuid4().hex,
            session_id=self._session_id,
            seq=self._next_seq(),
            ts_ms=int(time.time() * 1000),
            shm_ring_name=ctx.frame_meta["ring_name"],
            shm_frame_slot=ctx.frame_meta["slot_index"],
            frame_sha256=ctx.frame_meta["sha256_hex"],
            ax_snapshot_sha256=ctx.ax_snapshot_sha256,
            rejected_step_id=ctx.rejected_step_id,
            human_action=human,
            privacy_masked=True,
        )
        # Hard gate: privacy_masked is a Literal[True] contract field; verify
        # again before the sample leaves the process (review-1230 double-check).
        if correction_ev.privacy_masked is not True:
            log.error("correction sample refused: privacy_masked is not True")
            return
        await self._publish_bus(correction_ev)
        log.info(
            "correction captured step=%s slot=%d",
            ctx.rejected_step_id,
            ctx.frame_meta["slot_index"],
        )

    # -- worker ------------------------------------------------------------

    async def _action_worker_loop(self) -> None:
        while not self._closed:
            action = await self._queue.get()
            # Gate 2: dequeue-time recheck — the fence may have moved while
            # this action sat in the queue.
            decision = self._gate.admit_action(action.plan_epoch, action.seq)
            if decision is FenceDecision.DROP_STALE or decision is FenceDecision.DROP_SUSPENDED:
                log.info("action dropped at dequeue step=%s", action.step_id)
                continue
            self._current_step_id = action.step_id
            self._busy = True
            try:
                # Gate 3: the driver polls is_epoch_current between steps so
                # a mid-action preempt truncates at step granularity.
                plan_epoch = action.plan_epoch

                def should_continue(ep: int = plan_epoch) -> bool:
                    return self._gate.is_epoch_current(ep)

                result = await self._driver.execute(self._to_dispatch(action), should_continue)
                if not result.get("ok"):
                    log.info(
                        "action not completed step=%s interrupted=%s",
                        action.step_id,
                        result.get("interrupted", False),
                    )
            except Exception as e:
                log.error("action dispatch failed step=%s: %s", action.step_id, e)
            finally:
                self._busy = False
                self._current_step_id = None

    def _to_dispatch(self, event: OsActionEvent) -> dict:
        return {
            "op": event.op,
            "step_id": event.step_id,
            "speed": event.speed,
            "target": event.target.model_dump(),
            "text": event.text,
            "keys": event.keys,
            "scroll_delta": event.scroll_delta,
            "timeout_ms": event.timeout_ms,
            "plan_epoch": event.plan_epoch,
        }

    # -- helpers -----------------------------------------------------------

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _drain_queue(self) -> int:
        dropped = 0
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
                dropped += 1
            except asyncio.QueueEmpty:
                break
        return dropped
