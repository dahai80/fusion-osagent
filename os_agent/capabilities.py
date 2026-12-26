from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fusion_core import get_logger

log = get_logger("os_agent.capabilities")

CAPABILITY_FIELDS = (
    "background_read",
    "background_write",
    "requires_focus",
    "guest_ax",
    "idempotency_support",
)

# fusion-autotest >=0.6.24 (issue #71): per-guest capability fields added in
# schema 1.1. Absent in older payloads -> conservative False; present values
# must be bool.
GUEST_CAPABILITY_FIELDS = (
    "guest_ax_read",
    "horizontal_scroll",
    "focus_app",
)


@dataclass(frozen=True)
class ExecutionCapabilities:
    background_read: bool | None
    background_write: bool | None
    requires_focus: bool | None
    guest_ax: bool | None
    idempotency_support: bool | None
    execution_scope: str
    isolated_from_host: bool
    source: str
    guest_ax_read: bool | None = None
    horizontal_scroll: bool | None = None
    focus_app: bool | None = None
    scale_factor: float | None = None
    schema_version: str = "1.0"
    error_code: str | None = None


def host_capabilities(**overrides: Any) -> ExecutionCapabilities:
    values = {field: False for field in CAPABILITY_FIELDS}
    values["requires_focus"] = True
    values.update(overrides)
    return ExecutionCapabilities(execution_scope="host", isolated_from_host=False, **values)


def guest_capabilities(**overrides: Any) -> ExecutionCapabilities:
    values = {field: False for field in CAPABILITY_FIELDS}
    values["requires_focus"] = True
    values.update(overrides)
    return ExecutionCapabilities(execution_scope="guest", isolated_from_host=True, **values)


def capabilities_from_matrix(payload: dict, *, guest: bool) -> ExecutionCapabilities | None:
    # Issue #82 wire format (fusion-executor >=0.2.31): a schema-versioned
    # per-action matrix, not aggregate booleans. Aggregate conservatively:
    # a capability is offered only if at least one action reports it True;
    # requires_focus stays True when any action needs focus. Honesty-first —
    # the executor only reports True with evidence, and empty matrices
    # translate to all-denied rather than optimistic defaults.
    actions = payload.get("actions")
    if not isinstance(actions, dict) or not actions:
        return None
    values: dict[str, bool] = {}
    for field in CAPABILITY_FIELDS:
        per_action = [a.get(field) for a in actions.values() if isinstance(a, dict)]
        if any(type(v) is not bool for v in per_action):
            return None
        values[field] = any(per_action)
    for field in GUEST_CAPABILITY_FIELDS:
        per_action = [a.get(field) for a in actions.values() if isinstance(a, dict)]
        present = [v for v in per_action if v is not None]
        if any(type(v) is not bool for v in present):
            return None
        values[field] = any(present) if present else False
    factory = guest_capabilities if guest else host_capabilities
    return factory(source="live", **values)


def capabilities_from_payload(payload: Any, *, guest: bool) -> ExecutionCapabilities | None:
    if not isinstance(payload, dict):
        return None
    matrix = capabilities_from_matrix(payload, guest=guest)
    if matrix is not None:
        return matrix
    values = payload.get("capabilities", payload)
    if not isinstance(values, dict) or any(type(values.get(field)) is not bool for field in CAPABILITY_FIELDS):
        return None
    schema_version = payload.get("schema_version", "1.0")
    if schema_version not in ("1.0", "1.1"):
        log.warning("unsupported execution capability schema=%r", schema_version)
        return None
    scale = values.get("scale_factor")
    if scale is not None and (type(scale) is bool or not isinstance(scale, (int, float))):
        log.warning("invalid scale_factor in capability payload: %r", scale)
        return None
    guest_values: dict[str, bool] = {}
    for field in GUEST_CAPABILITY_FIELDS:
        raw = values.get(field, False)
        if type(raw) is not bool:
            log.warning("invalid %s in capability payload: %r", field, raw)
            return None
        guest_values[field] = raw
    factory = guest_capabilities if guest else host_capabilities
    return factory(
        **{field: values[field] for field in CAPABILITY_FIELDS},
        **guest_values,
        scale_factor=float(scale) if scale is not None else None,
        source="live",
        schema_version=schema_version,
    )


def unavailable_capabilities(*, guest: bool, error_code: str = "ERR_CAPABILITIES_UNAVAILABLE") -> ExecutionCapabilities:
    factory = guest_capabilities if guest else host_capabilities
    return factory(
        **{field: None for field in CAPABILITY_FIELDS},
        source="unavailable",
        error_code=error_code,
    )


def unsupported_capability(operation: str, detail: str) -> dict:
    log.warning("unsupported execution capability operation=%s detail=%s", operation, detail)
    return {
        "ok": False,
        "error": detail,
        "error_code": "ERR_UNSUPPORTED_CAPABILITY",
        "retryable": False,
        "kind": operation,
    }
