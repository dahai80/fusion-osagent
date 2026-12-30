"""Deterministic acceptance groups for the voice control plane (review-1230 P2).

Group 1 — old-epoch zero leakage: 5 slow epoch-1 actions, preempt lands
mid-flight, assert zero residual step execution from the dead epoch.
Group 2 — fail-closed masking: unmasked frames never reach the ring; a
missing window list black-frames everything with sha256 binding.
Group 3 — correction binding: preempt freezes frame evidence, the human
trace inside the 5 s window publishes a bound, privacy-masked sample.
"""

import asyncio
import hashlib

import numpy as np
import pytest
from test_voice_consumer import FakeDriver, FakeFrameSource, _action, _base

from os_agent.frame_bus import FrameBus
from os_agent.privacy_mask import VisibleWindowRect, apply_mask
from os_agent.voice_consumer import VoiceConsumer
from os_agent.voice_events import parse_event


def parse_event_json(raw: dict):
    import json


    return parse_event(json.dumps(raw))


async def _publish_sink(sink: list):
    async def _pub(ev):
        sink.append(ev)
        await asyncio.sleep(0)

    return _pub


@pytest.mark.asyncio
async def test_group1_old_epoch_zero_leakage():
    drv = FakeDriver()
    drv.hold_dispatch.clear()  # every dispatch blocks mid-flight
    published: list = []
    c = VoiceConsumer("s1", drv, await _publish_sink(published), FakeFrameSource())
    await c.handle_event(parse_event_json(_action(epoch=1, seq=1, step_id="slow-1")))
    for i in range(2, 6):
        await c.handle_event(parse_event_json(_action(epoch=1, seq=i, step_id=f"slow-{i}")))
    await asyncio.sleep(0.01)  # worker picked slow-1, blocked in execute

    await c.handle_event(
        parse_event_json(
            _base("control.preempt", seq=10, source="remote_stop", new_plan_epoch=2, cancel_before_seq=5)
        )
    )
    drv.hold_dispatch.set()
    await c.drain_idle()

    # Gate 3 aborted the in-flight step; gates 1/2 dropped the other four.
    assert all(a["step_id"] != f"slow-{i}" for a in drv.dispatched for i in (2, 3, 4, 5))
    assert {a["step_id"] for a in drv.interrupted} == {"slow-1"}
    # The physical-preempt analog bumps the epoch and publishes upstream.
    await c.on_physical_preempt(source="physical_input")
    assert any(ev.type == "control.preempt" for ev in published)
    await c.close()


@pytest.mark.asyncio
async def test_group2_fail_closed_masking_into_ring():
    pytest.importorskip("fusion_shm_py")
    bus = FrameBus(slots=4, stride=2 * 1024 * 1024)
    assert bus.available

    h, w = 40, 64
    rng = np.random.default_rng(3)
    frame = rng.integers(16, 255, size=(h, w, 4), dtype=np.uint8)
    frame[:, :, 3] = 255

    # Sensitive window covering the right half; mask BEFORE publish.
    masked, n = apply_mask(
        frame,
        [VisibleWindowRect("com.apple.Finder", "Finder", (0.0, 0.0, 0.5, 1.0)),
         VisibleWindowRect("com.1password.1password", "1Password", (0.5, 0.0, 0.5, 1.0))],
    )
    assert n == 1
    assert masked[:, w // 2 :, :3].max() == 0

    key = bus.publish_frame(
        np.ascontiguousarray(masked).tobytes(), width=w, height=h, seq=1, ts_ms=1, keyframe=True, changed_pct=0.0
    )
    assert key is not None
    meta = bus.latest_frame_meta()
    assert meta["sha256_hex"] == hashlib.sha256(np.ascontiguousarray(masked).tobytes()).hexdigest()

    got = bus.read_frame(key)
    assert got is not None
    assert hashlib.sha256(got["bgra"]).hexdigest() == meta["sha256_hex"]

    # Fail-closed: no window list -> whole frame black.
    black, n2 = apply_mask(frame, None)
    assert n2 == -1
    assert black[:, :, :3].max() == 0


@pytest.mark.asyncio
async def test_group3_correction_binding_end_to_end():
    drv = FakeDriver()
    published: list = []
    c = VoiceConsumer(
        "s1",
        drv,
        await _publish_sink(published),
        FakeFrameSource(
            {"ring_name": "osagent_frame_bus", "slot_index": 3, "write_seq": 42, "sha256_hex": "c" * 64}
        ),
    )
    await c.on_physical_preempt(source="physical_input", reason="mouse_takeover")
    await c.on_human_correction_recorded({"op": "click", "xy": (0.42, 0.6), "delta_ms": 1200})
    await asyncio.sleep(0)

    corrections = [ev for ev in published if ev.type == "vla.correction_captured"]
    assert len(corrections) == 1
    corr = corrections[0]
    assert corr.privacy_masked is True
    assert corr.shm_ring_name == "osagent_frame_bus"
    assert corr.shm_frame_slot == 3
    assert corr.frame_sha256 == "c" * 64
    assert corr.human_action.op == "click"
    assert corr.rejected_step_id is None
    await c.close()
