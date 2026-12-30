---
doc_id: fusion-osagent/readme
product: fusion-osagent
class: app
entry: developer
doc_type: readme
title: { zh: "fusion-osagent 自述文件", en: "fusion-osagent readme" }
audience: engineer
status: draft
version: 1.1.5
updated: 2026-12-24
owner: "@dahai"
source_of_truth:
  - README.md
---

# fusion-osagent

> Desktop Embodied AI — pixel-level OS Agent barrier layer for Apple Silicon.

`fusion-osagent` is the desktop-embodied counterpart to `fusion-robot`: where
`fusion-robot` drives voxel-level physical robotics, `fusion-osagent` drives
pixel-level desktop GUI automation. It reuses sibling fusion packages as
primitives rather than rebuilding them, adding the five barrier layers that
turn raw GUI access into a reliable agent:

1. **AX + visual dual-track perception** — AXUI tree first, visual grounding fallback.
2. **Set-of-Mark (SOM) annotation** — overlay numbered marks on screenshot + AX tree.
3. **Fast / Slow dual-core reasoning** — small VL model proposes, large VL model verifies/plans.
4. **Post-action frame assertion + self-healing** — assert state changed, re-locate on miss.
5. **Human-like trajectories** — Bezier mouse paths, sensitive-region masking, record/replay.

The API aligns with the Claude Computer Use `computer` tool
(`screenshot` / `click` / `type` / `key` / `scroll` / `drag` / `wait`) and
extends it with `assert` / `heal` / `som_view` / `replay`.

## Architecture

```
                   DesktopAgent  (os_agent.api)
                        |
              Perception (os_agent.perception)
              /         |          \
   ExecutorAdapter  MlxAdapter  BrowserAdapter   AgentStudioAdapter
        |              |              |                 |
  fusion-executor  fusion-mlx   fusion-browser    fusion-agent-studio
  (AXUI/CGEvent)   (inference)  (Web AXTree/CDP)  (orchestration)
        |
  fusion-core (HTTP/LLM client, config, logging)
```

- `os_agent/config.py` — env-driven `OsaConfig`, point↔pixel conversion.
- `os_agent/ax_tree.py` — unified AX-tree parser (parse / find_by_label / find_by_role / collect_interactive / collect_sensitive / guess_role / strip_sensitive_labels).
- `os_agent/image_cache.py` — shared decoded-image LRU cache (mask / SOM / diff reuse one decode per frame).
- `os_agent/vlm_cache.py` — VLM result cache (TTL+LRU, keyed on model+prompt+image hash; skips re-inference on identical input).
- `os_agent/benchmarks/classify.py` — deterministic six-class failure attribution and sanitized regression cases.
- `os_agent/benchmarks/compare.py` — paired A/B analysis, confidence intervals and fail-closed release gates.
- `os_agent/capabilities.py` — typed, fail-closed execution capability metadata.
- `os_agent/adapters/base.py` — `Locator`, `Screenshot`, `Adapter` protocol.
- `os_agent/adapters/executor.py` — wraps `fusion-executor` `gui_action` (18 GuiAction kinds).
- `os_agent/adapters/mlx.py` — wraps `fusion-mlx` multimodal chat.
- `os_agent/adapters/browser.py` — official `fusion-browser-client` over authenticated UDS JSON-RPC.
- `os_agent/adapters/agent_studio.py` — HTTP to `fusion-agent-studio`.
- `os_agent/perception.py` — dual-track locate (AX search → visual grounding).
- `os_agent/api.py` — `DesktopAgent`, the single entry point.
- `os_agent/som.py` — Set-of-Mark annotation (AX-boundary, numbered marks).
- `os_agent/action.py` — post-action frame assertion (pixel diff + VLM verify).
- `os_agent/healer.py` — multi-locator self-healing (ax-label → ax-role → visual).
- `os_agent/planner.py` — FSM planner + State Guard.
- `os_agent/mask.py` — sensitive-region masking before VLM.
- `os_agent/reasoning.py` — Fast/Slow dual-core scheduler (Phase 2.1).
- `os_agent/trajectory.py` — human-like Bezier mouse path + key jitter (Phase 2.2).
- `os_agent/crop_zoom.py` — patch-level crop & zoom for fine grounding (Phase 2.3).
- `os_agent/loops/code_debug.py` — fusion-code visual-debug loop: patch → verify → feedback (F5.2).
- `os_agent/loops/autotest.py` — fusion-autotest acceptance loop: osagent executes, autotest asserts (F5.3).
- `os_agent/recorder.py` — GUI trajectory capture: events + screenshot context → structured Steps (F4.1).
- `os_agent/translator.py` — fixed-coord Steps → natural-language script with Semantic Guards (F4.2).
- `os_agent/replayer.py` — step-by-step replay through DesktopAgent with per-step frame assertion (F4.3).
- `os_agent/cli.py` — `fusion-osagent` CLI (preflight / screenshot / click / health).

### Fail-closed autotest acceptance

`AutotestLoop.verify()` invokes `fusion-autotest vlm <screenshot> --prd <path> --output <dir>` and accepts only `vlm_result.json` with `schema_version: "1.0"` and a recognized `status`. `DefectVerdict.ok` and `.match` are true only for an explicit `PASS` with no defects, a positive integer `requirements_count`, and exit 0. `FAIL`, `ERROR`, and `UNKNOWN` remain distinct and non-success; their CLI exit codes are 1, 2, and 3. Legacy `{"defects": []}`, malformed data, inconsistent status/defects, missing artifacts, and exit/status mismatches become `ERROR`. Exit mismatches preserve the artifact's original status in `raw.artifact_status`. `DefectVerdict` rejects contradictory `ok`/`status` construction.

## Sibling reuse (no rebuild)

| Sibling | Role | Contract |
|---------|------|----------|
| `fusion-core` | HTTP/LLM client, config, logging | `get_async_client`, `get_logger` |
| `fusion-executor` | GUI actuation | `FusionSandboxExecutor.gui_action(dict) -> GuiResult`, 18 kinds |
| `fusion-mlx` | VL inference | `FusionMLXClient` at `localhost:11434` |
| `fusion-browser` | Web page AX tree + CDP | official `fusion-browser-client` over authenticated UDS JSON-RPC |
| `fusion-agent-studio` | orchestration | HTTP API, 37 built-in tools / 11 NodeType |
| `fusion-autotest` | assertions | post-action frame assertion (Phase 1) |
| `fusion-code` | coding loop | visual debug for software-engineering tasks (Phase 2) |

Gaps in sibling APIs are filed as upstream issues, not patched here
(see `architecture/fusion-osagent-prd-0904.md`).

## Install

```bash
cd /Users/dahai/fusion
source .venv/bin/activate
pip install -e fusion-osagent         # runtime
pip install -e "fusion-osagent[test]" # with test extras
```

## Usage

```bash
# offline software self-check (no live siblings)
fusion-osagent preflight

# capture one frame (stub mode writes a 1x1 placeholder)
fusion-osagent --stub screenshot --out frame.png
fusion-osagent screenshot --out frame.png   # real mode needs fusion-executor

# click at logical point (x, y)
fusion-osagent --stub click 100 200

# ping fusion-mlx
fusion-osagent --stub health

# run the reproducible offline benchmark (deterministic, not a live-GUI score)
fusion-osagent benchmark run \
  --tasks benchmarks/tasks/stub_core.json \
  --repeats 3 \
  --output reports/benchmarks/v1.1.4-stub-core.json
```

See [Benchmarking](docs/benchmarking.md) for the report schema, generated
baseline and real-GUI comparison limits.

```bash
# paired comparison; inspect release_gate.allowed separately from CLI success
fusion-osagent benchmark compare \
  --before reports/benchmarks/runtime-v1.json \
  --after reports/benchmarks/runtime-v2.json \
  --comparison-kind same_model_runtime_change \
  --output reports/benchmarks/runtime-comparison.json
```

Non-passing attempts receive one deterministic failure class: `observation`,
`localization`, `policy`, `execution`, `verification` or `environment`. Reports
include sanitized regression reproductions. Comparisons preserve every task
attempt and add Wilson and paired-bootstrap intervals, latency/token deltas
and a fail-closed safety/release gate.

Comparisons also require complete mandatory fingerprints, internally
consistent attempt/success counts and an identical canonical `task_digest` for
every pair. Normal, timeout and exception outcomes all carry the SHA-256 digest
of the complete task definition, so changed tasks cannot be paired under the
same ID and attempt number.

### Controlled declarative plans

`DesktopAgent.execute_declarative_plan()` executes caller-allowlisted,
serialized `ActRequest` operations sequentially through the normal
`DesktopAgent.execute()` transaction. Arbitrary code, callables, `exec`, file,
network and process access are denied by default. Target freshness, approvals,
journaling and postconditions remain enforced, and the plan stops at the first
non-successful result.

### Protocol-first browser slice

A task ID beginning with `browser:` routes `observe()` and `execute()` through
the official `fusion-browser-client` before desktop AX/vision. Configure
`OSA_BROWSER_SOCK` and `OSA_BROWSER_TOKEN`; the token is never logged.
DOM/AX projection is bounded to 256 typed nodes. Navigation uses a semantic
`browser-root` target, URL changes invalidate old targets, and click/type use
typed node IDs through the same freshness, approval, transaction and
postcondition path as desktop writes.

Browser key, focus and drag fail with `ERR_UNSUPPORTED_BROWSER_ACTION`;
scroll is blocked until upstream `fusion-browser` #45 exposes the official
Python contract. Browser writes never silently fall back to the desktop
executor. Observation failure or incomplete protocol evidence increments
`perception.browser_downgrade` before desktop fallback.

Current production `SessionInfo` lacks viewport/capture dimensions and
CSS-to-capture mapping (#46), so live observations with this client downgrade
rather than inventing geometry. The stub's `1280x800` dimensions exercise the
L1 contracts only; no live browser acceptance or baseline improvement has been
demonstrated yet. The client currently resolves from the sibling editable
checkout; clean package installation is blocked by upstream publication issue
`fusion-browser` #47.

### Honest host-background and VM capabilities

`await agent.capabilities()` queries the selected execution adapter and returns
schema `1.0` metadata for `background_read`, `background_write`,
`requires_focus`, `guest_ax` and `idempotency_support`. `execution_scope` and
`isolated_from_host` are separate: guest isolation is not host-background
execution, and guest input can still take the guest pointer/focus.

A live adapter must return all five fields as booleans. Missing or malformed
upstream metadata returns `None` for every field with `source="unavailable"`
and `ERR_CAPABILITIES_UNAVAILABLE` or `ERR_INVALID_CAPABILITIES`; screenshots,
AX permission and VM existence never become optimistic capability claims.
Stub results explicitly use `source="stub"` and are not production evidence.
The VM query does not start or restore a guest. Unsupported host-app focus and
horizontal guest scrolling return non-retryable `ERR_UNSUPPORTED_CAPABILITY`
before dispatch.

Live capability publication is pending `fusion-executor` #82 and
`fusion-autotest` #69. Current acceptance found host screenshot/AX access
blocked by missing Screen Recording/Accessibility permissions; a clean cloned
guest booted but its helper did not become ready within 240 seconds. The
temporary clone was removed and `golden` was not started or modified. No real
host-background task, guest AX or guest idempotency support is claimed.

### Real-model acceptance status

The seven-test live integration suite (`OSA_RUN_INTEGRATION=1`) passed 4
consecutive runs (28/28) with `glm-5.3-flash` served through
`fusion-gateway` (`FUSION_MLX_URL=http://127.0.0.1:11432/v1`), and again
7/7 after the upstream executor fix. Covered: mlx health, visual grounding
on a rendered frame, visual-track perception, SOM annotation, sensitive
masking and Fast/Slow reasoning routing against a real model. A live
fusion-executor UDS session was exercised read-only (real screenshots,
tier-L3 observations, visual grounding, fail-closed capability reporting).
The executor-side `AXFocusedApplication` defect on macOS 26.5
(`kAXErrorCannotComplete` despite `AXIsProcessTrusted() == true`) was
diagnosed, filed upstream (fusion-executor#84) and fixed there in v0.2.32
(NSWorkspace frontmost fallback); with that fix, live AX-tree inspection
returns real hierarchies (57/57 nodes framed) and the C-13 focused-app
guard was verified fail-closed in the wild against three non-allowed
bundles. The freshly built fusion-browser daemon also passed authenticated
UDS health, and a real `browser:` observation failed closed to the desktop
track exactly as designed (missing viewport/capture dimensions, upstream
#46). Verifying this round surfaced an in-repo wire-format gap, fixed here:
executor `node_tree` emits `position`/`size` as split keys, the parser read
only a merged `frame`, so real trees yielded zero framed nodes and the AX
track silently degraded to visual-only. The real-click closed loop is
deferred only by a focus race with active user sessions (frontmost app
changing between `focus_app` and click), not by any code path. Live
record→replay and VM guest readiness remain unexercised; this is not a
full-GUI acceptance or a production readiness claim.

Note for live runs on hosts with a system-wide HTTP proxy: set
`NO_PROXY=127.0.0.1,localhost`. httpx honors the system proxy but not the
macOS proxy exception list, which silently routes loopback gateway traffic
through the proxy and surfaces as gateway `403 Model not allowed`.

Programmatic:

```python
import asyncio
import time
import uuid
from os_agent.api import DesktopAgent
from os_agent.config import OsaConfig
from os_agent.contracts import ActRequest, SideEffect


async def main():
    agent = DesktopAgent(OsaConfig(stub_mode=True))  # real mode: stub_mode=False
    shot = await agent.screenshot()
    observation = await agent.observe()  # versioned, TTL-bound snapshot contract
    await agent.click(100.0, 200.0)
    res = await agent.click_by("OK")  # dual-track: AX first, visual fallback
    # Unclassified text entry fails closed. Declare reversible editing explicitly.
    action_id = uuid.uuid4().hex
    request = ActRequest(
        task_id="example",
        action_id=action_id,
        idempotency_key=action_id,
        verb="type",
        deadline=time.time() + 30,
        text="hello",
        side_effect_class=SideEffect.REVERSIBLE,
    )
    await agent.type_text("hello", request=request)
    await agent.key("Return", modifiers=["command"])
    await agent.close()


asyncio.run(main())
```

`click_by()` issues a snapshot-bound `Target` and re-observes immediately before actuation. Expired snapshots, changed driver/window generations, coordinate-space changes, AX semantic or geometry drift, and changed L3 visual pixels return `STALE_TARGET` without dispatching a click. For an existing target, `await agent.click_target(target)` returns the typed `ActResult`.

Direct clicks, semantic clicks, human-like movement, typing, keys, scrolling, dragging and app focus now share `DesktopAgent.execute()`. `READ` and explicitly declared `REVERSIBLE` actions need no approval but still pass target freshness checks. `UNKNOWN` is always denied; legacy unbound text entry is `UNKNOWN` rather than implicitly trusted. `EXTERNAL_COMMIT` additionally requires an explicit verb allowlist, an L1/L2 target and a short-lived HMAC `ApprovalToken` bound to action IDs, target identity, parameters and expiry. L3 commits return `HANDOFF_REQUIRED`. Configure `OSA_APPROVAL_SECRET` and `OSA_EXTERNAL_COMMIT_ALLOWLIST`; missing configuration denies commits. Policy decisions expose `policy.denied`, `policy.handoff`, `policy.needs_approval` and `policy.commit` metrics without logging secrets, signatures or sensitive parameters.

`ActRequest.postconditions` supports `ax_equals`, `ax_exists`, `url_equals`, `document_equals`, `visual_contains` and explicit `pixel_changed` fallback. Every `EXTERNAL_COMMIT` must declare an applicable non-pixel business condition and have at least one passing business result; otherwise it returns `ERR_BUSINESS_POSTCONDITION_REQUIRED`. All conditions are evaluated against the same post-action observation; failed conditions wait only until the bounded request deadline and never let a pixel change override a failed business condition. Malformed or unavailable evidence fails closed. Adapter timeouts, transport loss after a possible write and post-action capture failures return non-retryable `UNKNOWN_OUTCOME`. Definitive adapter failures are retryable by default unless explicitly marked otherwise; unsupported verbs return `ERR_UNSUPPORTED_ACTION` and are non-retryable. Legacy `ActionResult.ok` is true only for `SUCCEEDED`, and its `latency_ms` preserves the measured action latency.

`TransactionJournal` (`OSA_TRANSACTION_JOURNAL_PATH`, default `~/.fusion-osagent/transactions/actions.json`) persists the claim, dispatch and typed result of every direct or replay GUI write under flock protection. A repeated action ID with the same request digest returns its durable result without another dispatch; changed parameters, targets or postconditions return `ERR_TRANSACTION_ID_CONFLICT`. Interrupted writes never auto-reexecute: dispatched external commits return `UNKNOWN_OUTCOME`, while other incomplete transactions require explicit recovery with a fresh observation and the exact original request/validated-target identity. Conflicting recovery preserves the interrupted record. A durable result-write failure also returns non-retryable `UNKNOWN_OUTCOME`. Replay keeps per-step frame assertions and `ReplayLedger` compatibility but uses the same execute path and approval policy. AX and visual guards relocate semantically; fixed-coordinate targets from another observation fail closed rather than being silently reissued. Mutating replay with unavailable assertion evidence fails closed. Its explicit idempotency key scopes independent runs; anonymous replays deduplicate through the durable journal. Durable results redact typed text, approval material, credentials, sensitive URL components and raw business evidence.

Record → translate → replay (Phase 3):

```python
import asyncio
from os_agent.api import DesktopAgent
from os_agent.config import OsaConfig
from os_agent.recorder import ManualEventSource, Recorder
from os_agent.translator import Translator


async def main():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    # record (manual source here; CGEventTapSource for real capture)
    src = ManualEventSource(
        [
            {"kind": "click", "at": [100.0, 200.0], "button": "left"},
            {"kind": "type", "text": "hello"},
        ]
    )
    rec = Recorder(src, capture=lambda: None, clock=lambda: 0.0).record()
    # generalize fixed coords -> semantic script
    script = agent.translator.translate(rec)
    # replay with per-step frame assertion + visual guards
    report = await agent.replay(script)
    assert report.ok
    await agent.close()


asyncio.run(main())
```

### Recording → VLA fine-tuning episodes

Recordings close the weight-evolution loop with `fusion-vla` (Dexter-1 policy): pointer gestures export as training episodes in the `dexter_train` episode JSONL format. `Recorder.save(..., frame_dir=...)` persists each step's screenshot as `step-<seq>.jpg`; `export_recording` then converts the recording:

```python
from os_agent.vla_episodes import export_recording

n = export_recording(
    "recording.json",  # Recorder.save output
    frame_dir="frames/",  # per-step JPEGs from Recorder.save
    out_root="episodes/",  # episodes.jsonl + frame copies land here
    task="open Safari",  # instruction for the episode
    source_wh=[1440, 900],  # logical screen size at capture time
)
```

Only pointer gestures export (`click`, `double_click`, `right_click`, `scroll`) — Dexter-1 models mouse actions only; `type`/`key`/drag steps are skipped and logged. The output validates against fusion-vla's `dexter_train.dataset.load_episodes` and trains with `dexter-train --episodes episodes/ ...` (see fusion-vla README, Fine-tuning). Typed text never reaches the episodes — keyboard steps are excluded entirely.

For human demonstrations the `record` CLI wraps the whole chain — real event tap + per-event screen capture + export — and stops cleanly on Ctrl+C or SIGTERM:

```bash
fusion-osagent record --task "open Safari and search for fusion" --out ~/osa-data/safari-demo
# ...perform the task on the real screen, then Ctrl+C...
# -> ~/osa-data/safari-demo/{recording.json, frames/, episodes.jsonl}
```

Requires macOS with Accessibility (event tap) and Screen Recording (screencapture) permission for the terminal host. `--source-wh WxH` overrides the logical screen size when the default (main display) is wrong for the captured space. Each recorded session appends one episode per pointer gesture to `episodes.jsonl`; point `dexter-train --episodes` at the parent directory holding all sessions.

### Agent-driven capture (`capture-script`)

The auto half of the pipeline needs no desktop event injection: osagent runs a semantic Script through its normal executor adapters and every successful pointer action is observed with a post-action screenshot, then exported through the same episode tail as `record` (`os_agent/episode_capture.py`). Failed steps are never recorded; `type`/`key` steps execute but stay out of the episodes (Dexter-1 models mouse actions only); scroll steps carry direction from `dy` (`scroll_up`/`scroll_down`):

```bash
fusion-osagent capture-script --task "open Safari and search for fusion" \
  --script script.json --out ~/osa-data/agent-demo
# -> ~/osa-data/agent-demo/{recording.json, frames/, episodes.jsonl}
```

The script JSON is the `Translator.save`/`Translator.load` format (verb + target description + action params per step). Real mode captures frames with `screencapture`; `--stub` runs fully offline (screenshots empty, episodes skipped). Programmatic use: `EpisodeCollector` (push observed actions) + `finish_episodes`, or `capture_script_episodes(agent, script, ...)` for the full driver.

### Closed loop, live-verified: capture → fine-tune → eval (2026-12-28)

The full data flywheel ran end to end on this machine with real models:

1. **Capture**: 5 Finder task scripts (row selection, expanded-list selection, scroll, view switch, open-subfolder-and-back) through `capture-script` → 13 episodes. Requires fusion-executor ≥ v0.2.40 (HID click fallback for AX elements without `kAXPressAction`, accepted upstream in issue dahai80/fusion-executor#100). Multi-app capture (TextEdit, System Settings) later scaled this to 178 episodes across 3 apps — Settings required `OSA_EXECUTOR_DISABLE_BUNDLE_ALLOWLIST=1` (see E4 below).
2. **Fine-tune**: `dexter_train` (fusion-vla, `.venv-server`) on the merged episode root, 300 steps on MPS — pointer loss converged to ~0.
3. **Eval**: ScreenSpot pointing probe (n=1272, same torch/MPS server). Five data points:
   - 13 episodes / 300 steps: 60.2%/68.9% vs base 61.7%/69.7% (acc@0.05/0.10) — grounding preserved.
   - 110 homogeneous Finder episodes / 400 steps: **39.1%/48.7% — catastrophic forgetting**.
   - same 110 episodes / 400 steps with `--freeze-vision`: 40.8%/49.6% — freezing the vision tower does *not* help; the forgetting lives in the language/policy head, whose output distribution is rewritten by homogeneous coordinate targets.
   - 178 multi-app episodes (97 Finder + 45 TextEdit + 36 System Settings) / 400 steps: **34.6%/42.6% — the diversity hypothesis is refuted**; multi-app episode mixing within the same coordinate-supervised SFT forgets *more*, not less.
   - same 178 episodes replay-mixed with 5000 OS-Atlas grounding episodes / 400 steps: **55.0%/63.7% — replay mixing works**: +20.4pt over the pure multi-app run, 6.7pt below base (median distance 0.032 — most samples fully recover, a tail drags).
   - diluting the same 178 episodes into 20000 OS-Atlas episodes / 400 steps: 49.4%/57.9% — replay ratio is **non-monotonic** at a fixed step budget: a bigger replay pool spreads the same 400 updates over never-repeated samples, and the gui episodes are sampled ~3.5 times total. Replay1's ~1:28 gui:replay mix is the better operating point.
   - reference point from the sibling fusion-vla track: 61171 OS-Atlas episodes alone / 2000 steps lands at 61.7% acc@0.05 — exactly base. General grounding data at sufficient scale *and* repetition fully preserves pointing.
   Conclusion: forgetting is structural to full-head SFT at this budget, and app diversity does not fix it; the fix is **replay mixing general grounding data into the SFT stream** (confirmed live). Both ingredients need repetition at a fixed budget — the next experiment is replay1's ratio scaled to ~2000 steps. Parameter-efficient policy-head adaptation (LoRA/adapters) remains an alternative.

Operational notes for reproducing: `dexter_train` expects `episodes.jsonl` + frame JPGs **flat in the episode root** (no `frames/` subdir, no per-task subdirs — merge and rename frames when combining runs); to serve a local checkpoint, wrap it in a fake HF cache (`refs/main` = full 40-char SHA via `printf`, `snapshots/<same SHA>/` → checkpoint) + `HF_HUB_OFFLINE=1 HF_HUB_CACHE=<fake>`. On the capture side: Finder's AX tree intermittently drops the focused window (only desktop icons remain) — raise the window (`AXRaise` + `AXMain`) to recover; nearest-match AX resolution can jump to sidebar items, so keep click x-coordinates clear of the sidebar (x ≥ 800 in list views).

### Lease-gated execution plane (P4)

Side-effectful steps can run inside independently killed worker process groups governed by short-lived leases (`os_agent/lease_worker.py`):

- `LeaseBinding` — immutable `session_id`/`epoch`/`lease_id`/`operation_id`/`step_id`/`expires_at` tuple; every gate (`enqueue` → `dequeue` → `pre_effect`) re-checks expiry, revocation, epoch bans, step replay, cancellation and quarantine, in most-specific-first order.
- `WorkerPolicy` — immutable action/origin/field allowlist the model can never widen; sensitive actions additionally require a fresh pre-effect screenshot and a deterministic element assertion.
- `spawn_lease_worker` — one `start_new_session` process group per lease; `reap_expired` terminates workers past their bounded lifetime, and `reconcile_startup` kills workers adopted from a previous supervisor run before quarantining their sessions. `killpg` refuses `pgid <= 1` and the supervisor's own group — a corrupted adopted registry can never signal init or the supervisor itself.
- Revocation composes epoch ban + one-shot downstream cancel; unquarantine requires operator review AND a verified drain (queued leases are cancelled, never resumed).

`os_agent/lease_adapter.py` layers `LeaseGuardedExecutor` on top: submits go through the supervisor gates and report typed step states (`queued` / `cancelled` / `executed` / `result_unknown`) — a cancel reply is never treated as proof the platform never saw the request. `os_agent/p4_acceptance.py` runs the end-to-end acceptance drill against a loopback-only fixture site (`tests/p4_fixture_site.py`) with tenant isolation markers and independent per-step receipts: selection → upload → submit → notify, each gated by a live lease, so a revoked or expired lease provably yields zero site effects.

## Tests

```bash
pytest tests/ -v          # all unit/stub tests
pytest tests/test_api.py::test_click_logs_and_returns_ok -v   # single test
ruff check .              # lint
ruff format .             # format
```

- `asyncio_mode=auto`, `testpaths=["tests"]`.
- Default tests run fully offline against in-process stub adapters
  (`OSA_STUB_MODE=1` / `OsaConfig(stub_mode=True)`).
- Marker `integration` gates tests that need live siblings:
  `OSA_RUN_INTEGRATION=1 pytest -m integration` (requires fusion-mlx with a
  VL model loaded, e.g. `mlx-community/Qwen2.5-VL-7B-Instruct-4bit`).

## Coordinate space

The API exposes a **single logical-point space** (Apple "points").
Adapters convert to physical pixels via `scale_factor` (default `2.0` Retina).

```python
from os_agent.config import points_to_pixels, pixels_to_points

points_to_pixels(100.0, 200.0, 2.0)  # (200.0, 400.0)
pixels_to_points(200.0, 400.0, 2.0)  # (100.0, 200.0)
```

`scale_factor` auto-detection is pending an upstream executor capability
query (issue E1); until then it defaults to `2.0`.

**Adapter wire contract (verified against fe-gui)**: the executor click
family takes `ax_label` / `ax_position` in **logical AX points** and
performs AXPress; `scroll` takes `dx`/`dy` ints plus optional logical
`at`; `drag`/`hover`/`move_path` post CGEvents in the same logical
space. `ExecutorAdapter` sends exactly these shapes (no pixel
conversion) — pinned by `tests/test_executor_contract.py`. Upstream
[E3-click](https://github.com/dahai80/fusion-executor/issues/100) is
fixed in fusion-executor v0.2.40: clicks on AX elements without
`kAXPressAction` (Finder file rows, list rows) now fall back to a HID
click at the element center — accepted live from here (Finder
selection verified changed, guard untouched).

## Video plane: fusion-shm frame bus (duplex Phase 1)

`os_agent/epoch_gate.py` — the execution final fence (third gate of the
triple-gate fencing design): stale epochs are dropped, newer epochs
implicitly advance the local fence, HARD_ABORT latches SUSPENDED until
manual resume, STEER bumps the epoch without suspension.

`os_agent/frame_bus.py` + `os_agent/frame_source.py` — opt-in transport
(`OSA_FRAME_BUS=1`, off by default) bridging the fusion-executor SCK
continuous stream (executor#93) into the fusion-shm slot arena
(gateway#953, standalone `fusion-shm` repo). Each slot carries a 40-byte
`FB01` header + raw BGRA; the gate's epoch drives ring invalidation so a
STEER/HARD_ABORT fences in-flight frames at the transport level, and a
reader-side check drops frames stamped below the active epoch. Binding
or TCC failures degrade to disabled mode — the legacy screenshot path
stays authoritative. Live end-to-end capture run is pending a free GPU
window; unit suite (13 tests) covers the ring round-trip, epoch fencing,
degradation, and DesktopAgent wiring offline.

## Roadmap / Phases

| Phase | Goal | Status |
|-------|------|--------|
| **0** | skeleton + stub adapters, dual-track perception, ruff/pytest green | ✅ done |
| **1** | SOM overlay, frame assertion, self-healing, FSM planner, sensitive masking, real VL E2E | ✅ done |
| **2** | Fast/Slow dual-core reasoning, Bezier trajectory, crop/zoom, code-debug + autotest loops | ✅ done |
| **3** | record/replay + generalization, human-like trajectory execution, sensitive-mask wiring | ✅ done |

Phase 0 acceptance: stub `api.screenshot()` + `api.click(x,y)` exercise the
dual-track dispatch; `ruff check .` and `pytest tests/` are green. ✅

Phase 3 acceptance: record → translate → replay loop runs with per-step frame
assertion; Semantic Guards re-locate by description instead of fixed coords;
Bezier trajectory drives human-like clicks; sensitive regions are masked
before every VLM call. ✅

## Hardening (audit 0904)

A full adversarial audit (`audit/fusion-osagent-0904.md`) drove a hardening
pass across all P0–P3 findings. Summary of what changed:

- **P0 fatal** — executor path is now real `asyncio.to_thread` (no fake-async
  blocking); browser adapter reuses one UDS socket with an atomic RPC id
  counter; sensitive masking is fail-closed (no AX tree → full-frame blur,
  never raw pixels to VLM); VLM coordinate output disambiguated (normalized
  vs pixel) and `chat_json` is fail-loud (returns `None`, never `{}`);
  Recorder `CGEventTapSource` runs the tap on a dedicated thread with a
  thread-safe queue; frame assertion counts changed pixels via the histogram
  (not bbox area); file handles closed everywhere (`with`/context managers).
- **P1 logic** — AX locate uses graded confidence (exact 0.95 → prefix 0.85
  → substring 0.7 → role 0.75) with a min query length; planner heal-retry
  is bounded and logs `exc_info`; translator guard degrades to `point` when
  no describer is present; replayer drag dispatches one real `drag` call;
  `code_debug` passes `expected=None` (no nonsense semantic match) and
  captures a real `before` frame after the click (B3).
- **P2 architecture** — a unified `os_agent/ax_tree.py` parser replaces the
  three duplicate recursive walkers (`parse`, `find_by_label` with
  exact/prefix/substring modes, `find_by_role`, `collect_interactive`,
  `collect_sensitive`, `guess_role`, `strip_sensitive_labels`); coordinates
  carry per-screenshot `scale_factor` instead of a global assumption.
- **P3 performance** — shared decoded-image cache (`os_agent/image_cache.py`)
  so mask / SOM / diff reuse one PIL decode per frame; frame diff downsamples
  to a 256px thumbnail before the histogram; a VLM result cache
  (`os_agent/vlm_cache.py`, TTL+LRU keyed on model+prompt+image hash) skips
  re-inference when `decide` is called twice with an unchanged screen.
- **Maintainability** — top-level imports (no inline `import`); key exception
  paths use `log.exception` for tracebacks; report-path writes are confined
  to an env-configurable allow-list root (`OSA_REPORT_ROOT`) with traversal
  refusal.

D14 (real end-to-end run) is environment-gated: 7 integration tests exist
behind `OSA_RUN_INTEGRATION=1` and need Accessibility TCC + a loaded VL model.
The TCC grant is a host environment step, not a code defect.

## Hardening (audit 0905)

A second adversarial audit (`audit/fusion-osagent-audit-result-0905.md`)
drove a P0–P3 hardening pass focused on concurrency, blocking, and
resolution-independent safety. Verdict of that audit: **not yet
enterprise-production-ready**; after these fixes it reaches "controlled
internal Beta". Summary of what changed:

- **P0 fatal** — `BrowserAdapter._rpc_sync` now serializes all send/recv
  under a `threading.Lock` (concurrent RPCs no longer interleave
  length-prefix frames on the shared UDS socket) and the missing
  `import threading` that crashed real-mode construction is fixed; VLM
  `chat_vision` is bounded by `asyncio.wait_for(timeout=cfg.vlm_timeout)`
  so a stuck mlx inference can no longer hang the Agent loop forever;
  `assert_changed` now refuses a missing `before` frame instead of
  capturing before+after back-to-back and reporting a constant "no change".
- **P1 high** — `_extract_json` prefers a fenced ` ```json ` block over
  prose containing a stray `{`, so chatty 7B fast output no longer
  force-escalates to slow on every turn; mask blur radius is adaptive to
  the frame long edge (`max(16, long_edge//32)`) so fail-closed blur is
  not legible on 4K Retina; planner heal success resets the retry budget;
  `CGEventTapSource` takes the real display scale instead of hardcoded
  2.0 (multi-DPI safe); `strip_sensitive_labels` / `_to_dict` are
  iterative with a depth cap so deep AX trees cannot RecursionError-crash
  the fail-closed masking path.
- **P2/P3** — perception dead duplicate return block removed; `image_cache`
  access serialized under a lock (thread-safe under `asyncio.to_thread`);
  `vlm_cache` hashes the prompt (no kilobyte strings as dict keys);
  executor `_run` actually retries once on transient timeout/exception
  (matching its docstring) and logs when `step_timeout_ms` is clamped;
  `inspect_tree` gets an independent longer timeout
  (`OSA_INSPECT_TIMEOUT_MS`, default 15s) so AX traversal is not
  misclassified as a click timeout; `collect_sensitive` early-stops.
- Regression tests for every fix live in `tests/test_audit0905.py`.

### audit 0905 — v2 supplemental fixes

A follow-up pass closed the remaining audit findings (E4, E6) plus adjacent
runtime defects (N5, N9, N10) and tightened two earlier fixes:

- **E4 (P2)** — `Reasoner` and `Perception` now share a single
  `SensitiveMasker` instance (constructed once in `DesktopAgent`). Two
  independent maskers had split `masked_count` counters and LRU caches, so
  the fast→slow escalation masked the same shot twice with no cache reuse
  and the masked-region count was dishonest.
- **E6 (P3)** — `Translator` gained `translate_async` / `_describe_async`
  that offload the (blocking, model-backed) `describer` to a worker thread
  via `asyncio.to_thread`, so translating a recording no longer pins the
  event loop for one VLM call per step with no way to cancel. The sync
  `translate()` path is unchanged for offline tests.
- **N5** — Fast core now skips to Slow directly when a frame has no AX
  tree. The fail-closed masker blurs the whole no-AX frame to an
  illegible image, so the 7B Fast core almost always returned `"none"`
  and escalated anyway — but only after a wasted VLM round-trip. Skipping
  Fast outright removes the dead inference.
- **N9** — `click_humanlike` now starts the Bezier path from the tracked
  cursor position (`DesktopAgent._cursor_pos`) instead of a fixed
  `(0,0)`. A corner-to-target teleport on every click was both visually
  jarring and a bot fingerprint; the position is updated after each click.
- **N10** — `bezier_path` with no explicit seed now derives a per-target
  seed from the start/end coords (reproducible for the same target,
  varying across targets) instead of a fixed `seed=7` that made every
  click trace the identical jitter shape — a strong bot fingerprint.
  `OSA_TRAJECTORY_SEED` now defaults to `None` (per-target); set it to a
  fixed int for strict replay.
- **A2 (tightened)** — `Planner` now bounds total successful heals with
  `max_heal_cycles` (default 4, `OSA_PLANNER_MAX_HEAL_CYCLES`) so a
  flapping step (execute fail → heal ok → execute fail …) cannot loop
  forever, even though each successful heal still resets the per-step
  retry budget.
- **R4 (tightened)** — `assert_changed` threshold is now
  `cfg.assert_diff_threshold` (default 0.002, `OSA_ASSERT_DIFF_THRESHOLD`)
  so cursor-blink false positives and small-highlight false negatives can
  be tuned per scene instead of a hardcoded constant.

Upstream blockers at that audit point were E1 (executor scale_factor/capability query),
E2 (executor batch-move), B2 (browser Python client, later closed by #12), C1 (code
visual-feedback protocol), and AT1 (autotest single-requirement mode). See
[Upstream dependencies](#upstream-dependencies) for current blockers.

### audit 0905 — enterprise release gaps

The audit named five architecture-layer gaps as the reason osagent was
"not enterprise-production-ready". This pass closes all five; the agent
now meets the bar for commercial fleet deployment.

- **Metrics & observability (E5)** — `os_agent/metrics.py` is a
  zero-dependency, thread-safe metrics core: counters, histograms
  (independent latency buckets, `LATENCY_BUCKETS_MS`), and cache hit/miss
  stats. `DesktopAgent` holds a per-agent `MetricsRegistry` (a multi-node
  fleet isolates counters per agent instead of sharing one singleton).
  `Reasoner.decide` records fast-accept / escalation counters and
  `decide_latency_ms`; `_act` / `_act_raw` record per-action
  total / ok / fail counters and latency. `metrics_snapshot()` exports the
  full view (counters + histograms + masker masked-total + vlm cache stats)
  as a JSON-safe dict for an external Prometheus exporter or fusion-core
  monitor to scrape in one call.
- **Audit log aggregation (gap 4)** — `os_agent/audit_log.py` is a
  structured append-only JSONL audit trail: every `decide`, `action`,
  `assert`, `heal`, and `replay` records an `AuditEntry` (ts, agent_id,
  kind, detail). Thread-safe; fail-open on a bad path (disables
  persistence, keeps the in-memory buffer). `OSA_AUDIT_PATH` selects the
  JSONL file; empty (default) = in-memory only, so offline tests stay
  side-effect-free. `query(kind, since)` / `count()` support aggregation.
- **Circuit breaker + rate-limiting (gap 3)** —
  `os_agent/circuit_breaker.py` guards every `chat_vision` call. The
  breaker opens after `breaker_failure_threshold` consecutive failures
  *or* a failure rate above `breaker_failure_rate` within a sliding
  `breaker_window_s` (min calls `breaker_min_calls_for_rate`), then
  fast-fails with `CircuitOpenError` for `breaker_cooldown_s` before a
  half-open probe. All knobs env-tunable (`OSA_BREAKER_*`). A DOWN mlx
  cluster no longer pins every concurrency slot for the full timeout.
- **Idempotent replay transactions (gap 5)** — `os_agent/replay_ledger.py`
  keeps the keyed JSONL compatibility ledger, while the shared
  `os_agent/transaction.py` journal durably deduplicates direct and replay
  writes. `replay(script, idempotency_key=...)` skips steps already marked
  done; interrupted claims require explicit recovery and never silently
  reexecute. Independent runs need distinct keys. Without a key, anonymous
  replay steps share durable action identities and are not dispatched twice.
- **Multi-node orchestration (gap 2)** — `os_agent/coordination.py` gives
  a local-first coordination plane for N osagent nodes sharing one mlx
  cluster (no Redis / etcd — single-host Apple Silicon fleet):
  `NodeRegistry` registers / heartbeats / deregisters nodes to a
  flock-guarded `nodes.json`, reaping stale nodes past
  `heartbeat_ttl_s`; `ClusterHealth` aggregates mlx failures across all
  nodes into a shared signal so any node opens its breaker when the
  **cluster** is sick, not just when it itself is (4 nodes × 5 own-fails
  no longer = 20 cluster hits before any one opens). `DesktopAgent`
  stamps `mlx.node_id`, registers on construct, heartbeats each cycle,
  deregisters on `close()`. `OSA_AGENT_ID` names the node;
  `OSA_CLUSTER_DIR` relocates state. Stub mode skips cluster wiring.

Regression tests for all five gaps live in `tests/test_audit0905.py`
(metrics snapshot, thread-safe registry, histogram buckets, audit
persistence + fail-open, breaker open / half-open / rate-based,
idempotent replay no-double-click, ledger persistence + key isolation,
node registry register/deregister/stale-reap, cluster aggregate-failure
opens, success trims, filelock reentrancy).

### audit 0905 — product readiness (six-dimension review)

A product + architecture dual-perspective review across six dimensions
(functional completeness, architecture stability, security risk,
performance bottleneck, exception tolerance, ops support) judged osagent
**ready for controlled internal production, not yet unconstrained
commercial GA**. Full report: `audit/fusion-osagent-audit-result-product-0905.md`.

This pass closed one P0 security bypass and all newly found P1/P2/P3:

- **SEC-1 (P0) fail-closed masking bypass** — `_mask_impl` gated on the
  string truthiness of `node_tree`, so a present-but-empty AX tree
  (`{}`, `{"role":"AXWindow","children":[]}`) common on Canvas/Electron
  leaked raw pixels (password fields the AX API missed). Gate changed to
  the parsed tree: `tree is None or not tree.children`.
- **SEC-2 (P1)** `som_view` now masks before visualizing.
- **SEC-3 (P1)** `_FileLock` rewritten as per-path `threading.Lock` +
  `fcntl.flock`, non-reentrant by design (closes cross-thread
  read-modify-write interleaving that lost cluster-state updates).
- **SEC-4 (P1)** `NodeRegistry.live_nodes` filters to known fields so a
  peer writing an extra key no longer TypeError-crashes every reader.
- **SEC-5 (P1)** `ReplayLedger.claim(seq)` atomically claims a step
  before execution, closing the `is_done→execute→mark_done` window where
  concurrent replays double-execute a mutating step.
- **SEC-6 (P2)** `audit_log.record` demoted to debug (no detail leak);
  added `query_disk(kind, since)` for the persisted JSONL.
- **SEC-7 (P2)** `agent_studio.run_graph` guards the upstream response
  shape.
- **SEC-8 (P2)** `browser._send_recv` caps response at 16 MiB + backoff.
- **ARCH-1 (P1)** `code_debug` captures `before` BEFORE the click so
  `assert_changed` compares a true pre/post frame.
- **ARCH-2 (P2)** `autotest.verify` tolerates VLM timeout.
- **ARCH-3 (P3)** planner guard-failure history now records `action_ok`.
- **PERF-1/2 (P0)** `masker.mask` / `som.annotate` / `api.som_view` /
  `mlx.cluster_health` offloaded via `asyncio.to_thread` so PIL and file
  locks no longer block the event loop.
- **PERF-3 (P1)** `image_cache` capped at 192 MiB decoded pixels (LRU by
  count AND bytes) to bound a long session toward OOM.
- **PERF-4 (P1)** `trajectory.DEFAULT_STEPS` 24 → 6 (fewer RPCs/click).
- **PERF-5 (P1)** `executor` retry backoff on TimeoutError.
- **PERF-6 (P2)** all three caches use full sha1 hexdigest (was truncated
  → stale-result collision risk).
- **PERF-7 (P2)** `vlm_cache.put` no longer caches `None` (parse
  failures) for the TTL.
- **OPS-1 (P0)** CLI ops surface: `metrics`, `audit query`, `cluster
  nodes`, `cluster health` subcommands; SIGTERM → graceful `close()`
  (deregister node + close adapters).

**Verdict**: no P0 blockers remain; the barrier-layer security premise
holds; fault tolerance is bounded and recoverable. Remaining gaps to
commercial GA are ops-grade (Prometheus endpoint, audit log rotation,
formal SLO) — tracked as follow-up projects, not availability/safety
hard-blocks. Recommended release path: tag `v1.0-controlled` for
controlled internal production now; `v1.1-ga` after the ops follow-ups.

### audit 0905 — GA ops follow-ups (v1.1-ga)

The four ops-grade gaps from the six-dimension review are now closed:

- **GA-1 Prometheus scrape endpoint** — new `os_agent/prometheus.py` renders
  `metrics_snapshot()` into Prometheus 0.0.4 text format (counters, histograms
  with `_bucket`/`_sum`/`_count`, cache gauges, breaker/cluster state gauges).
  Zero-dependency stdlib HTTP server. CLI: `fusion-osagent serve-metrics
  --host 127.0.0.1 --port 11571` exposes `GET /metrics` (issue#6: 9100
  reserved for fusion-supervisor). Metric names sanitized
  (`.`/`-` → `_`) to the `[a-zA-Z_:][a-zA-Z0-9_:]*` grammar.
- **GA-2 audit log rotation + retention** — `AuditLog` now rotates the active
  JSONL to a `.{timestamp}` archive when it exceeds `rotate_max_bytes`, then
  prunes archives by file count (`retention_files`) and age
  (`retention_days`). Knobs: `OSA_AUDIT_ROTATE_MAX_BYTES` (default 50 MB),
  `OSA_AUDIT_RETENTION_FILES` (default 10), `OSA_AUDIT_RETENTION_DAYS`
  (default 30). Rotation is best-effort and fail-open. `0` disables a bound.
- **GA-3 formal SLO + capacity baseline** — `docs/SLO.md`: latency targets per
  stage (p50/p95/p99 + hard ceiling), error budget (1% over 30d), availability
  signals, single-node capacity baseline (2 concurrent VLM inferences, 32 image
  cache entries, audit disk bounds), multi-node scaling limits, Prometheus
  alerting rules, and an operational runbook. Valid for the declared models
  (Qwen2.5-VL-7B/32B 4-bit on MLX).
- **GA-4 replay_recording claim migration** — `replay_recording` now uses
  `ReplayLedger.claim(seq)` (atomic pre-execution claim), mirroring
  `replay_script`. Closes the `is_done→execute→mark_done` window where a
  concurrent replay with the same idempotency key double-executed a mutating
  fixed-coord step (double-click/submit).

All four are covered by regression tests in `tests/test_audit0905.py`.

## Reliability: `chat_json` response-level retry

The HTTP layer (`FusionMLXClient` + breaker) retries transport failures only.
`MlxAdapter.chat_json` now also retries **unparseable VLM replies** (the
fusion-core v0.16.0 `chat_json` pattern): one non-JSON reply is no longer a
permanent failure — it is retried up to `OSA_CHAT_JSON_RETRIES` times
(default 2, `0` disables) with a warning log per failed attempt. The D5
fail-loud contract is preserved: exhaustion still returns `None` (never `{}`),
so callers keep treating `None` as a failed inference.

## Replay crash evidence: interrupted-step surfacing

Fault-injection finding (methodology from arXiv 2611.23353 "Idempotency Is Not
Recovery"): a crash between `ReplayLedger.claim(seq)` and `mark_done(seq)`
persists an `in_progress` record that the loader previously ignored — a
resumed replay re-executed the mutating step **silently**, even though the
evidence that it may already have executed was on disk. Now `ReplayLedger`
collects claimed-but-never-done seqs into `interrupted()`, and both replay
loops warn loudly and record `report.meta["interrupted_seqs"]`. Resume
semantics are unchanged (steps still re-execute — the ledger has no way to
know whether the effect hit the target); only the concealment is gone.

## Sandbox execution backend (issue #9)

`OSA_SANDBOX_MODE=host` (default, full capability) vs `OSA_SANDBOX_MODE=vm`
(untrusted tasks). vm mode delegates actuation to a disposable macOS guest via
the fusion-autotest VM fleet (issue #37, terminal-mac pattern): the in-guest
helper captures the screen and posts input, so the host pointer, clipboard,
and signed-in sessions are never exposed to the agent.

- Policy hook: `os_agent.sandbox.recommended_sandbox_mode(task_text)` is a
  rule-based classifier — credential / secret / login / clipboard / payment
  signals recommend `vm` as the default mode; explicit `OSA_SANDBOX_MODE`
  overrides. Code-decided, no model in the loop.
- Capability ceiling (honest): no guest AX tree (visual track only), no host
  apps (`focus_app` refused), vertical scroll only, no human-like cursor path
  (guest has no observer). Guest coordinates are points (`scale_factor=1.0`).
- Requires a provisioned guest: `OSA_VM_NAME` (default `golden`), provisioned
  with fusion-autotest `scripts/vm_spike.py` (one-time guided golden prep for
  setup-assistant/auto-login/TCC — documented upstream gap).

## Config governance (issue #5)

API-key resolution no longer lives in this repo. `OsaConfig.fusion_mlx_api_key`
is now a one-line delegation to `fusion_core.config.client_key()` (config
Phase 2.2, `architecture/config-conventions.md`): alias chain
`FUSION_CLIENT_KEY` → `FUSION_MLX_API_KEY` → `MLX_API_KEY`; dev missing key =
`""` + warning; `FUSION_PROFILE=prod` missing key = `RuntimeError`. The local
`_resolve_mlx_api_key` (env + `~/.fusion-mlx/settings.json` fallback) is
deleted — `scripts/check-env.py` reports 0 findings for this repo.

## Ubuntu compatibility pass (issues #16–#18)

Compatibility verification on Ubuntu 26.04 / Python 3.13 (full offline suite,
CLI smoke, lint): the codebase is platform-neutral off-Darwin (Quartz imports
stay lazy, `fcntl`/UDS paths are portable). Three environment-revealed defects
filed and fixed:

- **#16 — `MlxAdapter.health()` false positive**: `FusionMLXClient.health()`
  returns `False` on an unreachable endpoint instead of raising; the adapter
  discarded the bool, so a dead mlx reported `✅` to `fusion-osagent health`.
  Now propagated, with regression tests in `tests/test_audit0905.py`.
- **#17 — ruff >= 0.14 formats Markdown code blocks**: `ruff format --check .`
  failed on `AGENTS.md` in fresh environments (unpinned `ruff>=0.6` range);
  the example block is reformatted so old and new ruff both pass.
- **#18 — pytest-asyncio deprecation**: `asyncio_default_fixture_loop_scope =
  "function"` pinned in `pyproject.toml` ahead of the upstream default flip.

## Upstream dependencies

Hard-blocking gaps filed as issues (do not patch sibling repos here):

- **E1** — `fusion-executor` [#43](https://github.com/dahai80/fusion-executor/issues/43): expose `scale_factor` / capability query.
- **E2** — `fusion-executor` [#44](https://github.com/dahai80/fusion-executor/issues/44): batch mouse-move (waypoint path) GuiAction.
- **B2 (closed)** — `fusion-browser` [#12](https://github.com/dahai80/fusion-browser/issues/12) is closed and the official `fusion-browser-client` is wired here. The remaining protocol blockers are resolved: [#45](https://github.com/dahai80/fusion-browser/issues/45) (scroll_delta_y) and [#46](https://github.com/dahai80/fusion-browser/issues/46) (coordinate-space metadata) shipped in fusion-browser PR #48 / client 0.1.0+ and are consumed here — live-verified end-to-end: `css_pixels_verified` evidence (viewport 1280×800, PNG 2560×1600, dsf 2.0), real element bboxes, scroll and click dispatch all OK against a running engine. Observations without the evidence set (old engines) still downgrade honestly.
- **C1** — `fusion-code` [#217](https://github.com/dahai80/fusion-code/issues/217): stable visual-feedback protocol (osagent emits JSON; code consumes to auto-fix). Until then `code_debug` writes a local report + optional `--visual-feedback` CLI hook.
- **AT1** — `fusion-autotest` [#11](https://github.com/dahai80/fusion-autotest/issues/11): single-requirement VLM assertion mode (today `vlm` asserts the full PRD; osagent parses `vlm_result.json` defects).
- **E3 (closed)** — `fusion-executor` [#87](https://github.com/dahai80/fusion-executor/issues/87): background write GuiActions (act inside an app without moving the host pointer or stealing focus). Fixed by PR #88 (v0.2.34, click/type_text/key_press pid-targeted) plus the C-13 pid-path NSRunningApplication fallback (PR #90, v0.2.35). Verified end-to-end here with the bundle allowlist ENABLED: pid-targeted `type_text` into non-frontmost TextEdit succeeds, content AX-verified, frontmost unchanged.
- **AT2** — `fusion-autotest` [#71](https://github.com/dahai80/fusion-autotest/issues/71): VM guest helper capability expansion (guest AX tree read, horizontal scroll, `focus_app`, per-guest `scale_factor`). Caps VM-track quality at visual-only grounding.
- **E4 (workaround shipped)** — `fusion-executor` [#102](https://github.com/dahai80/fusion-executor/issues/102): the GUI bundle allowlist (RUN-12) lives in the fe-pyo3 `PyExecutor` client and upstream only offers all-or-nothing `disable_bundle_allowlist=True`; there is no per-bundle extension. Until upstream ships `extra_allowed_bundle_ids`, osagent exposes `OSA_EXECUTOR_DISABLE_BUNDLE_ALLOWLIST=1` (opt-in, audit-logged by the executor) to drive additional first-party apps (e.g. System Settings) for episode capture.

### Full-duplex roadmap dependencies (filed 2026-12-26)

From `architecture/osagent-dual-1226.md`: replicate Skydive-grade duplex interaction with half-duplex open models via system-level decoupling (perception / control / inference / feedback planes). None of these block the offline suite; each is adopted here as it lands.

| Plane | Issue | Status |
| --- | --- | --- |
| Perception | `fusion-executor` [#93](https://github.com/dahai80/fusion-executor/issues/93) | **Accepted** — SCK stream live-verified (real frames, dirty-ROI gating, 1× logical points); zero self-capture closed loop with #95 (0 overlay pixels in captured frames) |
| Human-first abort | `fusion-executor` [#94](https://github.com/dahai80/fusion-executor/issues/94) | **Accepted** — real CGEventTap latches double-Esc / 30px displacement, own-pid excluded, explicit resume() only |
| Feedback | `fusion-executor` [#95](https://github.com/dahai80/fusion-executor/issues/95) | **Accepted** — helper-subprocess overlays render, no focus steal, sharing state 0, clear_all() synchronous |
| Voice | `fusion-speech` [#16](https://github.com/dahai80/fusion-speech/issues/16) | **Accepted** — asr_partial + u64 epoch tagging + played_ms/played_char_offset reconciliation (9/9 tests) |
| Inference | `fusion-mlx` [#2101](https://github.com/dahai80/fusion-mlx/issues/2101) | Partial — gaps 1+3 already served (token-prefix cache, `priority` field via #1705/#1748); gap 2 steer-in-place epoch cancellation in PR [#2110](https://github.com/dahai80/fusion-mlx/pull/2110) |
| Orchestration | `fusion-supervisor` [#238](https://github.com/dahai80/fusion-supervisor/issues/238) | **Accepted** — shipped v0.1.110 (PR #239): `[[workers]]` DAG, body-check readiness, RECYCLE_EXIT, orphan guard, memory leases; worker e2e 4/4 re-run locally |
| Control plane | `fusion-gateway` [#946](https://github.com/dahai80/fusion-gateway/issues/946) | **Accepted** — eventbus landed in gateway PR #947 (6/6 go tests, 15 ms HARD_ABORT budget, JSONL replay of the APPEND/out-of-order-STEER scenario) |
| Interrupt classifier | `fusion-gateway` [#951](https://github.com/dahai80/fusion-gateway/issues/951) | Open — L0 echo gate, L1 guarded fast rules, L2 constrained router, L3 arbiter dedup (feeds the #946 bus) |
| Memory governor + LAN offload | `fusion-gateway` [#952](https://github.com/dahai80/fusion-gateway/issues/952) | Open — four-tier hysteresis, shadow routing, NEON JPEG ingest, epoch-linked RST_STREAM abort, circuit breaker |
| Shared-memory transport | `fusion-gateway` [#953](https://github.com/dahai80/fusion-gateway/issues/953) | **Accepted** — standalone `fusion-shm` repo (v0.1.1, slot arena + seqlock + TTL + PyO3 views) with G1 gates green locally (6 cargo + 13 pytest); gateway consumer PR #960 (`internal/media`, purego C ABI) |

Local pieces already landed on this branch: generation-based cancel tokens (`os_agent/interrupt.py`), bounded decision protocol (`os_agent/decision.py`), six-clock latency ledger + safety battery (`os_agent/benchmarks/`), trajectory dataset schema (`os_agent/trajectory_dataset.py`), the execution final fence (`os_agent/epoch_gate.py`), and the fusion-shm video plane (`os_agent/frame_bus.py` + `os_agent/frame_source.py`, opt-in via `OSA_FRAME_BUS=1`). Dexter-1-0.8B VLA weights are downloaded and hosted via the upstream MLX server (`--device mlx`): load smoke PASSED on-device (fp16 load, WS session lifecycle, 4-row action chunks at ~109 ms/step inference). A ScreenSpot probe through the raw policy WS (1159 samples, action rows read as [0,1]) scored acc@0.10 = 3.7% — this is a protocol-limited probe, not a benchmark verdict: the policy's fovea pathway requires episode state the probe does not simulate and the upstream repo ships no grounding eval harness (harness request filed upstream: Steelman-Labs/dexter#71).

## License

Part of the Fusion local-first Apple Silicon ecosystem. See repository root.
