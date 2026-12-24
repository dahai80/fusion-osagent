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
    if schema_version != "1.0":
        log.warning("unsupported execution capability schema=%r", schema_version)
        return None
    factory = guest_capabilities if guest else host_capabilities
    return factory(
        **{field: values[field] for field in CAPABILITY_FIELDS},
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
