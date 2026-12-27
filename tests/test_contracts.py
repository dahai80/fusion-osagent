from __future__ import annotations

import json

import pytest

from os_agent.adapters.base import Screenshot
from os_agent.api import DesktopAgent
from os_agent.config import OsaConfig
from os_agent.contracts import (
    ContractError,
    CoordinateSpace,
    Observation,
    Postcondition,
    Target,
    Tier,
)


def shot() -> Screenshot:
    return Screenshot(
        png_b64="aW1hZ2U=",
        width=800,
        height=600,
        scale_factor=2.0,
        node_tree='{"role":"AXWindow","children":[]}',
        meta={"owner_id": "agent-1", "app_id": "app-1", "window_id": "window-1"},
    )


def test_snapshot_defaults_are_bounded_by_tier():
    assert Observation.from_screenshot(shot(), "executor", Tier.L1, now=100.0).expires_at == 115.0
    assert Observation.from_screenshot(shot(), "executor", Tier.L2, now=100.0).expires_at == 115.0
    assert Observation.from_screenshot(shot(), "executor", Tier.L3, now=100.0).expires_at == 105.0


def test_observation_serializes_version_and_rejects_empty_capture():
    observation = Observation.from_screenshot(shot(), "executor", Tier.L2, now=100.0, generation=3)
    payload = json.loads(observation.to_json())
    assert payload["schema_version"] == "1.0"
    assert payload["coordinate_space"] == {
        "kind": "logical_points",
        "width": 400.0,
        "height": 300.0,
        "scale_factor": 2.0,
    }
    assert payload["generation"] == 3
    assert observation.snapshot_id
    with pytest.raises(ContractError, match="screenshot"):
        Observation.from_screenshot(
            Screenshot(png_b64=None, width=None, height=None, node_tree=None), "executor", Tier.L2, now=100.0
        )


def test_target_invalidates_when_navigation_or_geometry_generation_changes():
    observation = Observation.from_screenshot(shot(), "executor", Tier.L2, now=100.0, generation=7)
    target = Target.from_locator(observation, "element-1", x=20.0, y=30.0, semantic_fingerprint="submit")
    target.assert_current(observation, now=101.0)
    moved = Observation.from_screenshot(shot(), "executor", Tier.L2, now=101.0, generation=8)
    with pytest.raises(ContractError, match="ERR_GENERATION_CHANGED"):
        target.assert_current(moved, now=102.0)
    with pytest.raises(ContractError, match="ERR_STALE_SNAPSHOT"):
        target.assert_current(observation, now=116.0)


def test_target_rejects_coordinate_space_drift():
    observation = Observation.from_screenshot(shot(), "executor", Tier.L2, now=100.0)
    target = Target.from_locator(observation, "element-1", x=20.0, y=30.0)
    resized = Screenshot(**{**shot().__dict__, "width": 1000, "height": 600})
    with pytest.raises(ContractError, match="ERR_COORDINATE_SPACE"):
        target.assert_current(Observation.from_screenshot(resized, "executor", Tier.L2, now=101.0), now=101.0)


def test_contract_values_are_immutable_and_postconditions_are_typed():
    observation = Observation.from_screenshot(shot(), "executor", Tier.L2, now=100.0)
    with pytest.raises((AttributeError, TypeError)):
        observation.snapshot_id = "forged"
    condition = Postcondition(kind="ax_equals", path="dialog.title", expected="Saved")
    assert condition.to_dict() == {"kind": "ax_equals", "path": "dialog.title", "expected": "Saved", "timeout_s": 5.0}


async def test_desktop_agent_observe_uses_versioned_contract_without_breaking_screenshot():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    observation = await agent.observe()
    assert observation.schema_version == "1.0"
    assert observation.driver_id == "stub-executor"
    assert observation.tier is Tier.L2
    assert observation.coordinate_space.kind == "logical_points"
    assert observation.observed_at > 0
    assert await agent.screenshot()
    await agent.close()


def test_config_snapshot_ttls_are_env_driven(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OSA_SNAPSHOT_TTL_L1_L2", "12")
    monkeypatch.setenv("OSA_SNAPSHOT_TTL_L3", "4")
    cfg = OsaConfig(stub_mode=True)
    assert cfg.snapshot_ttl_l1_l2 == 12.0
    assert cfg.snapshot_ttl_l3 == 4.0
    monkeypatch.setattr("os_agent.contracts.time.time", lambda: 100.0)
    observation = Observation.from_screenshot(shot(), "executor", Tier.L3, cfg=cfg)
    assert observation.expires_at == 104.0
    with pytest.raises(ContractError, match="coordinate"):
        CoordinateSpace(kind="pixels", width=1, height=1, scale_factor=1)
