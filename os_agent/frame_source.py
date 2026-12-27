from __future__ import annotations

import threading

from fusion_core import get_logger

from os_agent.frame_bus import FrameBus

log = get_logger("os_agent.frame_source")

# Bridge between the executor SCK continuous stream (fusion-executor#93,
# in-process FrameStream) and the fusion-shm video plane (FrameBus). The
# stream only runs while subscribed: start() installs the bridge callback,
# stop() releases the capture. Screen Recording TCC or missing macOS stack
# degrades to running=False — the bus stays up, callers keep the legacy
# screenshot path. Callbacks arrive on the capture delegate thread; FrameBus
# publish is thread-safe (ring-internal CAS), last_key is a simple attribute.


def _make_stream(**kwargs):
    from fusion_executor.frame_stream import FrameStream

    return FrameStream(**kwargs)


class FrameBusSource:
    def __init__(self, bus: FrameBus, min_interval_ms: int = 100) -> None:
        self._bus = bus
        self._min_interval_ms = min_interval_ms
        self._stream = None
        self._lock = threading.Lock()
        self.running = False
        self.last_key: tuple[int, int] | None = None

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            try:
                self._stream = _make_stream(min_interval_ms=self._min_interval_ms)
                self._stream.start(self._on_frame)
                self.running = True
                log.info("frame source started min_interval_ms=%d", self._min_interval_ms)
            except Exception as e:
                self._stream = None
                self.running = False
                log.error("frame source start failed, staying on legacy path: %s", e)

    def stop(self) -> None:
        with self._lock:
            if self._stream is None:
                return
            try:
                self._stream.stop()
            except Exception as e:
                log.warning("frame source stop error: %s", e)
            self._stream = None
            self.running = False
            log.info("frame source stopped")

    def _on_frame(self, payload: dict) -> None:
        bgra = payload.get("frame_bgra")
        if not bgra:
            return
        try:
            self.last_key = self._bus.publish_frame(
                bgra,
                width=int(payload["width"]),
                height=int(payload["height"]),
                seq=int(payload["seq"]),
                ts_ms=int(payload["ts_ms"]),
                keyframe=bool(payload.get("keyframe", False)),
                changed_pct=float(payload.get("changed_pct", 0.0)),
            )
        except (KeyError, TypeError, ValueError) as e:
            log.info("frame payload skipped: %s", e)
