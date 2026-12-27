import pytest

from os_agent.frame_bus import FrameBus
from os_agent.frame_source import FrameBusSource

# Frame capture/publish needs the fusion_shm_py PyO3 binding; skip the suite
# where the binding is not built (e.g. linux CI without fusion-memory).
pytest.importorskip("fusion_shm_py")


class FakeStream:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.callback = None
        self.started = False
        self.stopped = False

    def start(self, callback):
        self.callback = callback
        self.started = True

    def stop(self):
        self.stopped = True


class BrokenStream:
    def __init__(self, **kwargs):
        raise RuntimeError("Screen Recording TCC not granted — grant in System Settings")


def make_pair(monkeypatch, stream_cls):
    made = []

    def factory(**kwargs):
        s = stream_cls(**kwargs)
        made.append(s)
        return s

    monkeypatch.setattr("os_agent.frame_source._make_stream", factory)
    bus = FrameBus(slots=4, stride=2 * 1024 * 1024)
    return bus, FrameBusSource(bus), made


def test_start_publishes_frames_to_bus(monkeypatch):
    bus, source, made = make_pair(monkeypatch, FakeStream)
    source.start()
    assert source.running is True
    assert made[0].started
    made[0].callback(
        {"frame_bgra": b"\x10" * 8, "width": 2, "height": 1, "dirty_rois": [], "seq": 1, "ts_ms": 42, "keyframe": True}
    )
    frame = bus.read_frame(source.last_key)
    assert frame is not None
    assert frame["bgra"] == b"\x10" * 8
    assert frame["seq"] == 1
    assert frame["ts_ms"] == 42
    assert frame["keyframe"] is True
    source.stop()
    assert made[0].stopped
    assert source.running is False


def test_double_start_is_noop(monkeypatch):
    _, source, made = make_pair(monkeypatch, FakeStream)
    source.start()
    source.start()
    assert len(made) == 1


def test_stop_without_start_is_noop(monkeypatch):
    _, source, made = make_pair(monkeypatch, FakeStream)
    source.stop()
    assert made == []


def test_tcc_failure_degrades_without_raising(monkeypatch):
    bus, source, _made = make_pair(monkeypatch, BrokenStream)
    source.start()
    assert source.running is False
    assert source.last_key is None
    assert bus.available is True


def test_malformed_payload_skipped(monkeypatch):
    bus, source, made = make_pair(monkeypatch, FakeStream)
    source.start()
    last = source.last_key
    made[0].callback({"width": 2})
    made[0].callback(
        {"frame_bgra": b"", "width": 2, "height": 1, "dirty_rois": [], "seq": 2, "ts_ms": 1, "keyframe": False}
    )
    assert source.last_key == last
