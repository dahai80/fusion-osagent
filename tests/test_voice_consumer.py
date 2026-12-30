import asyncio
import json
import time

from os_agent.voice_consumer import VoiceConsumer
from os_agent.voice_events import parse_event

import pytest


class FakeDriver:
    def __init__(self) -> None:
        self.dispatched: list[dict] = []
        self.interrupted: list[dict] = []
        self.overlays_cleared = 0
        self.ax_snapshot_sha256 = "b" * 64
        hold = asyncio.Event()
        hold.set()
        self.hold_dispatch = hold

    async def execute(self, action: dict, should_continue) -> dict:
        await self.hold_dispatch.wait()
        if not should_continue():
            self.interrupted.append(action)
            return {"ok": False, "interrupted": True}
        self.dispatched.append(action)
        return {"ok": True}

    def clear_overlays(self) -> None:
        self.overlays_cleared += 1

    def capture_ax_snapshot_sha256(self) -> str:
        return self.ax_snapshot_sha256


class FakeFrameSource:
    def __init__(self, meta=None) -> None:
        self.meta = meta

    def latest_frame_meta(self):
        return self.meta


def _base(etype: str, **kw) -> dict:
    d = {
        "type": etype,
        "event_id": f"evt-{etype}-{kw.get('seq', 1):04d}-abcd",
        "session_id": "s1",
        "seq": kw.pop("seq", 1),
        "ts_ms": int(time.time() * 1000),
    }
    d.update(kw)
    return d


def _action(epoch: int = 1, seq: int = 1, step_id: str = "st1", op: str = "click") -> dict:
    return _base(
        "os.action",
        seq=seq,
        step_id=step_id,
        plan_epoch=epoch,
        op=op,
        target={"display_id": 0, "xy": (0.5, 0.5)},
        timeout_ms=3000,
    )


@pytest.fixture
async def consumer():
    drv = FakeDriver()
    c = VoiceConsumer(
        session_id="s1",
        driver=drv,
        publish_bus=lambda ev: asyncio.sleep(0),
        frame_source=FakeFrameSource(),
    )
    yield c, drv
    await c.close()


async def test_old_epoch_action_dropped_at_enqueue(consumer):
    c, drv = consumer
    c._gate.observe(5)
    await c.handle_raw_line(json.dumps(_action(epoch=4, seq=99)))
    assert drv.dispatched == []


async def test_cancelled_seq_dropped_at_enqueue(consumer):
    c, drv = consumer
    c._gate.observe(1)
    c._gate.cancel(cancel_before_seq=3, reason="test")
    await c.handle_raw_line(json.dumps(_action(epoch=1, seq=3)))
    await c.drain_idle()
    assert drv.dispatched == []


async def test_action_dispatched_via_driver(consumer):
    c, drv = consumer
    await c.handle_raw_line(json.dumps(_action()))
    await c.drain_idle()
    assert len(drv.dispatched) == 1
    assert drv.dispatched[0]["op"] == "click"


async def test_preempt_drains_queue_and_clears_overlays(consumer):
    c, drv = consumer
    c._gate.observe(1)
    drv.hold_dispatch.clear()  # hold st1 mid-flight
    for i in range(1, 4):
        await c.handle_raw_line(json.dumps(_action(seq=i, step_id=f"st{i}")))
    await asyncio.sleep(0.01)  # worker picks st1 and blocks in execute
    await c.handle_raw_line(
        json.dumps(_base("control.preempt", seq=9, source="remote_stop", new_plan_epoch=2, cancel_before_seq=3))
    )
    drv.hold_dispatch.set()  # release st1; gate 3 must abort it
    await c.drain_idle()
    assert drv.overlays_cleared == 1
    # st1 was in flight at preempt time (aborted by gate 3); st2/st3 were
    # queued and must never run.
    dispatched_steps = {a["step_id"] for a in drv.dispatched}
    assert "st2" not in dispatched_steps and "st3" not in dispatched_steps
    assert {a["step_id"] for a in drv.interrupted} <= {"st1"}


async def test_in_flight_action_interrupted_by_preempt(consumer):
    c, drv = consumer
    drv.hold_dispatch = asyncio.Event()
    await c.handle_raw_line(json.dumps(_action()))
    await asyncio.sleep(0.01)  # worker picked it up, dispatch is held
    await c.handle_raw_line(
        json.dumps(_base("control.preempt", seq=9, source="remote_stop", new_plan_epoch=2, cancel_before_seq=1))
    )
    drv.hold_dispatch.set()  # release the slow step; gate 3 must abort it
    await c.drain_idle()
    assert drv.dispatched == []


async def test_physical_preempt_publishes_and_arms_correction(consumer):
    c, drv = consumer
    c._gate.observe(1)
    published = []
    c._publish_bus = lambda ev: published.append(ev) or asyncio.sleep(0)
    c._frame_source = FakeFrameSource(
        {"ring_name": "fusion_shm_display0", "slot_index": 2, "write_seq": 7, "sha256_hex": "a" * 64}
    )
    await c.on_physical_preempt(source="physical_input", reason="mouse")
    await asyncio.sleep(0)
    assert len(published) == 1
    ev = published[0]
    assert ev.type == "control.preempt"
    assert ev.source == "physical_input"
    assert ev.new_plan_epoch == 2


async def test_correction_captured_within_window(consumer):
    c, drv = consumer
    published = []
    c._publish_bus = lambda ev: published.append(ev) or asyncio.sleep(0)
    c._frame_source = FakeFrameSource(
        {"ring_name": "fusion_shm_display0", "slot_index": 2, "write_seq": 7, "sha256_hex": "a" * 64}
    )
    await c.on_physical_preempt(source="physical_input")
    await c.on_human_correction_recorded(
        {"op": "click", "xy": (0.3, 0.4), "delta_ms": 800}
    )
    await asyncio.sleep(0)
    assert len(published) == 2
    corr = published[1]
    assert corr.type == "vla.correction_captured"
    assert corr.privacy_masked is True
    assert corr.frame_sha256 == "a" * 64
    assert corr.shm_frame_slot == 2
    assert corr.rejected_step_id is None


async def test_correction_outside_window_silently_dropped(consumer):
    c, drv = consumer
    published = []
    c._publish_bus = lambda ev: published.append(ev) or asyncio.sleep(0)
    c._frame_source = FakeFrameSource({"ring_name": "r", "slot_index": 0, "write_seq": 1, "sha256_hex": "a" * 64})
    await c.on_physical_preempt()
    c._pending_correction.ts_monotonic -= 6.0  # wind the clock past the 5s window
    await c.on_human_correction_recorded({"op": "click", "xy": (0.3, 0.4), "delta_ms": 6000})
    await asyncio.sleep(0)
    assert len(published) == 1  # only the preempt, no correction


async def test_correction_without_frame_meta_not_captured(consumer):
    c, drv = consumer
    published = []
    c._publish_bus = lambda ev: published.append(ev) or asyncio.sleep(0)
    await c.on_physical_preempt()
    await c.on_human_correction_recorded({"op": "click", "xy": (0.3, 0.4), "delta_ms": 100})
    await asyncio.sleep(0)
    assert len(published) == 1


async def test_malformed_line_rejected_not_fatal(consumer):
    c, drv = consumer
    await c.handle_raw_line("{not json")
    await c.handle_raw_line(json.dumps({"type": "os.action", "bogus": True}))
    assert drv.dispatched == []


async def test_unknown_event_type_rejected(consumer):
    c, drv = consumer
    await c.handle_raw_line(
        json.dumps(_base("user.unknown", seq=1))
    )
    assert drv.dispatched == []
