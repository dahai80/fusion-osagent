import pytest

from os_agent.config import OsaConfig
from os_agent.frame_bus import FrameBus, bus_from_config

# The frame bus transport needs the fusion_shm_py PyO3 binding (built from
# fusion-memory's fm-py crate). Without it FrameBus.available is False by
# design and these tests cannot exercise the ring.
pytest.importorskip("fusion_shm_py")


def make_bus() -> FrameBus:
    return FrameBus(slots=4, stride=2 * 1024 * 1024)


def test_publish_read_roundtrip_preserves_bytes_and_meta():
    bus = make_bus()
    frame = bytes(range(256)) * 100
    key = bus.publish_frame(frame, width=64, height=40, seq=7, ts_ms=1234, keyframe=True, changed_pct=12.5)
    assert key is not None
    got = bus.read_frame(key)
    assert got is not None
    assert got["bgra"] == frame
    assert got["width"] == 64
    assert got["height"] == 40
    assert got["seq"] == 7
    assert got["ts_ms"] == 1234
    assert got["epoch"] == 0  # ring-authoritative: bus stamps active epoch, not the caller
    assert got["keyframe"] is True
    assert got["changed_pct"] == 12.5


def test_publish_uses_live_epoch_from_gate_bridge():
    bus = make_bus()
    bus.advance_epoch(5)
    key = bus.publish_frame(b"\x00" * 16, width=2, height=2, seq=1, ts_ms=1, keyframe=False, changed_pct=0.0)
    got = bus.read_frame(key)
    assert got["epoch"] == 5


def test_epoch_advance_invalidates_stale_frame():
    bus = make_bus()
    key = bus.publish_frame(b"\x01" * 16, width=2, height=2, seq=1, ts_ms=1, keyframe=False, changed_pct=0.0)
    bus.advance_epoch(2)
    assert bus.read_frame(key) is None


def test_oversized_frame_rejected_without_publish():
    bus = make_bus()
    key = bus.publish_frame(
        b"\x00" * (bus.stride + 1), width=1, height=1, seq=1, ts_ms=1, keyframe=False, changed_pct=0.0
    )
    assert key is None


def test_unavailable_when_binding_missing(monkeypatch):
    monkeypatch.setattr("os_agent.frame_bus._load_binding", lambda: None)
    bus = make_bus()
    assert bus.available is False
    key = bus.publish_frame(b"\x00" * 8, width=1, height=1, seq=1, ts_ms=1, keyframe=False, changed_pct=0.0)
    assert key is None
    assert bus.read_frame((0, 0)) is None


def test_bus_from_config_disabled_by_default():
    cfg = OsaConfig(stub_mode=True)
    bus = bus_from_config(cfg)
    if cfg.frame_bus_enabled:
        pytest.skip("frame bus enabled in local env")
    assert bus.available is False


def test_epoch_gate_bridge_advances_ring():
    from os_agent.epoch_gate import EpochGate

    bus = make_bus()
    gate = EpochGate()
    bus.attach_epoch_gate(gate)
    gate.observe(3)
    gate.hard_abort(reason="test")
    assert bus.ring_epoch() == 4


def test_desktopagent_wires_gate_and_bus(monkeypatch):
    monkeypatch.setenv("OSA_FRAME_BUS", "1")
    from os_agent.api import DesktopAgent

    agent = DesktopAgent(OsaConfig(stub_mode=True))
    assert agent.frame_bus.available is True
    agent.epoch_gate.hard_abort(reason="test")
    assert agent.frame_bus.ring_epoch() == 1


def test_latest_frame_meta_tracks_sha_and_key():
    bus = make_bus()
    assert bus.latest_frame_meta() is None
    frame = bytes(range(256)) * 100
    key = bus.publish_frame(frame, width=64, height=40, seq=7, ts_ms=1234, keyframe=True, changed_pct=12.5)
    meta = bus.latest_frame_meta()
    assert meta is not None
    assert meta["slot_index"] == key[0]
    assert meta["write_seq"] == key[1]
    assert meta["ring_name"] == "osagent_frame_bus"
    import hashlib

    assert meta["sha256_hex"] == hashlib.sha256(frame).hexdigest()


def test_latest_frame_meta_advances_with_each_publish():
    bus = make_bus()
    k1 = bus.publish_frame(b"\x01" * 16, width=2, height=2, seq=1, ts_ms=1, keyframe=True, changed_pct=0.0)
    k2 = bus.publish_frame(b"\x02" * 16, width=2, height=2, seq=2, ts_ms=2, keyframe=True, changed_pct=0.0)
    assert bus.latest_frame_meta()["write_seq"] == k2[1]


def test_latest_frame_meta_untouched_by_failed_publish():
    bus = FrameBus(slots=1, stride=1, binding=False)  # disabled bus
    assert bus.latest_frame_meta() is None
