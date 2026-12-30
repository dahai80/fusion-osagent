from __future__ import annotations

import struct
import time

from fusion_core import get_logger

log = get_logger("os_agent.frame_bus")

# Video-plane publisher/consumer over the fusion-shm anonymous slot arena
# (gateway#953, accepted; binding `fusion_shm_py` ships with the monorepo venv).
# One slot = a 40-byte FrameHeader followed by the raw BGRA payload from the
# executor SCK stream (fusion-executor#93, 1x logical points). The epoch comes
# from the local EpochGate so an epoch bump (STEER/HARD_ABORT) invalidates every
# in-flight frame at the ring level — stale readers get LeaseExpired and drop
# the stale frame instead of grounding on a pre-steer desktop.
# Transport is an optimization: if the binding or the ring is unavailable the
# bus degrades to disabled mode (publish/read are no-ops) and callers keep the
# legacy UDS/base64 path.

MAGIC = b"FB01"
HEADER_FMT = "<4sHBBIIQQII"
HEADER_LEN = struct.calcsize(HEADER_FMT)
# worker 31 is reserved for the gateway remote encoder (osagent-optim-1226.md 4.1)
OSA_WORKER_ID = 2


def _load_binding():
    try:
        import fusion_shm_py

        return fusion_shm_py
    except ImportError as e:
        log.info("fusion_shm_py binding unavailable, frame bus disabled: %s", e)
        return None


class FrameBus:
    def __init__(self, slots: int, stride: int, binding=None) -> None:
        self.stride = stride
        self._epoch = 0
        self._ring = None
        self._latest_meta: dict | None = None
        self._binding = binding if binding is not None else _load_binding()
        if not self._binding:
            self.available = False
            return
        try:
            self._ring = self._binding.ShmRing.create(slots, stride)
            self.available = True
            log.info("frame bus ring created slots=%d stride=%d", slots, stride)
        except Exception as e:
            self.available = False
            self._binding = None
            log.warning("frame bus ring creation failed, disabled: %s", e)

    def advance_epoch(self, epoch: int) -> None:
        if epoch <= self._epoch:
            return
        self._epoch = epoch
        if self._ring is not None:
            self._ring.advance_epoch(epoch)
            log.info("frame bus epoch advanced to %d", epoch)

    def ring_epoch(self) -> int:
        if self._ring is None:
            return self._epoch
        return int(self._ring.epoch())

    def attach_epoch_gate(self, gate) -> None:
        gate.on_change(lambda epoch, _state: self.advance_epoch(epoch))

    def publish_frame(
        self,
        bgra: bytes,
        width: int,
        height: int,
        seq: int,
        ts_ms: int,
        keyframe: bool,
        changed_pct: float,
    ) -> tuple[int, int] | None:
        if not self.available:
            return None
        payload_len = HEADER_LEN + len(bgra)
        if payload_len > self.stride:
            log.warning("publish dropped: frame %dB + header exceeds stride %d (seq=%d)", len(bgra), self.stride, seq)
            return None
        header = struct.pack(
            HEADER_FMT,
            MAGIC,
            1,
            1 if keyframe else 0,
            0,
            width,
            height,
            seq,
            ts_ms,
            self._epoch,
            int(round(changed_pct * 100)),
        )
        try:
            key = self._ring.publish(header + bgra, self._epoch, int(time.time() * 1000), 3000)
        except Exception as e:
            # A busy ring is backpressure, not corruption: drop the frame, the
            # SCK stream keeps producing and a keyframe follows within 2s.
            log.info("publish dropped (ring busy/error): %s", e)
            return None
        # Correction binding (review-1230 Phase 2): record the latest
        # successfully published frame so a physical preempt can freeze the
        # evidence a vla.correction_captured sample needs.
        import hashlib

        self._latest_meta = {
            "ring_name": "osagent_frame_bus",
            "slot_index": int(key[0]),
            "write_seq": int(key[1]),
            "seq": seq,
            "ts_ms": ts_ms,
            "sha256_hex": hashlib.sha256(bgra).hexdigest(),
        }
        return key

    def latest_frame_meta(self) -> dict | None:
        return self._latest_meta

    def read_frame(self, key: tuple[int, int]) -> dict | None:
        if not self.available:
            return None
        try:
            with self._ring.acquire(key, OSA_WORKER_ID) as lease:
                raw = lease.read()
        except Exception as e:
            log.info("read dropped (lease expired/bad key %s): %s", key, e)
            return None
        # The ring enforces epoch on the writer side (reuse priority, publish
        # refusal below active); a reader that still holds an old key must be
        # fenced here: a frame stamped below the active epoch is pre-steer
        # desktop state and must never ground a decision.
        magic, version, keyframe, _res, width, height, seq, ts_ms, epoch, changed_x100 = struct.unpack(
            HEADER_FMT, raw[:HEADER_LEN]
        )
        if epoch < self._epoch:
            log.info("read dropped: frame epoch %d below active %d", epoch, self._epoch)
            return None
        if magic != MAGIC or version != 1:
            log.warning("read dropped: foreign slot header magic=%r version=%d", magic, version)
            return None
        return {
            "bgra": raw[HEADER_LEN:],
            "width": width,
            "height": height,
            "seq": seq,
            "ts_ms": ts_ms,
            "epoch": epoch,
            "keyframe": bool(keyframe),
            "changed_pct": changed_x100 / 100.0,
        }


def bus_from_config(cfg) -> FrameBus:
    if not cfg.frame_bus_enabled:
        log.info("frame bus disabled by config (OSA_FRAME_BUS)")
        return FrameBus(slots=1, stride=1, binding=False)
    return FrameBus(slots=cfg.frame_bus_slots, stride=cfg.frame_bus_stride)
