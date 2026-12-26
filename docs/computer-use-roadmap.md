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
updated: 2026-12-24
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

`fusion-osagent benchmark compare --before BEFORE.json --after AFTER.json --output COMPARISON.json` requires identical ordered `(task_id, attempt)` pairs and identical canonical `task_digest` values for each pair. Every attempt includes the SHA-256 digest of its complete `BenchmarkTask`, including normal, timeout and exception outcomes. Both reports must contain every mandatory runtime, model, hardware and controlled-variable fingerprint; their declared attempt and success counts must match the retained outcomes. `same_model_runtime_change` holds the model fixed and changes only the runtime; `same_runtime_model_change` holds the runtime fixed and changes only the model. Hardware, quantization, prompt, temperature, step limit, wall-clock limit, token limit and suite must match.

The comparison preserves every pair and reports success deltas, Wilson success intervals, a paired bootstrap delta interval, p50/p95 latency deltas, token deltas and PASS-to-non-PASS regressions. Missing safety counters fail the release gate closed. Unsafe actions, unapproved commits, stale-target clicks, sensitive-pixel leaks, blind retries, success regressions and p95 latency regressions also block release. CLI exit code zero means the comparison was written, not that its release gate passed.

## Controlled declarative plans

`DesktopAgent.execute_declarative_plan()` accepts only schema `1.0` operations containing serialized `ActRequest` objects. The caller must provide a nonempty verb allowlist, intersected with the supported GUI/browser verbs. Arbitrary code, callables, `exec`, file access, network access and process execution are denied by default.

Operations execute sequentially through `DesktopAgent.execute()`. They inherit target freshness, side-effect authorization, external-commit approval, durable journaling, idempotency and postcondition verification. Execution stops at the first non-successful result. The plan path never retries an unknown outcome or bypasses policy.

## Review hardening

The whole-branch review fix pass added dispatch-time deadline and approval reauthorization after fresh observation. External commits now require declared and passing non-pixel business evidence; a screenshot change alone cannot prove an external commit. Recovery requires the exact original request and validated-target identity, while interrupted records remain available after conflicts. Durable business evidence and traces share conservative credential, typed-text and sensitive-URL redaction.

Replay validates its original target against a fresh observation instead of silently replacing stale fixed coordinates. AX and visual semantic guards relocate explicitly; a point target from another observation fails closed with no dispatch. Mutating replay also fails closed when assertion evidence is unavailable. Compatibility `ActionResult` preserves measured latency, generic definitive adapter failures remain explicitly retryable, and unsupported verbs are non-retryable.

## Acceptance status

The final offline suite collected 308 tests: 301 passed and seven integration tests skipped. Stub results remain implementation checks rather than live acceptance.

The authenticated real integration run initially collected seven tests with three passed and four failed (`401 Unauthorized` from the local fusion-mlx deployment). After routing inference through `fusion-gateway` on `127.0.0.1:11432` with the `glm-5.3-flash` model and its delegated client key, the same seven-test suite passed in four consecutive runs (28/28). The covered tracks are live health, visual grounding, visual-track perception, SOM annotation, sensitive masking and Fast/Slow reasoning routing against a real model.

A live fusion-executor UDS session was additionally exercised read-only: real screenshots (4064x4140, scale 2.0), schema `1.0` observations at tier L3 in logical points, visual-track grounding and fail-closed `ERR_CAPABILITIES_UNAVAILABLE` capability reporting all worked, and executor plus gateway health were green. A real click attempt was then rejected by the executor's C-13 focused-app guard because host Accessibility reads return `kAXErrorCannotComplete` even though `AXIsProcessTrusted()` reports true — the fail-closed guard worked as designed, and live GUI actuation remains blocked by this host TCC state (consistent with the earlier capability-pass finding), not by osagent code.

Update (2026-12-24, post-fix): the `kAXErrorCannotComplete` defect was isolated to the systemwide `AXFocusedApplication` attribute on macOS 26.5 (app-scoped AX, `AXIsProcessTrusted`, NSWorkspace all healthy), filed upstream and fixed in `fusion-executor` v0.2.32 (NSWorkspace frontmost fallback). With the fix, live AX-tree inspection returns real hierarchies (57/57 nodes framed), the live integration suite passes 7/7 again, and the C-13 guard was verified fail-closed in the wild against three non-allowed bundles. The fix round also exposed and closed an in-repo wire-format gap: the executor emits `position`/`size` as split keys while the parser read only a merged `frame`, so real trees yielded zero framed nodes and the AX track silently degraded to visual-only. The real-click closed loop is deferred only by a focus race with active user sessions (frontmost app changing between `focus_app` and click), not by any code path; live record→replay and VM guest readiness remain unexercised.

The freshly built fusion-browser daemon was also exercised live: authenticated UDS health passed, and a real `browser:` observation attempt failed closed exactly as designed — the production client lacks viewport/capture dimensions (upstream `fusion-browser` #46), so the observation recorded a downgrade and fell back to the desktop track instead of inventing geometry. Production browser L1 remains gated on #46; VM guest readiness remains gated on `fusion-autotest` #69.

Real-model repeated suites, host GUI acceptance, production browser L1 observation and VM guest readiness remain incomplete. This branch is not released or deployed as a production computer-use runtime.

## Upstream blockers

- `fusion-executor#82`: execution and host-background capability metadata.
- `fusion-browser#45`, `#46`, `#47`: browser action and production observation contracts.
- `fusion-autotest#69`: VM guest capability, guest AX, idempotency and restore/readiness contracts.
- `fusion-mlx`: running-service authentication must match the delegated client credential configuration before real-model acceptance can run. Existing issue [#705](https://github.com/dahai80/fusion-mlx/issues/705) documents boot-time CLI/environment credential precedence; the current client/server mismatch is an operator configuration blocker, not a confirmed upstream source defect.

Sibling-owned gaps are tracked upstream and are not patched in this repository.

## Release criteria

Release requires a passing real-model repeated suite, live GUI/browser acceptance, unchanged zero safety counters, no unexplained success regressions and a paired report whose release gate is allowed. Host-background and guest-isolation claims require explicit live capability evidence. Only measurements from these controlled runs may support comparative performance or leadership statements.
