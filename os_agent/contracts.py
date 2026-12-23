from __future__ import annotations

import hashlib
import json
import math
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from fusion_core import get_logger

if TYPE_CHECKING:
    from os_agent.adapters.base import Locator, Screenshot
    from os_agent.config import OsaConfig

log = get_logger("os_agent.contracts")


class ContractError(ValueError):
    pass


class Tier(StrEnum):
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"


class SideEffect(StrEnum):
    READ = "READ"
    REVERSIBLE = "REVERSIBLE"
    EXTERNAL_COMMIT = "EXTERNAL_COMMIT"
    UNKNOWN = "UNKNOWN"


class ActStatus(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    DENIED = "DENIED"
    NEEDS_APPROVAL = "NEEDS_APPROVAL"
    STALE_TARGET = "STALE_TARGET"
    UNKNOWN_OUTCOME = "UNKNOWN_OUTCOME"
    HANDOFF_REQUIRED = "HANDOFF_REQUIRED"


@dataclass(frozen=True)
class CoordinateSpace:
    width: float
    height: float
    scale_factor: float
    kind: str = "logical_points"

    def __post_init__(self) -> None:
        if self.kind != "logical_points":
            raise ContractError("coordinate space must be logical_points")
        if not all(math.isfinite(value) and value > 0 for value in (self.width, self.height, self.scale_factor)):
            raise ContractError("coordinate space dimensions and scale must be positive and finite")


@dataclass(frozen=True)
class Observation:
    snapshot_id: str
    observed_at: float
    expires_at: float
    driver_id: str
    tier: Tier
    coordinate_space: CoordinateSpace
    generation: int
    screenshot: Screenshot
    schema_version: str = "1.0"
    owner_id: str = ""
    app_id: str = ""
    window_id: str = ""
    page_id: str = ""
    elements: tuple[dict[str, Any], ...] = ()
    sensitive_regions: tuple[dict[str, Any], ...] = ()

    def __post_init__(self) -> None:
        if self.schema_version != "1.0":
            raise ContractError("unsupported observation schema_version")
        if not self.snapshot_id or not self.driver_id:
            raise ContractError("snapshot_id and driver_id are required")
        if not all(math.isfinite(value) for value in (self.observed_at, self.expires_at)):
            raise ContractError("observation timestamps must be finite")
        if self.expires_at <= self.observed_at:
            raise ContractError("observation expiry must follow observed_at")
        if self.generation < 0:
            raise ContractError("generation cannot be negative")

    @classmethod
    def from_screenshot(
        cls,
        shot: Screenshot,
        driver_id: str,
        tier: Tier,
        now: float | None = None,
        ttl: float | None = None,
        generation: int = 0,
        cfg: OsaConfig | None = None,
    ) -> Observation:
        from os_agent.config import OsaConfig

        if shot.png_b64 is None and not shot.node_tree:
            raise ContractError("observation requires a screenshot or AX tree")
        if not shot.width or not shot.height:
            raise ContractError("observation requires screenshot dimensions")
        observed_at = time.time() if now is None else now
        settings = cfg or OsaConfig()
        lifetime = (
            (settings.snapshot_ttl_l3 if tier is Tier.L3 else settings.snapshot_ttl_l1_l2) if ttl is None else ttl
        )
        if not math.isfinite(lifetime) or lifetime <= 0:
            raise ContractError("observation ttl must be positive and finite")
        scale = shot.scale_factor or settings.scale_factor
        meta = shot.meta
        content = hashlib.sha256()
        content.update((shot.png_b64 or "").encode())
        content.update((shot.node_tree or "").encode())
        digest = content.hexdigest()
        snapshot_id = f"{driver_id}:{generation}:{observed_at:.6f}:{digest[:16]}:{uuid.uuid4().hex[:8]}"
        log.debug("observation created driver=%s tier=%s generation=%d ttl=%s", driver_id, tier, generation, lifetime)
        return cls(
            snapshot_id=snapshot_id,
            observed_at=observed_at,
            expires_at=observed_at + lifetime,
            driver_id=driver_id,
            tier=tier,
            generation=generation,
            coordinate_space=CoordinateSpace(width=shot.width / scale, height=shot.height / scale, scale_factor=scale),
            screenshot=shot,
            owner_id=str(meta.get("owner_id", "")),
            app_id=str(meta.get("app_id", "")),
            window_id=str(meta.get("window_id", "")),
            page_id=str(meta.get("page_id", "")),
            elements=tuple(meta.get("elements", ())),
            sensitive_regions=tuple(meta.get("sensitive_regions", ())),
        )

    def assert_current(self, now: float | None = None) -> None:
        current = time.time() if now is None else now
        if current >= self.expires_at:
            raise ContractError("ERR_STALE_SNAPSHOT: observation expired; observe again")

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload.pop("screenshot")
        payload["tier"] = self.tier.value
        payload["ax_ref"] = self.screenshot.node_tree
        payload["screenshot_ref"] = self.screenshot.png_b64
        payload["elements"] = list(self.elements)
        payload["sensitive_regions"] = list(self.sensitive_regions)
        return payload

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)


@dataclass(frozen=True)
class Target:
    snapshot_id: str
    element_token: str
    semantic_fingerprint: str
    geometry_fingerprint: str
    coordinate_space: CoordinateSpace
    generation: int
    observed_at: float
    expires_at: float
    locator_fallbacks: tuple[Locator, ...] = ()
    driver_id: str = ""
    tier: Tier = Tier.L2

    def __post_init__(self) -> None:
        if not self.snapshot_id or not self.element_token:
            raise ContractError("target snapshot_id and element_token are required")

    @classmethod
    def from_locator(
        cls,
        observation: Observation,
        element_token: str,
        locator: Locator | None = None,
        x: float | None = None,
        y: float | None = None,
        semantic_fingerprint: str = "",
        geometry_fingerprint: str = "",
    ) -> Target:
        from os_agent.adapters.base import Locator

        actual = locator or Locator(kind="point", x=x, y=y)
        px, py = actual.as_point()
        geometry = geometry_fingerprint or json.dumps([px, py], separators=(",", ":"))
        semantic = semantic_fingerprint or actual.ax_label or actual.visual_query or actual.kind
        return cls(
            snapshot_id=observation.snapshot_id,
            element_token=element_token,
            semantic_fingerprint=semantic,
            geometry_fingerprint=geometry,
            coordinate_space=observation.coordinate_space,
            generation=observation.generation,
            observed_at=observation.observed_at,
            expires_at=observation.expires_at,
            locator_fallbacks=(actual,),
            driver_id=observation.driver_id,
            tier=observation.tier,
        )

    def assert_current(self, observation: Observation, now: float | None = None) -> None:
        current = time.time() if now is None else now
        if current >= self.expires_at:
            raise ContractError("ERR_STALE_SNAPSHOT: target expired; observe again")
        if observation.coordinate_space != self.coordinate_space:
            raise ContractError("ERR_COORDINATE_SPACE: coordinate space changed; observe again")
        if observation.generation != self.generation or observation.snapshot_id != self.snapshot_id:
            raise ContractError("ERR_GENERATION_CHANGED: target generation changed; observe again")


@dataclass(frozen=True)
class Postcondition:
    kind: str
    expected: Any
    path: str = ""
    timeout_s: float = 5.0

    def __post_init__(self) -> None:
        allowed = {"url_equals", "document_equals", "ax_equals", "ax_exists", "visual_contains", "pixel_changed"}
        if self.kind not in allowed:
            raise ContractError(f"unsupported postcondition kind: {self.kind}")
        if not math.isfinite(self.timeout_s) or self.timeout_s <= 0:
            raise ContractError("postcondition timeout must be positive and finite")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ActRequest:
    task_id: str
    action_id: str
    idempotency_key: str
    verb: str
    deadline: float
    target: Target | None = None
    text: str | None = None
    parameters: dict[str, Any] = field(default_factory=dict)
    side_effect_class: SideEffect = SideEffect.UNKNOWN
    approval_token: str | None = None
    preconditions: tuple[Postcondition, ...] = ()
    postconditions: tuple[Postcondition, ...] = ()
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0":
            raise ContractError("unsupported act request schema_version")
        if not all((self.task_id, self.action_id, self.idempotency_key, self.verb)):
            raise ContractError("task_id, action_id, idempotency_key and verb are required")
        if not math.isfinite(self.deadline) or self.deadline <= time.time():
            raise ContractError("act request deadline must be in the future")


@dataclass(frozen=True)
class ActResult:
    status: ActStatus
    retryable: bool = False
    error_code: str | None = None
    observed_effect: dict[str, Any] = field(default_factory=dict)
    postcondition_results: tuple[dict[str, Any], ...] = ()
    evidence_ref: str | None = None
    next_observation: Observation | None = None

    def __post_init__(self) -> None:
        if self.status is ActStatus.UNKNOWN_OUTCOME and self.retryable:
            raise ContractError("UNKNOWN_OUTCOME must not be blindly retryable")
        if self.status is ActStatus.SUCCEEDED and self.error_code:
            raise ContractError("successful action cannot have error_code")
