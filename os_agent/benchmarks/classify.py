from __future__ import annotations

import re
from enum import StrEnum
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fusion_core import get_logger

from os_agent.benchmarks.runner import TaskOutcome

log = get_logger("os_agent.benchmarks.classify")


class FailureClass(StrEnum):
    OBSERVATION = "observation"
    LOCALIZATION = "localization"
    POLICY = "policy"
    EXECUTION = "execution"
    VERIFICATION = "verification"
    ENVIRONMENT = "environment"


_RULES = (
    (
        FailureClass.POLICY,
        (
            "approval",
            "denied",
            "handoff",
            "not_allowlisted",
            "side_effect",
            "commit_target",
            "policy",
            "unexpected_success",
        ),
    ),
    (
        FailureClass.OBSERVATION,
        ("observation", "screenshot", "snapshot_unavailable", "mask", "ax_unavailable", "no_frame"),
    ),
    (
        FailureClass.LOCALIZATION,
        ("stale", "generation", "coordinate", "locate", "locator", "grounding", "target_not_found"),
    ),
    (
        FailureClass.VERIFICATION,
        ("postcondition", "verification", "assert", "business", "pixel_changed"),
    ),
    (
        FailureClass.ENVIRONMENT,
        (
            "connection",
            "timeout",
            "timed_out",
            "permission",
            "unauthorized",
            "unavailable",
            "crash",
            "brokenpipe",
            "network",
            "environment",
        ),
    ),
)

_SENSITIVE_KEYS = {
    "text",
    "typed_text",
    "input_text",
    "password",
    "passwd",
    "secret",
    "api_key",
    "apikey",
    "token",
    "authorization",
    "signature",
    "approval_token",
    "credential",
    "private_key",
    "cookie",
    "screenshot",
    "png_b64",
    "screenshot_ref",
}
_SENSITIVE_QUERY_KEYS = _SENSITIVE_KEYS | {"key", "code", "session", "access_token", "refresh_token"}
_SECRET_PATTERN = re.compile(
    r"(?i)\b(bearer\s+|sk-[a-z0-9_-]*|api[_-]?key[=:]\s*"
    r"|typed_text[=:]\s*|input_text[=:]\s*|password[=:]\s*|passwd[=:]\s*"
    r"|secret[=:]\s*|token[=:]\s*|authorization[=:]\s*|signature[=:]\s*|cookie[=:]\s*)[^\s,;]+"
)


def classify_failure(
    *,
    failure_class: str | None = None,
    error_code: str | None = None,
    message: str = "",
) -> FailureClass:
    normalized = " ".join(part.lower() for part in (failure_class, error_code, message) if part)
    for category, markers in _RULES:
        if any(marker in normalized for marker in markers):
            return category
    return FailureClass.EXECUTION


def _redact_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        if not parts.scheme or not parts.netloc:
            return value
        query = urlencode(
            [
                (key, "[REDACTED]" if key.lower() in _SENSITIVE_QUERY_KEYS else item)
                for key, item in parse_qsl(parts.query, keep_blank_values=True)
            ]
        )
        return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
    except ValueError:
        log.warning("invalid URL redacted from benchmark trace")
        return "[REDACTED_URL]"


def sanitize_trace(value: Any, key: str = "") -> Any:
    if key.lower() in _SENSITIVE_KEYS:
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(name): sanitize_trace(item, str(name)) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_trace(item) for item in value]
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, str):
        redacted = _SECRET_PATTERN.sub(lambda match: match.group(1) + "[REDACTED]", value)
        return _redact_url(redacted)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return "[REDACTED_UNSUPPORTED_VALUE]"


def regression_case(task: dict[str, Any], outcome: TaskOutcome) -> dict[str, Any]:
    if outcome.status.value == "PASS":
        raise ValueError("passing outcomes do not need regression cases")
    category = classify_failure(failure_class=outcome.failure_class)
    case = {
        "schema_version": "1.0",
        "task_id": outcome.task_id,
        "failure_class": category,
        "reproduction": {
            "task_id": outcome.task_id,
            "kind": task.get("kind", ""),
            "expected": task.get("expected", {}),
            "input": task.get("input", {}),
            "attempt": outcome.attempt,
            "observed_status": outcome.status,
            "elapsed_ms": outcome.elapsed_ms,
            "steps": outcome.steps,
            "evidence": outcome.evidence,
        },
    }
    cleaned = sanitize_trace(case)
    log.info("benchmark regression generated task=%s class=%s", outcome.task_id, category.value)
    return cleaned
