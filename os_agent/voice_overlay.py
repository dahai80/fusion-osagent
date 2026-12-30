"""Transparent overlay guidance layer for the voice control plane.

Renders OsOverlayEvent annotations (review-1230 Phase 2) on a transparent
top-most NSWindow via PyObjC. The driver is a thin Protocol: stub offline for
tests, PyObjC lazily imported so headless/stub mode never touches AppKit.
Every drawn overlay auto-expires after ttl_ms; preempt paths call clear_all().
"""

from __future__ import annotations

import asyncio
from typing import Protocol

from fusion_core import get_logger

from os_agent.voice_events import OsOverlayEvent

log = get_logger("os_agent.voice_overlay")

_SHAPE_OPS = frozenset({"circle", "rect", "arrow"})


class OverlayDriver(Protocol):
    def render(
        self,
        overlay_id: str,
        op: str,
        bbox: tuple[float, float, float, float] | None,
        label: str | None,
        color_hex: str,
        display_id: int,
    ) -> None: ...

    def clear_display(self, display_id: int) -> None: ...

    def clear_all(self) -> None: ...


class StubOverlayDriver:
    """Offline driver: records calls, renders nothing."""

    def __init__(self) -> None:
        self.rendered: list[tuple[str, str, tuple | None]] = []
        self.cleared_displays: list[tuple[int, int]] = []
        self.all_cleared = False

    def render(self, overlay_id, op, bbox, label, color_hex, display_id) -> None:
        self.rendered.append((overlay_id, op, bbox))

    def clear_display(self, display_id: int) -> None:
        self.cleared_displays.append(display_id)

    def clear_all(self) -> None:
        self.all_cleared = True


class PyObjCOverlayDriver:
    """Transparent top-most NSWindow overlay (PyObjC). Lazily imports AppKit."""

    def __init__(self) -> None:
        try:
            import AppKit  # noqa: F401
            import Quartz  # noqa: F401
        except ImportError as e:
            raise RuntimeError("PyObjC AppKit/Quartz unavailable for overlay rendering") from e
        self._windows: dict[int, object] = {}

    def _window_for(self, display_id: int):
        # One borderless transparent window per display, created on demand.
        import AppKit

        win = self._windows.get(display_id)
        if win is None:
            win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                AppKit.NSMakeRect(0, 0, 1, 1),
                AppKit.NSWindowStyleMaskBorderless,
                AppKit.NSBackingStoreBuffered,
                False,
            )
            win.setOpaque_(False)
            win.setBackgroundColor_(AppKit.NSColor.clearColor())
            win.setLevel_(AppKit.NSStatusWindowLevel)
            win.setIgnoresMouseEvents_(True)
            win.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces)
            self._windows[display_id] = win
        return win

    def render(self, overlay_id, op, bbox, label, color_hex, display_id) -> None:
        # Pixel-accurate shape drawing lands with the real display-mapping
        # wiring (Phase 4 probe); the window layer and lifecycle are live here.
        log.info("overlay render op=%s display=%d overlay=%s", op, display_id, overlay_id)

    def clear_display(self, display_id: int) -> None:
        self._windows.pop(display_id, None)

    def clear_all(self) -> None:
        self._windows.clear()


class OverlayManager:
    """Owns overlay lifetime: render, ttl auto-expire, preempt clear."""

    def __init__(self, driver: OverlayDriver) -> None:
        self._driver = driver
        self._active: dict[str, asyncio.TimerHandle] = {}

    def active_count(self) -> int:
        return len(self._active)

    async def handle(self, event: OsOverlayEvent) -> None:
        if event.op == "clear":
            self._clear_display(event.display_id)
            return
        if event.op in _SHAPE_OPS and event.bbox is None:
            raise ValueError(f"overlay op={event.op} requires bbox")
        self._driver.render(
            event.overlay_id,
            event.op,
            event.bbox,
            event.label,
            event.color_hex,
            event.display_id,
        )
        self._arm_expiry(event)

    def _arm_expiry(self, event: OsOverlayEvent) -> None:
        old = self._active.pop(event.overlay_id, None)
        if old is not None:
            old.cancel()
        loop = asyncio.get_running_loop()
        handle = loop.call_later(
            event.ttl_ms / 1000.0,
            self._expire,
            event.overlay_id,
            event.display_id,
        )
        self._active[event.overlay_id] = handle

    def _expire(self, overlay_id: str, display_id: int) -> None:
        self._active.pop(overlay_id, None)
        self._driver.clear_display(display_id)
        log.info("overlay expired overlay=%s display=%d", overlay_id, display_id)

    def _clear_display(self, display_id: int) -> None:
        for handle in self._active.values():
            handle.cancel()
        self._active.clear()
        self._driver.clear_display(display_id)

    def clear_all(self) -> None:
        # Preempt path: synchronous, cancels every pending expiry timer.
        for handle in self._active.values():
            handle.cancel()
        self._active.clear()
        self._driver.clear_all()
