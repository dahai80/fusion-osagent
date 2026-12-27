from __future__ import annotations

import hashlib
import hmac
import json
import math
import time
from dataclasses import dataclass
from typing import Any

from fusion_core import get_logger

from os_agent.config import OsaConfig
from os_agent.contracts import ActRequest, ActResult, ActStatus, SideEffect, Target, Tier

log = get_logger("os_agent.policy")


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("approval parameters must be deterministic JSON") from exc


def target_digest(target: Target) -> str:
    payload = {
        "element_token": target.element_token,
        "semantic_fingerprint": target.semantic_fingerprint,
        "geometry_fingerprint": target.geometry_fingerprint,
        "coordinate_space": {
            "width": target.coordinate_space.width,
            "height": target.coordinate_space.height,
            "scale_factor": target.coordinate_space.scale_factor,
            "kind": target.coordinate_space.kind,
        },
        "driver_id": target.driver_id,
        "generation": target.generation,
        "tier": target.tier.value,
    }
    return hashlib.sha256(_canonical(payload).encode()).hexdigest()


def parameter_digest(request: ActRequest) -> str:
    payload = {"text": request.text, "parameters": request.parameters}
    return hashlib.sha256(_canonical(payload).encode()).hexdigest()


@dataclass(frozen=True)
class ApprovalToken:
    task_id: str
    action_id: str
    idempotency_key: str
    verb: str
    target_digest: str
    parameter_digest: str
    expires_at: float
    signature: str
    schema_version: str = "1.0"

    @classmethod
    def issue(
        cls,
        request: ActRequest,
        target: Target,
        secret: str,
        *,
        expires_at: float | None = None,
        now: float | None = None,
        lifetime_s: float = 60.0,
    ) -> ApprovalToken:
        if not secret:
            raise ValueError("an approval secret is required")
        current = time.time() if now is None else now
        expiry = current + lifetime_s if expires_at is None else expires_at
        if not math.isfinite(expiry) or expiry <= current or expiry > request.deadline:
            raise ValueError("approval expiry must be within the request deadline")
        unsigned = cls(
            task_id=request.task_id,
            action_id=request.action_id,
            idempotency_key=request.idempotency_key,
            verb=request.verb,
            target_digest=target_digest(target),
            parameter_digest=parameter_digest(request),
            expires_at=expiry,
            signature="",
        )
        signature = hmac.new(secret.encode(), unsigned._payload().encode(), hashlib.sha256).hexdigest()
        log.info(
            "approval issued task=%s action=%s verb=%s expiry=%s",
            request.task_id,
            request.action_id,
            request.verb,
            expiry,
        )
        return cls(**{**unsigned.__dict__, "signature": signature})

    def _payload(self) -> str:
        return _canonical(
            {
                "schema_version": self.schema_version,
                "task_id": self.task_id,
                "action_id": self.action_id,
                "idempotency_key": self.idempotency_key,
                "verb": self.verb,
                "target_digest": self.target_digest,
                "parameter_digest": self.parameter_digest,
                "expires_at": self.expires_at,
            }
        )


class ActionPolicy:
    def __init__(self, cfg: OsaConfig) -> None:
        self.cfg = cfg

    def authorize(
        self,
        request: ActRequest,
        target: Target | None,
        approval: ApprovalToken | None,
        *,
        now: float | None = None,
    ) -> ActResult | None:
        side_effect = request.side_effect_class
        current = time.time() if now is None else now
        if current >= request.deadline:
            return self._reject(ActStatus.DENIED, "ERR_REQUEST_DEADLINE_EXCEEDED", request)
        if side_effect in (SideEffect.READ, SideEffect.REVERSIBLE):
            log.info("policy allowed action=%s side_effect=%s", request.action_id, side_effect.value)
            return None
        if side_effect is not SideEffect.EXTERNAL_COMMIT:
            return self._reject(ActStatus.DENIED, "ERR_SIDE_EFFECT_UNKNOWN", request)
        if request.verb not in self.cfg.external_commit_allowlist:
            return self._reject(ActStatus.DENIED, "ERR_ACTION_NOT_ALLOWLISTED", request)
        if target is None:
            return self._reject(ActStatus.DENIED, "ERR_COMMIT_TARGET_REQUIRED", request)
        if target.tier is Tier.L3:
            return self._reject(ActStatus.HANDOFF_REQUIRED, "ERR_L3_COMMIT_HANDOFF", request)
        if approval is None:
            return self._reject(ActStatus.NEEDS_APPROVAL, "ERR_APPROVAL_REQUIRED", request)
        if not self.cfg.approval_secret:
            return self._reject(ActStatus.DENIED, "ERR_APPROVAL_UNAVAILABLE", request)
        if not isinstance(approval, ApprovalToken) or approval.schema_version != "1.0":
            return self._reject(ActStatus.DENIED, "ERR_APPROVAL_INVALID", request)
        if not math.isfinite(approval.expires_at) or current >= approval.expires_at:
            return self._reject(ActStatus.DENIED, "ERR_APPROVAL_EXPIRED", request)
        if approval.expires_at > request.deadline:
            return self._reject(ActStatus.DENIED, "ERR_APPROVAL_INVALID", request)
        if not self._bound_to(approval, request, target):
            return self._reject(ActStatus.DENIED, "ERR_APPROVAL_MISMATCH", request)
        expected = hmac.new(self.cfg.approval_secret.encode(), approval._payload().encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(approval.signature, expected):
            return self._reject(ActStatus.DENIED, "ERR_APPROVAL_INVALID", request)
        log.info("policy approved commit action=%s verb=%s tier=%s", request.action_id, request.verb, target.tier)
        return None

    def _bound_to(self, approval: ApprovalToken, request: ActRequest, target: Target) -> bool:
        try:
            expected_parameters = parameter_digest(request)
        except ValueError as exc:
            log.warning("policy rejected non-deterministic parameters action=%s error=%s", request.action_id, exc)
            return False
        return hmac.compare_digest(
            approval._payload(),
            ApprovalToken(
                task_id=request.task_id,
                action_id=request.action_id,
                idempotency_key=request.idempotency_key,
                verb=request.verb,
                target_digest=target_digest(target),
                parameter_digest=expected_parameters,
                expires_at=approval.expires_at,
                signature="",
            )._payload(),
        )

    def _reject(self, status: ActStatus, code: str, request: ActRequest) -> ActResult:
        log.warning(
            "policy decision action=%s side_effect=%s status=%s code=%s",
            request.action_id,
            request.side_effect_class,
            status,
            code,
        )
        return ActResult(status=status, error_code=code)
