from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Any

from fusion_core import get_logger

from os_agent.redaction import sanitize_trace

if TYPE_CHECKING:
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
