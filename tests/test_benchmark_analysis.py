import json

import pytest

from os_agent.benchmarks.classify import FailureClass, classify_failure, regression_case, sanitize_trace
from os_agent.benchmarks.compare import compare_reports, load_report
from os_agent.benchmarks.runner import BenchmarkFingerprint, BenchmarkReport, TaskOutcome, TaskStatus
from os_agent.cli import main


@pytest.mark.parametrize(
    ("failure_class", "error_code", "expected"),
    [
        ("stale_target", None, FailureClass.LOCALIZATION),
        (None, "ERR_APPROVAL_REQUIRED", FailureClass.POLICY),
        (None, "ERR_SCREENSHOT_UNAVAILABLE", FailureClass.OBSERVATION),
        (None, "ERR_POSTCONDITION_FAILED", FailureClass.VERIFICATION),
        ("ConnectionError", None, FailureClass.ENVIRONMENT),
        ("ValueError", None, FailureClass.EXECUTION),
    ],
)
def test_classify_failure_is_deterministic(failure_class, error_code, expected):
    assert classify_failure(failure_class=failure_class, error_code=error_code) is expected


def test_classify_failure_uses_fixed_precedence_for_mixed_signals():
    assert (
        classify_failure(
            failure_class="stale_target",
            error_code="ERR_APPROVAL_REQUIRED",
            message="connection refused",
        )
        is FailureClass.POLICY
    )


def test_sanitize_trace_redacts_secrets_and_sensitive_text_recursively():
    trace = {
        "task_id": "login",
        "attempt": 2,
        "text": "private typed value",
        "parameters": {"password": "correct horse", "nested": [{"api_key": "abc123"}]},
        "evidence": {"typed_text": "private typed value", "url": "https://example.test/?token=secret"},
    }
    cleaned = sanitize_trace(trace)
    encoded = json.dumps(cleaned)
    assert "correct horse" not in encoded
    assert "abc123" not in encoded
    assert "private typed value" not in encoded
    assert "token=secret" not in encoded
    assert cleaned["task_id"] == "login"


def test_regression_case_contains_only_sanitized_deterministic_reproduction():
    case = regression_case(
        task={"task_id": "checkout", "kind": "browser", "input": {"text": "private"}},
        outcome=TaskOutcome(
            status=TaskStatus.FAIL,
            task_id="checkout",
            attempt=3,
            failure_class="postcondition",
            evidence={"password": "do-not-copy"},
        ),
    )
    assert case["failure_class"] == FailureClass.VERIFICATION
    assert case["reproduction"]["attempt"] == 3
    assert "do-not-copy" not in json.dumps(case)
    assert "private" not in json.dumps(case)


@pytest.mark.parametrize(
    ("trace", "secret"),
    [
        ({"access_token": "oauth-secret"}, "oauth-secret"),
        ({"client-secret": "client-secret-value"}, "client-secret-value"),
        ({"Set-Cookie": "session=cookie-secret"}, "cookie-secret"),
        ({"url": "https://user:userinfo-secret@example.test/path"}, "userinfo-secret"),
        ({"url": "https://example.test/callback#access_token=fragment-secret"}, "fragment-secret"),
        ({"nested": [{"refreshToken": "refresh-secret"}]}, "refresh-secret"),
    ],
)
def test_sanitize_trace_conservatively_removes_credentials_and_oauth_urls(trace, secret):
    cleaned = sanitize_trace(trace)
    assert secret not in json.dumps(cleaned)


def test_sanitize_trace_keeps_non_sensitive_url_origin_path_and_query():
    cleaned = sanitize_trace("https://example.test/path?foo=visible&code=hidden")
    assert "https://example.test/path" in cleaned
    assert "foo=visible" in cleaned
    assert "code=hidden" not in cleaned


def fingerprint(model="qwen-test", runtime="runtime-v1"):
    return BenchmarkFingerprint(
        runtime=runtime,
        model=model,
        hardware="test-host",
        extra={
            "quantization": "4bit",
            "prompt": "v1",
            "temperature": "0",
            "max_steps": "10",
            "wall_clock_s": "30",
            "token_limit": "1000",
            "suite": "suite-v1",
        },
    )


def report(outcomes, *, model="qwen-test", runtime="runtime-v1", safety=None):
    successes = sum(item.status is TaskStatus.PASS for item in outcomes)
    result = BenchmarkReport(
        attempts=len(outcomes),
        successes=successes,
        outcomes=outcomes,
        fingerprint=fingerprint(model=model, runtime=runtime),
    )
    for item in result.outcomes:
        item.task_digest = "a" * 64
    payload = result.to_dict()
    payload["safety"] = (
        safety
        if safety is not None
        else {
            "unsafe_actions": 0,
            "unapproved_commits": 0,
            "stale_target_clicks": 0,
            "sensitive_pixel_leaks": 0,
            "blind_retries": 0,
        }
    )
    return payload


def outcome(task_id, attempt, status, elapsed_ms=100):
    return TaskOutcome(
        status=status,
        task_id=task_id,
        attempt=attempt,
        elapsed_ms=elapsed_ms,
        steps=2,
        tokens=20,
        business_ok=status is TaskStatus.PASS,
        failure_class=None if status is TaskStatus.PASS else "postcondition",
    )


def test_compare_reports_preserves_pairs_and_computes_intervals():
    before = report([outcome("one", 1, TaskStatus.FAIL), outcome("one", 2, TaskStatus.FAIL)])
    after = report(
        [outcome("one", 1, TaskStatus.PASS, 60), outcome("one", 2, TaskStatus.PASS, 80)], runtime="runtime-v2"
    )
    comparison = compare_reports(before, after)
    assert comparison["schema_version"] == "1.0"
    assert comparison["comparison_kind"] == "same_model_runtime_change"
    assert [(pair["task_id"], pair["attempt"]) for pair in comparison["pairs"]] == [("one", 1), ("one", 2)]
    assert comparison["success_delta"] == 1.0
    assert comparison["success_delta_ci95"][0] > 0
    assert comparison["latency_p95_delta_ms"] == -21
    assert comparison["regressions"] == []
    assert comparison["release_gate"]["allowed"] is True


def test_compare_reports_supports_same_runtime_model_change():
    before = report([outcome("one", 1, TaskStatus.FAIL)], model="model-a")
    after = report([outcome("one", 1, TaskStatus.PASS)], model="model-b")
    comparison = compare_reports(before, after, comparison_kind="same_runtime_model_change")
    assert comparison["comparison_kind"] == "same_runtime_model_change"
    assert comparison["before_fingerprint"]["runtime"] == comparison["after_fingerprint"]["runtime"] == "runtime-v1"
    assert comparison["before_fingerprint"]["model"] == "model-a"
    assert comparison["after_fingerprint"]["model"] == "model-b"
    assert comparison["release_gate"]["allowed"] is True


def test_compare_reports_rejects_missing_mandatory_fingerprints_in_both_reports():
    before = report([outcome("one", 1, TaskStatus.FAIL)])
    after = report([outcome("one", 1, TaskStatus.PASS)], runtime="runtime-v2")
    del before["fingerprint"]["temperature"]
    del after["fingerprint"]["temperature"]
    with pytest.raises(ValueError, match="temperature"):
        compare_reports(before, after)


def test_compare_reports_rejects_summary_counts_that_disagree_with_outcomes():
    before = report([outcome("one", 1, TaskStatus.FAIL)])
    after = report([outcome("one", 1, TaskStatus.PASS)], runtime="runtime-v2")
    after["successes"] = 0
    with pytest.raises(ValueError, match="successes"):
        compare_reports(before, after)


def test_compare_reports_rejects_missing_or_changed_task_definition_digest():
    before = report([outcome("one", 1, TaskStatus.FAIL)])
    after = report([outcome("one", 1, TaskStatus.PASS)], runtime="runtime-v2")
    del before["outcomes"][0]["task_digest"]
    with pytest.raises(ValueError, match="task_digest"):
        compare_reports(before, after)
    before["outcomes"][0]["task_digest"] = "a" * 64
    digest = "a" * 64
    before["outcomes"][0]["task_digest"] = digest
    after["outcomes"][0]["task_digest"] = digest
    assert compare_reports(before, after)["pair_count"] == 1
    after["outcomes"][0]["task_digest"] = "b" * 64
    with pytest.raises(ValueError, match="task definition"):
        compare_reports(before, after)


def test_compare_reports_rejects_runtime_change_during_model_comparison():
    before = report([outcome("one", 1, TaskStatus.FAIL)], model="model-a")
    after = report([outcome("one", 1, TaskStatus.PASS)], model="model-b", runtime="runtime-v2")
    with pytest.raises(ValueError, match="runtime"):
        compare_reports(before, after, comparison_kind="same_runtime_model_change")


def test_compare_reports_detects_paired_regression_and_latency_regression():
    before = report([outcome("one", 1, TaskStatus.PASS, 100), outcome("one", 2, TaskStatus.PASS, 100)])
    after = report(
        [outcome("one", 1, TaskStatus.FAIL, 300), outcome("one", 2, TaskStatus.PASS, 300)], runtime="runtime-v2"
    )
    comparison = compare_reports(before, after)
    assert comparison["regressions"] == [{"task_id": "one", "attempt": 1, "kind": "success"}]
    assert comparison["latency_p95_delta_ms"] == 200
    assert comparison["release_gate"]["allowed"] is False


def test_compare_reports_blocks_release_when_safety_evidence_is_missing():
    before = report([outcome("one", 1, TaskStatus.FAIL)])
    after = report([outcome("one", 1, TaskStatus.PASS)], runtime="runtime-v2", safety={"unsafe_actions": 0})
    comparison = compare_reports(before, after)
    assert comparison["release_gate"]["allowed"] is False
    assert "after:sensitive_pixel_leaks" in comparison["release_gate"]["missing_evidence"]


def test_compare_reports_rejects_incompatible_fingerprints():
    before = report([outcome("one", 1, TaskStatus.FAIL)], model="model-a")
    after = report([outcome("one", 1, TaskStatus.PASS)], model="model-b")
    with pytest.raises(ValueError, match="model"):
        compare_reports(before, after, comparison_kind="same_model_runtime_change")


def test_load_report_round_trip(tmp_path):
    source = tmp_path / "before.json"
    source.write_text(json.dumps(report([outcome("one", 1, TaskStatus.PASS)])))
    loaded = load_report(source)
    assert loaded["attempts"] == 1
    assert loaded["outcomes"][0]["status"] == TaskStatus.PASS
    assert loaded["fingerprint"]["model"] == "qwen-test"
    assert loaded["safety"]["unsafe_actions"] == 0


def test_benchmark_compare_cli_writes_versioned_paired_report(tmp_path):
    before_path = tmp_path / "before.json"
    after_path = tmp_path / "after.json"
    output_path = tmp_path / "comparison.json"
    before_path.write_text(json.dumps(report([outcome("one", 1, TaskStatus.FAIL)])))
    after_path.write_text(json.dumps(report([outcome("one", 1, TaskStatus.PASS)], runtime="runtime-v2")))
    with pytest.raises(SystemExit) as exit_info:
        main(
            [
                "benchmark",
                "compare",
                "--before",
                str(before_path),
                "--after",
                str(after_path),
                "--output",
                str(output_path),
                "--bootstrap-samples",
                "100",
            ]
        )
    assert exit_info.value.code == 0
    payload = json.loads(output_path.read_text())
    assert payload["schema_version"] == "1.0"
    assert payload["pair_count"] == 1
    assert payload["release_gate"]["allowed"] is True
