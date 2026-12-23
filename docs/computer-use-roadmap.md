---
doc_id: fusion-osagent/computer-use-roadmap
product: fusion-osagent
class: app
entry: developer
doc_type: guide
title: { zh: "Computer-use runtime 验证路线图", en: "Computer-use runtime verification roadmap" }
audience: engineer
status: draft
version: 1.1.4
updated: 2026-12-23
owner: "@dahai"
source_of_truth:
  - docs/superpowers/plans/2026-12-23-computer-use-runtime.md
  - os_agent/benchmarks/runner.py
  - os_agent/benchmarks/compare.py
---

# Computer-use runtime verification roadmap

## Evidence boundary

The runtime now exposes versioned observations, fresh target validation, a shared write transaction, typed action outcomes, browser protocol-first observations, execution capability reporting and paired benchmark analysis. Offline contract tests and stub benchmarks establish implementation behavior only. They do not establish production readiness, live model quality, host background execution or industry leadership.

Every performance claim requires a fixed suite, fixed model weights and quantization, fixed prompt and generation limits, fixed hardware and at least three independent attempts per task. Every attempt remains in the report. Success requires the declared business result, not just a dispatched GUI action or a changed screenshot.

## Deterministic failure learning

Non-passing benchmark outcomes are assigned exactly one canonical class: `observation`, `localization`, `policy`, `execution`, `verification` or `environment`. Fixed precedence resolves mixed signals: policy, observation, localization, verification, environment, then execution fallback. Classification is deterministic code, not a model judgment.

Each non-passing attempt also produces a schema `1.0` regression case containing its task reproduction and observed evidence. Reports and comparison output recursively redact typed text, passwords, approval secrets, API keys, tokens, authorization values, signatures, cookies and screenshot payloads. Sensitive URL query values and common inline credential forms are redacted as well.

## Paired comparisons

`fusion-osagent benchmark compare --before BEFORE.json --after AFTER.json --output COMPARISON.json` requires identical ordered `(task_id, attempt)` pairs. `same_model_runtime_change` holds the model fixed and changes only the runtime; `same_runtime_model_change` holds the runtime fixed and changes only the model. Hardware, quantization, prompt, temperature, step limit, wall-clock limit, token limit and suite must match.

The comparison preserves every pair and reports success deltas, Wilson success intervals, a paired bootstrap delta interval, p50/p95 latency deltas, token deltas and PASS-to-non-PASS regressions. Missing safety counters fail the release gate closed. Unsafe actions, unapproved commits, stale-target clicks, sensitive-pixel leaks, blind retries, success regressions and p95 latency regressions also block release. CLI exit code zero means the comparison was written, not that its release gate passed.

## Controlled declarative plans

`DesktopAgent.execute_declarative_plan()` accepts only schema `1.0` operations containing serialized `ActRequest` objects. The caller must provide a nonempty verb allowlist, intersected with the supported GUI/browser verbs. Arbitrary code, callables, `exec`, file access, network access and process execution are denied by default.

Operations execute sequentially through `DesktopAgent.execute()`. They inherit target freshness, side-effect authorization, external-commit approval, durable journaling, idempotency and postcondition verification. Execution stops at the first non-successful result. The plan path never retries an unknown outcome or bypasses policy.

## Acceptance status

The offline suite currently passes 288 collected tests with seven integration skips (281 passed). Stub results remain implementation checks rather than live acceptance.

The authenticated real integration run collected seven tests: three passed and four failed. The loaded real VL model could not be exercised successfully because authenticated model and health requests returned `401 Unauthorized` with `Invalid API key`. This is an environment failure, not evidence of model success or model quality. The configured client credential did not match the running service, while the local service settings contained an empty API key. No service credential or configuration was changed to work around the failure.

Real-model repeated suites, host GUI acceptance, production browser L1 observation and VM guest readiness remain incomplete. This branch is not released or deployed as a production computer-use runtime.

## Upstream blockers

- `fusion-executor#82`: execution and host-background capability metadata.
- `fusion-browser#45`, `#46`, `#47`: browser action and production observation contracts.
- `fusion-autotest#69`: VM guest capability, guest AX, idempotency and restore/readiness contracts.
- `fusion-mlx`: running-service authentication must match the delegated client credential configuration before real-model acceptance can run. Existing issue [#705](https://github.com/dahai80/fusion-mlx/issues/705) documents boot-time CLI/environment credential precedence; the current client/server mismatch is an operator configuration blocker, not a confirmed upstream source defect.

Sibling-owned gaps are tracked upstream and are not patched in this repository.

## Release criteria

Release requires a passing real-model repeated suite, live GUI/browser acceptance, unchanged zero safety counters, no unexplained success regressions and a paired report whose release gate is allowed. Host-background and guest-isolation claims require explicit live capability evidence. Only measurements from these controlled runs may support comparative performance or leadership statements.
