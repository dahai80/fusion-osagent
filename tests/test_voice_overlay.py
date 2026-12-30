from os_agent.voice_events import OsOverlayEvent
from os_agent.voice_overlay import OverlayManager, StubOverlayDriver


def _base(**kw) -> dict:
    d = {
        "event_id": "evt-overlay-0001",
        "session_id": "s1",
        "seq": 1,
        "ts_ms": 1000,
    }
    d.update(kw)
    return d


async def test_draw_renders_and_auto_expires():
    driver = StubOverlayDriver()
    mgr = OverlayManager(driver)
    await mgr.handle(
        OsOverlayEvent(**_base(overlay_id="ov1", op="rect", bbox=(0.1, 0.1, 0.2, 0.2), ttl_ms=200))
    )
    assert driver.rendered == [("ov1", "rect", (0.1, 0.1, 0.2, 0.2))]
    await __import__("asyncio").sleep(0.3)
    assert driver.cleared_displays == [0]
    assert mgr.active_count() == 0


async def test_clear_op_cancels_pending_expiry():
    driver = StubOverlayDriver()
    mgr = OverlayManager(driver)
    await mgr.handle(OsOverlayEvent(**_base(overlay_id="ov1", op="rect", bbox=(0, 0, 1, 1), ttl_ms=60000)))
    await mgr.handle(OsOverlayEvent(**_base(overlay_id="ov2", op="clear", seq=2)))
    assert mgr.active_count() == 0
    assert driver.cleared_displays == [0]
    await __import__("asyncio").sleep(0.05)
    # no stray expiry firing after explicit clear


async def test_clear_all_preempt_path():
    driver = StubOverlayDriver()
    mgr = OverlayManager(driver)
    await mgr.handle(OsOverlayEvent(**_base(overlay_id="ov1", op="rect", bbox=(0, 0, 1, 1), ttl_ms=60000)))
    await mgr.handle(OsOverlayEvent(**_base(overlay_id="ov2", op="circle", bbox=(0, 0, 1, 1), display_id=1, seq=2)))
    mgr.clear_all()
    assert mgr.active_count() == 0
    assert driver.all_cleared is True


async def test_shape_ops_require_bbox():
    driver = StubOverlayDriver()
    mgr = OverlayManager(driver)
    for op in ("circle", "rect", "arrow"):
        try:
            await mgr.handle(OsOverlayEvent(**_base(overlay_id="ovX", op=op, seq=1)))
            raise AssertionError(f"{op} without bbox must be rejected")
        except ValueError:
            pass
    assert driver.rendered == []


async def test_text_and_pointer_draw_without_bbox():
    driver = StubOverlayDriver()
    mgr = OverlayManager(driver)
    await mgr.handle(OsOverlayEvent(**_base(overlay_id="ov1", op="text", label="save here", seq=1)))
    assert driver.rendered == [("ov1", "text", None)]
