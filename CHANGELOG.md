---
doc_id: fusion-osagent/changelog
product: fusion-osagent
class: app
entry: developer
doc_type: changelog
title: { zh: "fusion-osagent 变更日志", en: "fusion-osagent changelog" }
audience: engineer
status: draft
version: 1.1.5
updated: 2026-12-30
owner: "@dahai"
source_of_truth:
  - CHANGELOG.md
---

# Changelog

All notable changes to fusion-osagent are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.5] - 2026-12-30

### Added

- Add the voice control plane consumer (PR #24): `os_agent/voice_consumer.py` consumes fusion-shm FrameBus voice events behind the epoch-gate three-gate fencing (enqueue → dequeue → pre-effect), with `os_agent/voice_overlay.py` overlay rendering and a window-level fail-closed privacy mask (`os_agent/privacy_mask.py`) — no usable mask plane means no pixels leave the process. Deterministic acceptance groups in `tests/test_voice_consumer.py` and `tests/test_voice_integration.py`; `numpy` added as an explicit runtime dependency for the mask plane.
- Add the voice event schema drift gate (PR #23): `scripts/export_voice_contracts.py --check` runs in CI and fails the build when the exported voice contracts drift from the committed schema.

### Fixed

- Harden the computer-use runtime after whole-branch review: reauthorize deadlines and approvals after fresh observation, require passing non-pixel business evidence for external commits, validate original replay targets, fail closed on unavailable replay assertions, preserve exact recovery identity and interrupted evidence, and redact durable business evidence. Preserve compatibility latency, explicit retry semantics and benchmark report integrity. Offline verification: 301 passed, 7 skipped; live acceptance remains blocked.
- Real-model acceptance now passes through `fusion-gateway`: the seven-test live integration suite passed 4 consecutive runs (28/28) against `glm-5.3-flash`, covering health, visual grounding, visual-track perception, SOM, masking and Fast/Slow reasoning routing. Live GUI actuation, browser observation and VM readiness remain unexercised; no production or leadership claim.

### Added

- Add deterministic six-class benchmark failure attribution, sanitized regression reproductions and recursive trace/log redaction. Add `benchmark compare` for paired same-model runtime changes or same-runtime model changes, with Wilson and paired-bootstrap intervals, latency/token deltas and a release gate that fails closed on missing safety evidence, violations or regressions. Offline tests pass; real-model repeated acceptance remains blocked by `401 Invalid API key` and is not claimed.
- Add `DesktopAgent.execute_declarative_plan()` for explicitly allowlisted serialized `ActRequest` operations. Arbitrary code, file, network and process execution remain denied; every operation shares the standard action transaction and execution stops at the first non-successful result.
- Add the computer-use verification roadmap documenting measured evidence, live acceptance gaps, upstream blockers and release criteria.
- Add `DesktopAgent.capabilities()` and schema-versioned execution metadata for background read/write, focus requirements, guest AX and idempotency support. Host and guest scope/isolation stay distinct; unavailable or malformed upstream metadata fails closed with `None` values. VM horizontal scroll and host-app focus return explicit non-retryable unsupported-capability errors before dispatch. Real host capability metadata and clean-guest readiness remain blocked by `fusion-executor` #82 and `fusion-autotest` #69; no live background-automation claim is made.
- Add the deterministic benchmark runner, `benchmark run` CLI and generated v1.1.4 stub baseline. The report counts every attempt and includes fingerprints, failure classes and 95% Wilson intervals; it is not a live-GUI score.
- Add schema-versioned immutable Observe/Act contracts, `DesktopAgent.observe()` and tier-specific snapshot TTLs. Targets reject expiry, generation changes and coordinate-space drift.
- Bind `click_by` and the new `click_target` API to deterministic fresh-observation checks. Reject expired targets, driver/window generation changes, AX semantic/geometry drift, coordinate-space changes and changed L3 pixels without dispatching clicks; expose typed stale metadata and `ActResult` status.
- Add fail-closed side-effect policy with HMAC approval tokens, verb allowlists, L3 commit handoff and policy audit/metrics. Approval binds action identity, stable target identity, parameters and expiry without recording secrets, signatures, text or sensitive parameters.
- Add structured AX, URL, document/page-state, visual and explicit pixel-fallback postconditions. Conditions share each post-action observation and have bounded waits; business failures override pixel changes and malformed evidence fails closed.
- Add a flock-guarded, atomically persisted action transaction journal. Duplicate requests return durable results, conflicting action identities are denied, interrupted writes require explicit recovery, and unavailable durable outcomes remain non-retryable.
- Add protocol-first browser observation and actions through the official authenticated `fusion-browser-client`. `browser:` task IDs select bounded DOM/AX projection, typed node targets, URL-generation invalidation and serialized client calls; navigation, click and type share the standard freshness, policy, transaction and postcondition path. Unsupported browser writes fail instead of reaching the desktop executor, while unavailable or incomplete protocol evidence records a desktop downgrade. Production L1 still requires upstream viewport/capture coordinate metadata (#46); Python scroll support is blocked by #45; clean installation from a package index is blocked by client publication issue #47.

### Changed

- Route direct coordinate/semantic/human-like clicks, text, keys, scroll, drag and the new `focus_app` API through `DesktopAgent.execute()`. Legacy unbound text defaults to `UNKNOWN` and is denied; callers must explicitly declare reversible text input. Replay GUI writes now use the same execute path, transaction journal and approval policy while retaining frame assertions and keyed replay-ledger compatibility.
- Classify possible-write timeouts, transport loss and unavailable post-action observations as non-retryable `UNKNOWN_OUTCOME` in executor, browser and VM adapters. Reads keep bounded retries, writes never blindly retry, and legacy `ok` is true only for `SUCCEEDED`.

- Adopt the fusion docs-system v1.1 contract (app x developer): add `docs/product-page.md`, `docs/get-started.md`, `docs/api-reference.md`, `docs/config-reference.md`, `docs/architecture.md`, `docs/troubleshooting.md` with 12-key frontmatter, `CHANGELOG.md`, hardened `ci/validate_docs.py`, and a docs validation GitHub workflow.

### Changed

- Add docs-contract frontmatter to `README.md`, `README_CN.md`, `AGENTS.md`, `CLAUDE.md`, `docs/SLO.md`.

## [1.1.4] - 2026-12-21

### Fixed

- `AutotestLoop` fail-closed typed verdict acceptance (issue #20, PR #21): an empty `defects` array no longer maps to `ok=True` by itself. The loop consumes the schema-versioned `fusion-autotest` `vlm_result.json` contract — `ok=True` requires explicit `PASS` with a valid empty defect list and a positive `requirements_count`; `FAIL` maps to `ok=False, match=False`; `ERROR`/`UNKNOWN` stay non-success with status and reason preserved; legacy, missing, malformed, inconsistent, or exit-mismatched results are rejected (exit-code mapping `PASS=0 FAIL=1 ERROR=2 UNKNOWN=3`).

### Changed

- Align `os_agent.__version__`, which had been left at `1.1.2` by the v1.1.3 release commit, with the release version.

## [1.1.3] - 2026-12-12

### Fixed

- `MlxAdapter.health()` false positive (issue #16, found in the Ubuntu 26.04 compat pass, PR #19): `FusionMLXClient.health()` returns `False` on an unreachable endpoint instead of raising, and the adapter discarded that bool — a dead mlx reported healthy to `fusion-osagent health` / preflight. The boolean is now propagated; regression tests in `tests/test_audit0905.py`.
- `ruff format --check .` failure on `AGENTS.md` with ruff >= 0.14 (issue #17, fresh-env drift, PR #19): ruff now formats Python code blocks inside Markdown; the `setproctitle` example is reformatted so old and new ruff both pass, and a `ruff format --check` gate was added to CI.
- Set `asyncio_default_fixture_loop_scope = "function"` in `pyproject.toml` (issue #18, PR #19) to silence the pytest-asyncio deprecation warning and pin the fixture-loop-scope semantics before the upstream default flip.

## [1.1.2] - 2026-12-01

### Added

- Surface interrupted replay steps from `ReplayLedger` (PR #15, crash-evidence per the fault-injection study arXiv 2611.23353): the loader now collects claimed-but-never-done seqs (`interrupted()` accessor); both replay loops log a WARNING naming them and record `report.meta["interrupted_seqs"]` on resume. Resume semantics unchanged — steps still re-execute; only the concealment is removed.

## [1.1.1] - 2026-12-01

### Added

- Response-level retry in `MlxAdapter.chat_json` for unparseable VLM replies (the fusion-core v0.16.0 pattern, adopted after fusion-cowork #681 and fusion-k12-teacher #48): retried up to `OSA_CHAT_JSON_RETRIES` times (default 2, `0` disables) with a warning per failed attempt; exhaustion still returns `None` (D5 fail-loud contract unchanged).
- New `OsaConfig` knob `chat_json_retries` (env `OSA_CHAT_JSON_RETRIES`) and its `docs/config-reference.md` entry.

## [1.1.0] - 2026-11-26

### Changed

- Promote the release version from `1.1.0rc6` to `1.1.0` after a long-parked release-candidate stage (issue #12).
- Align the `os_agent.__version__` package constant, which had drifted to `1.1.0rc1`, with the release version.

## [1.1.0rc3] - 2026-10-29

### Fixed

- Reassign the `serve-metrics` default port 9100 -> 11571 to avoid the node-exporter collision (issue #6).

## [1.1.0rc2]

### Changed

- Release housekeeping (version bump).

> Earlier release history is tracked in git history and GitHub Releases.
