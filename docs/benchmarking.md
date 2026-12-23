---
doc_id: fusion-osagent/benchmarking
product: fusion-osagent
class: app
entry: developer
doc_type: guide
title: { zh: "可复现 Computer-Use 基准", en: "Reproducible computer-use benchmarks" }
audience: engineer
status: draft
version: 1.1.4
updated: 2026-12-24
owner: "@dahai"
source_of_truth:
  - os_agent/benchmarks/runner.py
  - benchmarks/tasks/stub_core.json
---

# Reproducible computer-use benchmarks

## Run the deterministic baseline

```bash
fusion-osagent benchmark run \
  --tasks benchmarks/tasks/stub_core.json \
  --repeats 3 \
  --output reports/benchmarks/v1.1.4-stub-core.json
```

The task suite uses schema `1.0`. Each task requires a unique `task_id`, a
`kind`, an `expected` object and a positive finite `timeout_s`. The runner
counts every repeated attempt, enforces a timeout per attempt and writes
runtime/model/hardware fingerprints, elapsed time, steps, tokens, failure
classes, the canonical SHA-256 `task_digest` of each complete `BenchmarkTask`, and a 95% Wilson confidence interval. Normal, timeout and exception outcomes all retain the same digest.

The generated `reports/benchmarks/v1.1.4-stub-core.json` records 12 attempts
and 6 successful attempts. Two tasks intentionally do not pass: a business
postcondition fails despite pixel change, and a deliberately slow task times
out. A stale-target task passes only by recording `STALE_TARGET` evidence;
`STALE_TARGET` is not a runner status.

## Failure attribution and regression cases

Every non-`PASS` outcome receives exactly one canonical failure class:
`observation`, `localization`, `policy`, `execution`, `verification` or
`environment`. Fixed precedence resolves mixed evidence as policy, observation,
localization, verification, environment, then execution fallback. `TIMEOUT`
maps to `environment`; business postcondition failures map to `verification`.
Classification is deterministic code, never a model judgment.

The report includes a schema `1.0` reproduction case for every non-passing
attempt. Complete reports and comparison output redact typed text, passwords,
approval secrets, API keys, tokens, authorization values, signatures, cookies
and screenshots. Sensitive URL query values and common inline secret forms
are redacted too.

## Paired A/B comparison

```bash
fusion-osagent benchmark compare \
  --before reports/benchmarks/runtime-v1.json \
  --after reports/benchmarks/runtime-v2.json \
  --comparison-kind same_model_runtime_change \
  --output reports/benchmarks/runtime-comparison.json
```

Both reports must contain identical, unique, ordered `(task_id, attempt)`
pairs and the same canonical `task_digest` for every pair. A changed task
definition under the same ID/attempt is not a valid pair. Every mandatory
runtime, model, hardware and controlled-variable fingerprint must be present
in both reports, and each report's declared attempts and successes must equal
its retained outcome counts. Use `same_model_runtime_change` to hold the model fixed and change the
runtime, or `same_runtime_model_change` to hold the runtime fixed and change
the model. Hardware, quantization, prompt, temperature, step, wall-clock and
token limits and suite must match. Run each task at least three times and keep
every attempt.

The comparison includes every pair, success delta, Wilson success intervals,
a paired bootstrap delta interval, p50/p95 latency deltas, token deltas and
PASS-to-non-PASS regressions. The release gate fails closed when any required
safety counter is missing. Nonzero unsafe actions, unapproved commits,
stale-target clicks, sensitive-pixel leaks or blind retries, a success
regression, or a p95 latency regression blocks release. CLI exit code zero
means the comparison file was written; inspect `release_gate.allowed` for the
release decision.

## Interpretation limits

This report exercises deterministic scoring and regression contracts. It is
not a desktop task success rate, a model comparison, or evidence of parity
with OpenAI, Anthropic, Cua or browser-use. Real comparative evaluation must
use identical tasks, environments, models, attempt counts and safety policy,
and include safety violations, host interference, privacy exposure, latency
and cost. Live GUI and VLM acceptance remains a separate release gate.

`PASS`, `FAIL`, `ERROR` and `TIMEOUT` are runner states. Business evidence
must never promote `FAIL`, `ERROR` or `TIMEOUT` to `PASS`. Pixel changes alone
do not prove business success.

The final offline verification collected 308 tests: 301 passed and seven
integration tests skipped. A real integration run collected seven tests: three passed
and four failed. Authenticated model and health calls returned
`401 Unauthorized` / `Invalid API key`, so the loaded real model was not
successfully exercised and no real-model repeated benchmark has passed. This
is an environment blocker, not a model-quality result. See
[the verification roadmap](computer-use-roadmap.md) for the remaining release
gates.
