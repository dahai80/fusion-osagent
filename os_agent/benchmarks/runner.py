from __future__ import annotations

import asyncio
import hashlib
import json
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from fusion_core import get_logger

log = get_logger("os_agent.benchmarks.runner")


class TaskStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    ERROR = "ERROR"
    TIMEOUT = "TIMEOUT"


@dataclass(frozen=True)
class BenchmarkTask:
    task_id: str
    kind: str
    expected: dict[str, Any]
    timeout_s: float = 30.0
    input: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.task_id:
            raise ValueError("task_id is required")
        if not self.kind:
            raise ValueError("kind is required")
        if self.timeout_s <= 0 or not math.isfinite(self.timeout_s):
            raise ValueError("timeout_s must be positive and finite")


@dataclass(frozen=True)
class BenchmarkFingerprint:
    runtime: str
    model: str
    hardware: str
    extra: dict[str, str] = field(default_factory=dict)


@dataclass
class TaskOutcome:
    status: TaskStatus
    task_id: str = ""
    attempt: int = 0
    elapsed_ms: int = 0
    steps: int = 0
    tokens: int = 0
    failure_class: str | None = None
    business_ok: bool = False
    evidence: dict[str, Any] = field(default_factory=dict)
    task_digest: str = ""

    def __post_init__(self) -> None:
        if self.business_ok and self.status is not TaskStatus.PASS:
            log.warning("business_ok cannot promote non-PASS task status task=%s", self.task_id)


@dataclass
class BenchmarkReport:
    attempts: int
    successes: int
    outcomes: list[TaskOutcome]
    fingerprint: BenchmarkFingerprint | None = None
    elapsed_ms: int = 0
    regression_cases: list[dict[str, Any]] = field(default_factory=list)

    @property
    def success_rate(self) -> float:
        return self.successes / self.attempts if self.attempts else 0.0

    @property
    def success_rate_ci95(self) -> tuple[float, float]:
        return wilson_interval(self.successes, self.attempts)

    def to_dict(self) -> dict[str, Any]:
        from os_agent.benchmarks.classify import sanitize_trace

        return sanitize_trace(
            {
                "schema_version": "1.0",
                "attempts": self.attempts,
                "successes": self.successes,
                "success_rate": self.success_rate,
                "success_rate_ci95": list(self.success_rate_ci95),
                "elapsed_ms": self.elapsed_ms,
                "fingerprint": (
                    {
                        "runtime": self.fingerprint.runtime,
                        "model": self.fingerprint.model,
                        "hardware": self.fingerprint.hardware,
                        **self.fingerprint.extra,
                    }
                    if self.fingerprint
                    else None
                ),
                "outcomes": [
                    {
                        **asdict(outcome),
                        "status": outcome.status.value,
                    }
                    for outcome in self.outcomes
                ],
                "regression_cases": self.regression_cases,
            }
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True)


Runner = Callable[[BenchmarkTask], Awaitable[TaskOutcome]]


def task_definition_digest(item: BenchmarkTask) -> str:
    payload = json.dumps(asdict(item), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def wilson_interval(successes: int, attempts: int) -> tuple[float, float]:
    if attempts <= 0:
        return (0.0, 0.0)
    z = 1.959963984540054
    proportion = successes / attempts
    denominator = 1.0 + z * z / attempts
    center = (proportion + z * z / (2 * attempts)) / denominator
    margin = z * math.sqrt(proportion * (1 - proportion) / attempts + z * z / (4 * attempts * attempts)) / denominator
    return (max(0.0, center - margin), min(1.0, center + margin))


async def run_suite(
    tasks: list[BenchmarkTask],
    runner: Runner,
    repeats: int = 3,
    fingerprint: BenchmarkFingerprint | None = None,
) -> BenchmarkReport:
    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    from os_agent.benchmarks.classify import classify_failure, regression_case, sanitize_trace

    outcomes: list[TaskOutcome] = []
    started = time.monotonic()
    for item in tasks:
        for attempt in range(1, repeats + 1):
            attempt_started = time.monotonic()
            try:
                outcome = await asyncio.wait_for(runner(item), timeout=item.timeout_s)
                outcome.task_id = item.task_id
                outcome.attempt = attempt
                if outcome.elapsed_ms == 0:
                    outcome.elapsed_ms = int((time.monotonic() - attempt_started) * 1000)
            except TimeoutError:
                outcome = TaskOutcome(
                    status=TaskStatus.TIMEOUT,
                    task_id=item.task_id,
                    attempt=attempt,
                    elapsed_ms=int((time.monotonic() - attempt_started) * 1000),
                    failure_class="environment",
                )
                log.warning("benchmark task timed out task=%s attempt=%d", item.task_id, attempt)
            except Exception as exc:
                outcome = TaskOutcome(
                    status=TaskStatus.ERROR,
                    task_id=item.task_id,
                    attempt=attempt,
                    elapsed_ms=int((time.monotonic() - attempt_started) * 1000),
                    failure_class=classify_failure(message=str(exc)).value,
                )
                log.error(
                    "benchmark task raised task=%s attempt=%d error=%s",
                    item.task_id,
                    attempt,
                    sanitize_trace(str(exc)),
                )
            outcome.task_digest = task_definition_digest(item)
            if outcome.status is not TaskStatus.PASS:
                outcome.failure_class = classify_failure(
                    failure_class=outcome.failure_class,
                    error_code=str(outcome.evidence.get("error_code", "")),
                ).value
            outcomes.append(outcome)
    successes = sum(outcome.status is TaskStatus.PASS for outcome in outcomes)
    regressions = [
        regression_case(asdict(item), outcome)
        for item, outcome in zip((item for item in tasks for _ in range(repeats)), outcomes, strict=True)
        if outcome.status is not TaskStatus.PASS
    ]
    return BenchmarkReport(
        attempts=len(outcomes),
        successes=successes,
        outcomes=outcomes,
        fingerprint=fingerprint,
        elapsed_ms=int((time.monotonic() - started) * 1000),
        regression_cases=regressions,
    )


def load_tasks(path: str | Path) -> list[BenchmarkTask]:
    source = Path(path)
    payload = json.loads(source.read_text())
    if payload.get("schema_version") != "1.0":
        raise ValueError("task suite schema_version must be '1.0'")
    raw_tasks = payload.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        raise ValueError("task suite must contain a non-empty tasks list")
    tasks: list[BenchmarkTask] = []
    seen: set[str] = set()
    for raw in raw_tasks:
        if not isinstance(raw, dict) or not raw.get("kind"):
            raise ValueError("every task requires kind")
        if not isinstance(raw.get("expected"), dict):
            raise ValueError(f"task {raw.get('task_id')} requires expected object")
        item = BenchmarkTask(**raw)
        if item.task_id in seen:
            raise ValueError(f"duplicate task_id: {item.task_id}")
        seen.add(item.task_id)
        tasks.append(item)
    return tasks
