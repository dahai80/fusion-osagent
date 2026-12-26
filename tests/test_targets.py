from __future__ import annotations

import json
from dataclasses import replace

import pytest

from os_agent.adapters.base import Screenshot
from os_agent.api import DesktopAgent
from os_agent.config import OsaConfig
from os_agent.contracts import ActStatus, Observation, Tier
from os_agent.perception import Perception
from os_agent.targets import StaleTargetError, TargetRegistry


def screenshot(
    *,
    label: str = "OK",
    frame: list[float] | None = None,
    width: int = 800,
    height: int = 600,
    scale_factor: float = 2.0,
    image: str = "aW1hZ2U=",
) -> Screenshot:
    node = {
        "role": "AXButton",
        "label": label,
        "identifier": "submit-button",
        "frame": frame or [40, 60, 80, 40],
    }
    tree = {"role": "AXWindow", "frame": [0, 0, width, height], "children": [node]}
    return Screenshot(
        png_b64=image,
        width=width,
        height=height,
        scale_factor=scale_factor,
        node_tree=json.dumps(tree),
        meta={"owner_id": "agent-1", "app_id": "app-1", "window_id": "window-1"},
    )


def observation(shot: Screenshot, *, generation: int = 3) -> Observation:
    return Observation.from_screenshot(shot, "executor", Tier.L2, now=100.0, generation=generation)


def target_for(shot: Screenshot):
    current = observation(shot)
    perception_shot = current.screenshot
    from os_agent.perception import Perception

    perception = object.__new__(Perception)
    perception.cfg = OsaConfig(stub_mode=True)
    locator, _ = perception._find_in_ax(perception_shot, "OK")
    assert locator is not None
    return TargetRegistry().issue(current, locator, now=100.0)


def test_execute_accepts_valid_fresh_target_with_new_snapshot():
    first = target_for(screenshot())
    fresh = observation(screenshot())
    assert fresh.snapshot_id != first.snapshot_id
    TargetRegistry().validate(first, fresh, now=101.0)


def test_execute_rejects_geometry_drift():
    target = target_for(screenshot())
    fresh = observation(screenshot(frame=[42, 60, 80, 40]))
    with pytest.raises(StaleTargetError, match="ERR_FINGERPRINT_DRIFT"):
        TargetRegistry().validate(target, fresh, now=101.0)


def test_window_geometry_change_invalidates_generation():
    perception = Perception(OsaConfig(stub_mode=True), None, None)
    first = perception.observation_for(screenshot())
    moved = screenshot()
    tree = json.loads(moved.node_tree)
    tree["frame"] = [100, 0, 800, 600]
    moved.node_tree = json.dumps(tree)
    fresh = perception.observation_for(moved)
    assert fresh.generation == first.generation + 1


def test_execute_rejects_coordinate_space_change():
    target = target_for(screenshot())
    fresh = observation(screenshot(width=1000))
    with pytest.raises(StaleTargetError, match="ERR_COORDINATE_SPACE"):
        TargetRegistry().validate(target, fresh, now=101.0)


def test_execute_rejects_expired_snapshot_and_changed_generation():
    target = target_for(screenshot())
    with pytest.raises(StaleTargetError, match="ERR_STALE_SNAPSHOT"):
        TargetRegistry().validate(target, observation(screenshot()), now=116.0)
    with pytest.raises(StaleTargetError, match="ERR_GENERATION_CHANGED"):
        TargetRegistry().validate(target, observation(screenshot(), generation=4), now=101.0)


def test_execute_rejects_ax_label_change():
    target = target_for(screenshot())
    with pytest.raises(StaleTargetError, match="ERR_FINGERPRINT_DRIFT"):
        TargetRegistry().validate(target, observation(screenshot(label="Delete")), now=101.0)


@pytest.mark.parametrize(
    ("changed", "error"),
    [
        (screenshot(frame=[0, 0, 80, 40]), "ERR_FINGERPRINT_DRIFT"),
        (screenshot(width=1200, height=800), "ERR_COORDINATE_SPACE"),
    ],
)
def test_click_target_rejects_moved_window_and_resized_screenshot(changed, error):
    target = target_for(screenshot())
    with pytest.raises(StaleTargetError, match=error):
        TargetRegistry().validate(target, observation(changed), now=101.0)


def test_visual_target_rejects_changed_l3_pixels():
    shot = screenshot()
    shot.node_tree = None
    current = Observation.from_screenshot(shot, "executor", Tier.L3, now=100.0, generation=3)
    from os_agent.adapters.base import Locator

    locator = Locator(kind="visual", x=80, y=80, visual_query="OK")
    target = TargetRegistry().issue(current, locator, now=100.0)
    TargetRegistry().validate(
        target, Observation.from_screenshot(shot, "executor", Tier.L3, now=100.0, generation=3), now=101.0
    )
    changed = screenshot(image="Y2hhbmdlZA==")
    changed.node_tree = None
    fresh = Observation.from_screenshot(changed, "executor", Tier.L3, now=100.0, generation=3)
    with pytest.raises(StaleTargetError, match="ERR_FINGERPRINT_DRIFT"):
        TargetRegistry().validate(target, fresh, now=101.0)


async def test_click_by_rechecks_target_before_dispatch():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    calls = 0

    async def changing_capture(prefer_ax=True, task_id=""):
        nonlocal calls
        calls += 1
        if calls == 1:
            return screenshot()
        return screenshot(frame=[100, 60, 80, 40])

    agent.perception.capture = changing_capture
    result = await agent.click_by("OK")
    assert result.ok is False
    assert result.error is not None and "ERR_FINGERPRINT_DRIFT" in result.error
    assert result.meta["status"] == ActStatus.STALE_TARGET.value
    assert [call["kind"] for call in agent.executor.calls].count("click") == 0
    await agent.close()


async def test_click_target_returns_typed_stale_result_without_dispatch():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    original = await agent.observe()
    located = await agent.perception.locate("OK", original.screenshot)
    target = agent.targets.issue(original, located.locator)
    changed = replace(original, generation=original.generation + 1)

    async def changed_observe(task_id=""):
        return changed

    agent.observe = changed_observe
    result = await agent.click_target(target)
    assert result.status is ActStatus.STALE_TARGET
    assert result.retryable is False
    assert result.error_code == "ERR_GENERATION_CHANGED"
    assert result.next_observation is changed
    assert [call["kind"] for call in agent.executor.calls].count("click") == 0
    await agent.close()


async def test_click_target_dispatches_only_after_fresh_validation():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    original = await agent.observe()
    located = await agent.perception.locate("OK", original.screenshot)
    target = agent.targets.issue(original, located.locator)
    result = await agent.click_target(target)
    assert result.status is ActStatus.SUCCEEDED
    assert result.next_observation is not None
    assert result.observed_effect["element_token"] == target.element_token
    assert [call["kind"] for call in agent.executor.calls].count("click") == 1
    await agent.close()
