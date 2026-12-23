from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from os_agent.benchmarks.runner import (
    BenchmarkFingerprint,
    BenchmarkTask,
    TaskOutcome,
    TaskStatus,
    load_tasks,
    run_suite,
    task_definition_digest,
)
from os_agent.benchmarks.stub import StubBenchmarkRunner
from os_agent.cli import main


def task(task_id: str = "locate-ok") -> BenchmarkTask:
    return BenchmarkTask(task_id=task_id, kind=task_id, expected={"ok": True}, timeout_s=0.05)


async def passing_runner(item: BenchmarkTask) -> TaskOutcome:
    return TaskOutcome(status=TaskStatus.PASS, elapsed_ms=12, steps=2, tokens=30)


@pytest.mark.asyncio
async def test_repeats_count_every_attempt():
    report = await run_suite([task()], passing_runner, repeats=3)
    assert report.attempts == 3
    assert report.successes == 3
    assert len(report.outcomes) == 3
    assert [outcome.attempt for outcome in report.outcomes] == [1, 2, 3]
    assert all(outcome.task_digest == task_definition_digest(task()) for outcome in report.outcomes)
    assert report.success_rate == 1.0


@pytest.mark.asyncio
async def test_failed_task_cannot_be_promoted_by_runner_success():
    async def lying_runner(item: BenchmarkTask) -> TaskOutcome:
        return TaskOutcome(status=TaskStatus.FAIL, business_ok=True, failure_class="postcondition")

    report = await run_suite([task()], lying_runner, repeats=1)
    assert report.successes == 0
    assert report.outcomes[0].status is TaskStatus.FAIL
    assert report.outcomes[0].failure_class == "verification"


@pytest.mark.asyncio
async def test_timeout_is_failure_and_cancels_attempt():
    started = asyncio.Event()

    async def slow_runner(item: BenchmarkTask) -> TaskOutcome:
        started.set()
        await asyncio.sleep(10)
        return TaskOutcome(status=TaskStatus.PASS)

    report = await run_suite([task("timeout")], slow_runner, repeats=1)
    assert started.is_set()
    assert report.successes == 0
    assert report.outcomes[0].status is TaskStatus.TIMEOUT
    assert report.outcomes[0].failure_class == "environment"
    assert report.outcomes[0].task_digest
    assert len(report.outcomes[0].task_digest) == 64
    assert report.to_dict()["regression_cases"][0]["failure_class"] == "environment"


@pytest.mark.asyncio
async def test_runner_exception_uses_deterministic_failure_taxonomy(caplog):
    async def denied_runner(item: BenchmarkTask) -> TaskOutcome:
        raise PermissionError("ERR_APPROVAL_REQUIRED typed_text=private")

    report = await run_suite([task("denied")], denied_runner, repeats=1)
    assert report.outcomes[0].status is TaskStatus.ERROR
    assert report.outcomes[0].failure_class == "policy"
    assert report.outcomes[0].task_digest == task_definition_digest(task("denied"))
    assert "private" not in caplog.text


@pytest.mark.asyncio
async def test_report_regression_cases_redact_sensitive_evidence():
    async def failed_runner(item: BenchmarkTask) -> TaskOutcome:
        return TaskOutcome(
            status=TaskStatus.FAIL,
            failure_class="postcondition",
            evidence={"typed_text": "private", "nested": {"api_key": "secret"}},
        )

    report = await run_suite([task("sensitive")], failed_runner, repeats=1)
    payload = report.to_dict()
    encoded = json.dumps(payload)
    assert "private" not in encoded
    assert "secret" not in encoded
    assert payload["regression_cases"][0]["reproduction"]["kind"] == "sensitive"


@pytest.mark.asyncio
async def test_report_includes_fingerprint_and_wilson_interval():
    fingerprint = BenchmarkFingerprint(runtime="test-runtime", model="test-model", hardware="test-hardware")

    async def mostly_pass(item: BenchmarkTask) -> TaskOutcome:
        return TaskOutcome(status=TaskStatus.PASS if item.task_id != "bad" else TaskStatus.FAIL)

    report = await run_suite([task("good"), task("bad")], mostly_pass, repeats=2, fingerprint=fingerprint)
    payload = json.loads(report.to_json())
    assert payload["fingerprint"] == {
        "runtime": "test-runtime",
        "model": "test-model",
        "hardware": "test-hardware",
    }
    assert payload["attempts"] == 4
    assert payload["successes"] == 2
    assert payload["success_rate"] == 0.5
    assert len(payload["success_rate_ci95"]) == 2
    assert payload["success_rate_ci95"][0] < 0.5 < payload["success_rate_ci95"][1]


def test_load_tasks_rejects_missing_required_fields(tmp_path: Path):
    source = tmp_path / "tasks.json"
    source.write_text(json.dumps({"schema_version": "1.0", "tasks": [{"task_id": "missing-kind"}]}))
    with pytest.raises(ValueError, match="kind"):
        load_tasks(source)


def test_load_tasks_reads_declarative_suite(tmp_path: Path):
    source = tmp_path / "tasks.json"
    source.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "tasks": [
                    {
                        "task_id": "stale-target",
                        "kind": "stale_target",
                        "expected": {"status": "STALE_TARGET"},
                        "timeout_s": 1.0,
                    }
                ],
            }
        )
    )
    items = load_tasks(source)
    assert len(items) == 1
    assert items[0].task_id == "stale-target"
    assert items[0].expected["status"] == "STALE_TARGET"


@pytest.mark.asyncio
async def test_stub_suite_reports_expected_status_without_promoting_failures():
    tasks = load_tasks(Path(__file__).parents[1] / "benchmarks/tasks/stub_core.json")
    report = await run_suite(tasks, StubBenchmarkRunner(), repeats=3)
    statuses = {outcome.task_id: outcome.status for outcome in report.outcomes}
    assert statuses == {
        "stub-locate": TaskStatus.PASS,
        "stub-stale-target": TaskStatus.PASS,
        "stub-business-postcondition": TaskStatus.FAIL,
        "stub-timeout": TaskStatus.TIMEOUT,
    }
    assert report.attempts == 12
    assert report.successes == 6


def test_benchmark_cli_writes_real_report(tmp_path: Path):
    output = tmp_path / "baseline.json"
    with pytest.raises(SystemExit) as exit_info:
        main(
            [
                "benchmark",
                "run",
                "--tasks",
                str(Path(__file__).parents[1] / "benchmarks/tasks/stub_core.json"),
                "--repeats",
                "1",
                "--output",
                str(output),
            ]
        )
    assert exit_info.value.code == 0
    payload = json.loads(output.read_text())
    assert payload["attempts"] == 4
    assert payload["fingerprint"]["runtime"] == "stub"
    assert payload["fingerprint"]["model"]
    assert payload["fingerprint"]["hardware"]
    assert len(payload["outcomes"]) == 4
