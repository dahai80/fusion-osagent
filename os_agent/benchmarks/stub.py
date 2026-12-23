from __future__ import annotations

import asyncio

from fusion_core import get_logger

from os_agent.benchmarks.runner import BenchmarkTask, TaskOutcome, TaskStatus

log = get_logger("os_agent.benchmarks.stub")


class StubBenchmarkRunner:
    async def __call__(self, task: BenchmarkTask) -> TaskOutcome:
        expected_status = task.expected.get("status", "PASS")
        if task.kind == "locate":
            return self._outcome(expected_status, TaskStatus.PASS, business_ok=True, steps=1)
        if task.kind == "stale_target":
            return TaskOutcome(
                status=TaskStatus.PASS,
                business_ok=True,
                evidence={"observed_status": "STALE_TARGET"},
                steps=1,
            )
        if task.kind == "postcondition":
            business_ok = bool(task.input.get("business_ok", False))
            actual = TaskStatus.PASS if business_ok else TaskStatus.FAIL
            return self._outcome(
                expected_status,
                actual,
                business_ok=business_ok,
                failure_class=None if business_ok else "postcondition",
                evidence={"pixel_changed": bool(task.input.get("pixel_changed", False))},
                steps=1,
            )
        if task.kind == "timeout":
            await asyncio.sleep(float(task.input.get("delay_s", 0.02)))
            return self._outcome(expected_status, TaskStatus.PASS)
        log.error("unknown stub benchmark kind=%s task=%s", task.kind, task.task_id)
        return TaskOutcome(status=TaskStatus.ERROR, failure_class="unknown_task_kind")

    def _outcome(
        self,
        expected_status: str,
        actual: TaskStatus,
        business_ok: bool = False,
        failure_class: str | None = None,
        evidence: dict | None = None,
        steps: int = 0,
    ) -> TaskOutcome:
        expected = TaskStatus(expected_status)
        if actual is expected and actual is not TaskStatus.PASS:
            status = actual
        elif actual is expected:
            status = TaskStatus.PASS
        elif actual is TaskStatus.PASS and expected is not TaskStatus.PASS:
            status = TaskStatus.FAIL
            failure_class = "unexpected_success"
        else:
            status = actual
        return TaskOutcome(
            status=status,
            business_ok=business_ok and status is TaskStatus.PASS,
            failure_class=failure_class,
            evidence=evidence or {},
            steps=steps,
        )
