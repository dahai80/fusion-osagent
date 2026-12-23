from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from fusion_core import get_logger

from os_agent import ax_tree
from os_agent.adapters.base import Locator
from os_agent.config import pixels_to_points
from os_agent.contracts import ContractError, Observation, Target, Tier

log = get_logger("os_agent.targets")


class StaleTargetError(ContractError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


class TargetRegistry:
    def issue(self, observation: Observation, locator: Locator, now: float | None = None) -> Target:
        observation.assert_current(now)
        x, y = locator.as_point()
        if locator.kind == "ax":
            node = self._find_original(observation, locator)
            if node is None:
                raise StaleTargetError("ERR_FINGERPRINT_DRIFT", "located AX element is absent from its observation")
            semantic = self._semantic(node)
            geometry = self._geometry(node, observation)
        else:
            semantic = self._semantic_locator(locator)
            geometry = self._geometry_point(locator)
            if locator.kind == "visual" and observation.tier is Tier.L3:
                geometry = self._digest(observation.screenshot.png_b64 or "")
        token = self._token(observation.driver_id, semantic, geometry)
        target = Target.from_locator(
            observation,
            token,
            locator=locator,
            semantic_fingerprint=semantic,
            geometry_fingerprint=geometry,
        )
        log.info(
            "target issued kind=%s snapshot=%s token=%s point=(%s,%s)",
            locator.kind,
            observation.snapshot_id,
            token,
            x,
            y,
        )
        return target

    def validate(self, target: Target, fresh: Observation, now: float | None = None) -> None:
        current = time.time() if now is None else now
        if current >= target.expires_at:
            raise StaleTargetError("ERR_STALE_SNAPSHOT", "target expired; observe and locate again")
        fresh.assert_current(current)
        if fresh.coordinate_space != target.coordinate_space:
            raise StaleTargetError("ERR_COORDINATE_SPACE", "screenshot dimensions or scale changed")
        if fresh.generation != target.generation:
            raise StaleTargetError("ERR_GENERATION_CHANGED", "application, window or navigation generation changed")
        if target.driver_id and fresh.driver_id != target.driver_id:
            raise StaleTargetError("ERR_FINGERPRINT_DRIFT", "target belongs to another driver")
        if not target.locator_fallbacks:
            raise StaleTargetError("ERR_FINGERPRINT_DRIFT", "target has no executable locator")
        locator = target.locator_fallbacks[0]
        if locator.kind == "visual" and fresh.tier is Tier.L3:
            proof = self._digest(fresh.screenshot.png_b64 or "")
            if proof != target.geometry_fingerprint:
                raise StaleTargetError("ERR_FINGERPRINT_DRIFT", "visual target pixels changed; locate again")
            log.info(
                "visual target pixels unchanged token=%s fresh_snapshot=%s", target.element_token, fresh.snapshot_id
            )
            return
        if locator.kind == "point" and target.snapshot_id == fresh.snapshot_id:
            if target.geometry_fingerprint != self._geometry_point(locator):
                raise StaleTargetError("ERR_FINGERPRINT_DRIFT", "point target geometry changed")
            log.info("point target bound to fresh snapshot token=%s", target.element_token)
            return
        if locator.kind != "ax":
            raise StaleTargetError("ERR_FINGERPRINT_DRIFT", "fresh semantic proof is unavailable for this locator")
        node = self._find_fresh(fresh, target, locator)
        if node is None:
            raise StaleTargetError("ERR_FINGERPRINT_DRIFT", "fresh AX element cannot be matched deterministically")
        semantic = self._semantic(node)
        geometry = self._geometry(node, fresh)
        if semantic != target.semantic_fingerprint or geometry != target.geometry_fingerprint:
            raise StaleTargetError("ERR_FINGERPRINT_DRIFT", "fresh semantic or geometry fingerprint changed")
        log.info("target validated token=%s fresh_snapshot=%s", target.element_token, fresh.snapshot_id)

    def _find_original(self, observation: Observation, locator: Locator) -> ax_tree.AxNode | None:
        candidates = self._ax_nodes(observation)
        if observation.driver_id.startswith("browser") and locator.ax_identifier == "browser-root":
            root = ax_tree.parse(observation.screenshot.node_tree)
            if root is None or root.identifier != "browser-root":
                return None
            return root
        exact = [node for node in candidates if self._locator_matches(node, locator)]
        if len(exact) == 1:
            return exact[0]
        semantic = self._semantic_locator(locator)
        candidates = [node for node in candidates if self._semantic(node) == semantic]
        if len(candidates) != 1:
            return None
        node = candidates[0]
        scale = observation.coordinate_space.scale_factor
        actual_center = pixels_to_points(*node.center_px(), scale)
        if actual_center != locator.as_point():
            return None
        return node

    def _find_fresh(self, observation: Observation, target: Target, locator: Locator) -> ax_tree.AxNode | None:
        candidates = self._ax_nodes(observation)
        identified = [node for node in candidates if self._semantic(node) == target.semantic_fingerprint]
        if locator.ax_identifier:
            identified = [node for node in identified if node.identifier == locator.ax_identifier]
        if len(identified) != 1:
            return None
        return identified[0]

    def _ax_nodes(self, observation: Observation) -> list[ax_tree.AxNode]:
        return ax_tree.walk(ax_tree.parse(observation.screenshot.node_tree))

    def _locator_matches(self, node: ax_tree.AxNode, locator: Locator) -> bool:
        if not node.has_frame:
            return False
        if locator.ax_identifier and node.identifier != locator.ax_identifier:
            return False
        if locator.ax_role and node.role != locator.ax_role.lower():
            return False
        if locator.ax_label and (node.label or node.title) != locator.ax_label:
            return False
        return True

    def _semantic(self, node: ax_tree.AxNode) -> str:
        return self._digest(
            {
                "role": node.role,
                "label": node.label,
                "title": node.title,
                "identifier": node.identifier or "",
            }
        )

    def _semantic_locator(self, locator: Locator) -> str:
        return self._digest(
            {
                "role": (locator.ax_role or "").lower(),
                "label": locator.ax_label or "",
                "title": "",
                "identifier": locator.ax_identifier or "",
            }
        )

    def _geometry(self, node: ax_tree.AxNode, observation: Observation) -> str:
        if observation.driver_id.startswith("browser") and node.identifier == "browser-root":
            space = observation.coordinate_space
            return self._digest([0.0, 0.0, space.width, space.height])
        if not node.has_frame:
            raise StaleTargetError("ERR_FINGERPRINT_DRIFT", "AX element has no usable frame")
        scale = observation.coordinate_space.scale_factor
        x, y, width, height = node.frame[:4]
        logical = [*pixels_to_points(x, y, scale), *pixels_to_points(width, height, scale)]
        return self._digest(logical)

    def _geometry_point(self, locator: Locator) -> str:
        return self._digest(list(locator.as_point()))

    def _digest(self, value: Any) -> str:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()

    def _token(self, driver_id: str, semantic: str, geometry: str) -> str:
        return self._digest({"driver": driver_id, "semantic": semantic, "geometry": geometry})
