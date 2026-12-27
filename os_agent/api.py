"""Unified Desktop Embodied AI API (PRD F5.1).

Aligns with Claude Computer Use `computer` tool semantics and extends:
  screenshot / click / type / key / scroll / drag / wait   (Claude-parity)
  assert / heal / som_view / replay                        (osagent extensions)

Single logical-point coordinate space. Adapters convert to physical pixels.
Phase 0: screenshot+click+type+key+scroll+drag+wait via executor, perception
dual-track for locate. Frame assertion / healing land Phase 1.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from dataclasses import dataclass, field, replace

from fusion_core import get_logger

from os_agent.action import FrameAsserter
from os_agent.adapters.agent_studio import AgentStudioAdapter, StubAgentStudioAdapter
from os_agent.adapters.base import Locator, Screenshot
from os_agent.adapters.browser import BrowserAdapter, StubBrowserAdapter
from os_agent.adapters.executor import ExecutorAdapter, StubExecutorAdapter
from os_agent.adapters.mlx import MlxAdapter, StubMlxAdapter
from os_agent.audit_log import AuditLog
from os_agent.capabilities import ExecutionCapabilities
from os_agent.config import OsaConfig
from os_agent.contracts import (
    ActRequest,
    ActResult,
    ActStatus,
    ContractError,
    Observation,
    Postcondition,
    SideEffect,
    Target,
)
from os_agent.crop_zoom import CropResult, CropZoomer
from os_agent.epoch_gate import EpochGate
from os_agent.frame_bus import bus_from_config
from os_agent.frame_source import FrameBusSource
from os_agent.healer import Healer
from os_agent.loops.autotest import AutotestLoop
from os_agent.loops.code_debug import CodeDebugLoop
from os_agent.mask import SensitiveMasker
from os_agent.metrics import MetricsRegistry
from os_agent.perception import Perception
from os_agent.policy import ActionPolicy, ApprovalToken
from os_agent.reasoning import Reason, Reasoner
from os_agent.recorder import Recording
from os_agent.replayer import Replayer, ReplayReport
from os_agent.som import SomAnnotator, SomView
from os_agent.targets import StaleTargetError, TargetRegistry
from os_agent.trajectory import TrajectoryConfig, bezier_path
from os_agent.transaction import TransactionJournal
from os_agent.translator import Script, Translator

log = get_logger("os_agent.api")


@dataclass
class ActionResult:
    ok: bool
    action: str
    track: str = ""
    latency_ms: int = 0
    error: str | None = None
    meta: dict = field(default_factory=dict)


class DesktopAgent:
    """fusion-osagent entry point: see-screen → decide → act → (heal)."""

    def __init__(self, cfg: OsaConfig | None = None) -> None:
        self.cfg = cfg or OsaConfig()
        # E5: per-agent metrics registry so a multi-node fleet can isolate
        # counters per agent instead of all sharing one module singleton.
        self.metrics = MetricsRegistry()
        # Audit gap 4: structured append-only audit trail (masked regions /
        # actions / decisions). OSA_AUDIT_PATH="" disables persistence;
        # default is in-memory only to keep offline tests side-effect-free.
        _audit_path = os.environ.get("OSA_AUDIT_PATH", "")
        self.audit = AuditLog(
            path=_audit_path or None,
            agent_id=os.environ.get("OSA_AGENT_ID", "osagent"),
            rotate_max_bytes=self.cfg.audit_rotate_max_bytes,
            retention_files=self.cfg.audit_retention_files,
            retention_days=self.cfg.audit_retention_days,
        )
        # A5: size the shared image cache from config (default was a thrashing 8).
        from os_agent import image_cache

        image_cache.configure(self.cfg.image_cache_max_entries)
        # Issue #9: sandbox execution backend. mode=vm swaps the executor for
        # the fusion-autotest VM-fleet adapter (disposable guest, host pointer/
        # clipboard untouched, visual track only — no guest AX tree).
        if self.cfg.sandbox_mode == "vm":
            from os_agent.adapters.vm_executor import StubVmExecutorAdapter, VmExecutorAdapter

            if self.cfg.stub_mode:
                self.executor = StubVmExecutorAdapter(self.cfg)
                log.info("sandbox_mode=vm (stub): stub vm executor")
            else:
                self.executor = VmExecutorAdapter(self.cfg)
                log.info("sandbox_mode=vm: executor delegated to VM fleet guest %r", self.cfg.vm_name)
        else:
            self.executor = StubExecutorAdapter(self.cfg) if self.cfg.stub_mode else ExecutorAdapter(self.cfg)
        # Duplex video plane (gateway#953 accepted): EpochGate drives the frame
        # bus epoch; FrameBusSource subscribes the executor SCK stream and
        # publishes into the fusion-shm slot arena. Opt-in via OSA_FRAME_BUS=1;
        # off / degraded states keep the legacy screenshot path authoritative.
        self.epoch_gate = EpochGate()
        self.frame_bus = bus_from_config(self.cfg)
        self.epoch_gate.on_change(lambda epoch, _s: self.frame_bus.advance_epoch(epoch))
        self.frame_source = FrameBusSource(self.frame_bus)
        if self.frame_bus.available and not self.cfg.stub_mode:
            self.frame_source.start()
        self.mlx: MlxAdapter | StubMlxAdapter = StubMlxAdapter(self.cfg) if self.cfg.stub_mode else MlxAdapter(self.cfg)
        # Gap 2: multi-node coordination. Stamp this agent's node_id onto mlx
        # (so cluster-health failures are attributed to the right node) and
        # register in the file-shared NodeRegistry so a fleet snapshot shows
        # who is live. Stub mode skips cluster wiring (no real mlx, no fleet).
        self.node_id = os.environ.get("OSA_AGENT_ID", f"osagent-{os.getpid()}")
        from os_agent.coordination import NodeRegistry, build_cluster_health

        self.cluster_health = None if self.cfg.stub_mode else build_cluster_health()
        self.registry = NodeRegistry()
        self._owner_id = self.node_id
        if not self.cfg.stub_mode:
            self.mlx.node_id = self.node_id
            if self.cluster_health is not None:
                self.mlx.cluster_health = self.cluster_health
            try:
                self.registry.register(self.node_id, mlx=self.mlx.model)
            except OSError as e:
                log.warning("node register failed (coordination disabled): %s", e)
                self.registry = None
        self.browser: BrowserAdapter | StubBrowserAdapter | None = None
        if self.cfg.stub_mode:
            self.browser = StubBrowserAdapter(self.cfg)
        else:
            try:
                self.browser = BrowserAdapter(self.cfg)
            except RuntimeError as e:
                log.warning("browser adapter unavailable: %s", e)
        self.studio: AgentStudioAdapter | StubAgentStudioAdapter = (
            StubAgentStudioAdapter(self.cfg) if self.cfg.stub_mode else AgentStudioAdapter(self.cfg)
        )
        # E4: one shared masker for reasoner + perception (was two independent
        # instances with split masked_count + LRU caches).
        self.masker = SensitiveMasker()
        self.perception = Perception(
            self.cfg, self.executor, self.mlx, self.browser, masker=self.masker, metrics=self.metrics
        )
        self.perception.owner_id = self.node_id
        self.targets = TargetRegistry()
        self.policy = ActionPolicy(self.cfg)
        self.som = SomAnnotator(self.cfg)
        self.asserter = FrameAsserter(self.cfg, self.mlx, masker=self.masker)
        from os_agent.verification import PostconditionEvaluator

        self.verifier = PostconditionEvaluator(self.asserter)
        self.transactions = TransactionJournal(self.cfg.transaction_journal_path)
        self.healer = Healer(self.cfg, self.perception)
        self.reasoner = Reasoner(self.cfg, self.mlx, self.som, masker=self.masker, metrics=self.metrics)
        # R6: share the reasoner's vlm_cache with perception so visual locate
        # also skips re-inference on an unchanged screen.
        self.perception.vlm_cache = self.reasoner.vlm_cache
        self.crop_zoomer = CropZoomer(self.cfg)
        self.code_debug = CodeDebugLoop(self.cfg, self)
        self.autotest = AutotestLoop(self.cfg)
        self.translator = Translator()
        self.replayer = Replayer(self)
        # N9: remember the last logical-point cursor position so human-like
        # moves start from where the cursor actually is, not a teleport from
        # (0,0). A jump from the corner to the target every click is both
        # visually jarring and a bot fingerprint.
        self._cursor_pos: tuple[float, float] = (0.0, 0.0)
        log.info("DesktopAgent ready stub=%s mlx=%s", self.cfg.stub_mode, self.mlx.model)

    async def observe(self, task_id: str = "") -> Observation:
        observation = await self.perception.observe(prefer_ax=True, task_id=task_id)
        log.info(
            "observe driver=%s tier=%s snapshot=%s generation=%d",
            observation.driver_id,
            observation.tier,
            observation.snapshot_id,
            observation.generation,
        )
        return observation

    async def capabilities(self) -> ExecutionCapabilities:
        query = getattr(self.executor, "capabilities", None)
        if not callable(query):
            from os_agent.capabilities import unavailable_capabilities

            log.error("execution adapter has no capability query adapter=%s", self.executor.name)
            return unavailable_capabilities(guest=self.cfg.sandbox_mode == "vm")
        result = await query()
        log.info(
            "execution capabilities scope=%s source=%s background_write=%s guest_ax=%s error=%s",
            result.execution_scope,
            result.source,
            result.background_write,
            result.guest_ax,
            result.error_code,
        )
        return result

    async def screenshot(self) -> Screenshot:
        t0 = time.monotonic()
        shot = await self.perception.capture(prefer_ax=True)
        log.info(
            "screenshot track=%s ax=%s %dms",
            "ax" if shot.has_ax else "plain",
            shot.has_ax,
            int((time.monotonic() - t0) * 1000),
        )
        return shot

    async def som_view(self) -> SomView:
        """Capture with AX tree and overlay numbered SOM marks (Phase 1)."""
        # P1 fix: mask BEFORE annotating — som.annotate draws marks onto the
        # raw png_b64, so an unmasked capture produces a marked image carrying
        # raw sensitive pixels. Any caller feeding marked_b64 to a model leaks.
        # P0 perf: mask() does PIL decode+paint+encode — offload to a thread.
        shot = await self.perception.capture(prefer_ax=True)
        masked = await asyncio.to_thread(self.masker.mask, shot)
        return await self.som.annotate(masked)

    async def click(
        self,
        x: float,
        y: float,
        button: str = "left",
        *,
        request: ActRequest | None = None,
        target: Target | None = None,
        approval: ApprovalToken | None = None,
    ) -> ActionResult:
        actual = request or self._legacy_request(
            "click",
            target=target,
            parameters={"x": x, "y": y, "button": button},
        )
        return self._action_result(
            actual.verb, await self.execute(actual, target, approval), Locator(kind="point", x=x, y=y)
        )

    async def click_by(
        self,
        query: str,
        *,
        request: ActRequest | None = None,
        side_effect: SideEffect = SideEffect.REVERSIBLE,
        approval: ApprovalToken | None = None,
    ) -> ActionResult:
        pr = await self.perception.locate(query)
        if pr.locator.x is None or pr.locator.y is None:
            err = pr.locator.raw.get("error", "locate failed")
            log.warning("click_by: no coordinates for %r (%s)", query, err)
            return ActionResult(ok=False, action="click_by", track=pr.track, error=err, meta={"query": query})
        observation = self.perception.observation_for(pr.screenshot)
        try:
            target = self.targets.issue(observation, pr.locator)
        except ContractError as exc:
            log.warning("click_by cannot issue target query=%r error=%s", query, exc)
            return ActionResult(ok=False, action="click_by", track=pr.track, error=str(exc), meta={"query": query})
        actual = request or self._legacy_request("click", target=target, side_effect=side_effect)
        result = await self.execute(actual, target, approval)
        projected = self._action_result("click_by", result)
        projected.track = pr.track
        projected.latency_ms = int(result.observed_effect.get("latency_ms", 0))
        projected.meta.update({"query": query, "confidence": pr.confidence})
        return projected

    async def click_target(
        self,
        target: Target,
        *,
        side_effect: SideEffect = SideEffect.REVERSIBLE,
        approval: ApprovalToken | None = None,
        postconditions: tuple[Postcondition, ...] = (),
        request: ActRequest | None = None,
    ) -> ActResult:
        actual = request or self._legacy_request(
            "click",
            target=target,
            side_effect=side_effect,
            postconditions=postconditions,
        )
        return await self.execute(actual, target, approval)

    async def type_text(
        self,
        text: str,
        *,
        request: ActRequest | None = None,
        target: Target | None = None,
        approval: ApprovalToken | None = None,
    ) -> ActionResult:
        actual = request or self._legacy_request("type", target=target, text=text)
        return self._action_result(actual.verb, await self.execute(actual, target, approval))

    async def key(
        self,
        key: str,
        modifiers: list[str] | None = None,
        *,
        request: ActRequest | None = None,
        target: Target | None = None,
        approval: ApprovalToken | None = None,
    ) -> ActionResult:
        actual = request or self._legacy_request(
            "key", target=target, parameters={"key": key, "modifiers": modifiers or []}
        )
        return self._action_result(actual.verb, await self.execute(actual, target, approval))

    async def scroll(
        self,
        x: float,
        y: float,
        dx: float = 0.0,
        dy: float = 0.0,
        *,
        request: ActRequest | None = None,
        target: Target | None = None,
        approval: ApprovalToken | None = None,
    ) -> ActionResult:
        actual = request or self._legacy_request(
            "scroll", target=target, parameters={"x": x, "y": y, "dx": dx, "dy": dy}
        )
        return self._action_result(actual.verb, await self.execute(actual, target, approval))

    async def drag(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        request: ActRequest | None = None,
        target: Target | None = None,
        approval: ApprovalToken | None = None,
    ) -> ActionResult:
        actual = request or self._legacy_request(
            "drag", target=target, parameters={"x1": x1, "y1": y1, "x2": x2, "y2": y2}
        )
        return self._action_result(actual.verb, await self.execute(actual, target, approval))

    async def focus_app(
        self,
        app: str,
        *,
        side_effect: SideEffect = SideEffect.REVERSIBLE,
        request: ActRequest | None = None,
        approval: ApprovalToken | None = None,
    ) -> ActionResult:
        actual = request or self._legacy_request("focus", target=None, parameters={"app": app}, side_effect=side_effect)
        return self._action_result("focus", await self.execute(actual, approval=approval))

    async def wait(self, seconds: float) -> ActionResult:
        return await self._act_raw("wait", lambda: self.executor.wait(seconds))

    async def assert_changed(self, before: Screenshot | None = None, expected: str | None = None) -> ActionResult:
        """Post-action frame assertion: diff before/after, optional VLM semantic verify.

        A3: `before` is mandatory. The old `before = before or capture()` fallback
        captured before+after back-to-back with no action between them, so the
        pixel diff was always 0 and the assertion always reported "no change"
        — a constant false negative that broke self-heal/replay decisions for
        any caller that did not pass an explicit before frame.
        """
        if before is None:
            log.error("assert_changed: missing `before` frame — refusing back-to-back capture")
            return ActionResult(
                ok=False,
                action="assert",
                error="assert_changed requires an explicit `before` frame captured before the action",
            )
        after = await self.perception.capture(prefer_ax=False)
        fa = await self.asserter.assert_changed(before, after, expected=expected)
        log.info("assert_changed: ok=%s ratio=%.5f err=%s", fa.ok, fa.changed_ratio, fa.error)
        self.audit.record("assert", ok=fa.ok, changed_ratio=fa.changed_ratio, expected=expected)
        return ActionResult(
            ok=fa.ok,
            action="assert",
            latency_ms=0,
            error=fa.error,
            meta={"changed_ratio": fa.changed_ratio, "expected": expected, **fa.meta},
        )

    async def decide(self, query: str, history: list[dict] | None = None) -> Reason:
        """Fast/Slow dual-core: Fast proposes one action; escalate to Slow on low confidence / unknown dialog / failed assert."""
        # Gap 2: refresh this node's heartbeat each decide cycle so a
        # long-running agent is not reaped from the fleet registry.
        await self.heartbeat()
        shot = await self.perception.capture(prefer_ax=True)
        reason = await self.reasoner.decide(query, shot, history)
        log.info(
            "decide: core=%s action=%s conf=%.2f escalated=%s",
            reason.core,
            reason.action,
            reason.confidence,
            reason.escalated,
        )
        self.audit.record(
            "decide",
            core=reason.core,
            action=reason.action,
            confidence=reason.confidence,
            escalated=reason.escalated,
            has_ax=shot.has_ax,
            masked=shot.meta.get("masked"),
        )
        return reason

    def crop_zoom(
        self, shot: Screenshot, center_px: tuple[float, float], half_extent_px: int = 120, upscale: int = 2
    ) -> CropResult | None:
        """Patch-level crop & zoom for finer VLM grounding on dense/small controls (Phase 2.3)."""
        return self.crop_zoomer.crop_around(shot, center_px, half_extent_px=half_extent_px, upscale=upscale)

    async def click_humanlike(
        self,
        x: float,
        y: float,
        start: tuple[float, float] | None = None,
        traj: TrajectoryConfig | None = None,
        *,
        request: ActRequest | None = None,
        target: Target | None = None,
        approval: ApprovalToken | None = None,
    ) -> ActionResult:
        start = start or self._cursor_pos
        path = bezier_path(start, (x, y), traj or TrajectoryConfig(seed=self.cfg.trajectory_seed))
        actual = request or self._legacy_request(
            "click",
            target=target,
            parameters={"x": x, "y": y, "button": "left"},
        )
        actual = replace(actual, parameters={**actual.parameters, "trajectory": path})
        result = await self.execute(actual, target, approval)
        if result.status is ActStatus.SUCCEEDED:
            self._cursor_pos = (x, y)
        projected = self._action_result("click_humanlike", result, Locator(kind="point", x=x, y=y))
        projected.latency_ms = int(result.observed_effect.get("latency_ms", 0))
        projected.meta["waypoints"] = len(path)
        return projected

    async def replay(
        self, script_or_recording, idempotency_key: str | None = None, ledger_path: str | None = None
    ) -> ReplayReport:
        """Replay a Script (F4.2) or Recording (F4.1) with per-step frame assertion (F4.3, Phase 3).

        Gap 5: `idempotency_key` enables transactional resume — a re-run with
        the same key skips steps already persisted to the ledger, so a crashed
        replay resumes instead of re-executing mutating steps. `ledger_path`
        defaults to ~/.fusion-osagent/replay/<key>.jsonl when a key is given.
        """
        if ledger_path is None and idempotency_key:
            ledger_path = os.environ.get("OSA_REPLAY_LEDGER_DIR") or os.path.join(
                os.path.expanduser("~"), ".fusion-osagent", "replay"
            )
            ledger_path = os.path.join(ledger_path, f"replay-{idempotency_key}.jsonl")
        if isinstance(script_or_recording, Script):
            report = await self.replayer.replay_script(
                script_or_recording, idempotency_key=idempotency_key, ledger_path=ledger_path
            )
        elif isinstance(script_or_recording, Recording):
            report = await self.replayer.replay_recording(
                script_or_recording, idempotency_key=idempotency_key, ledger_path=ledger_path
            )
        else:
            raise TypeError(f"replay expects Script or Recording, got {type(script_or_recording).__name__}")
        log.info("replay: passed=%d failed=%d ok=%s key=%s", report.passed, report.failed, report.ok, idempotency_key)
        self.audit.record(
            "replay", ok=report.ok, passed=report.passed, failed=report.failed, idempotency_key=idempotency_key
        )
        return report

    async def heal(self, query: str) -> ActionResult:
        """Multi-locator self-healing: AX-label → AX-role → SOM → visual."""
        hr = await self.healer.heal(query)
        log.info("heal: ok=%s strategy=%s query=%r", hr.ok, hr.strategy, query)
        self.audit.record("heal", ok=hr.ok, strategy=hr.strategy, attempts=hr.attempts)
        return ActionResult(
            ok=hr.ok,
            action="heal",
            track=hr.strategy,
            error=hr.error,
            meta={"query": query, "attempts": hr.attempts},
        )

    async def heartbeat(self) -> None:
        """Gap 2: refresh this node's heartbeat in the registry so live_nodes()
        does not reap a long-running agent. Call periodically (e.g. each decide
        cycle). Fail-open: registry unavailable = no-op."""
        if getattr(self, "registry", None) is not None:
            try:
                self.registry.heartbeat(self.node_id)
            except OSError as e:
                log.warning("heartbeat failed: %s", e)

    async def close(self) -> None:
        closes = [self.executor.close(), self.mlx.close()]
        if self.browser:
            closes.append(self.browser.close())
        closes.append(self.studio.close())
        # Bound the shutdown so a hung adapter close (stuck UDS recv / mlx
        # aclose) cannot hang the SIGTERM graceful-close path forever.
        try:
            results = await asyncio.wait_for(asyncio.gather(*closes, return_exceptions=True), timeout=10.0)
        except TimeoutError:
            log.warning("close timed out after 10s — some adapters may not have closed cleanly")
            results = []
        for i, r in enumerate(results):
            if isinstance(r, Exception):
                log.warning("close[%d] raised: %s", i, r)
        # Gap 2: deregister so the fleet snapshot no longer lists this node.
        if getattr(self, "registry", None) is not None:
            try:
                self.registry.deregister(self.node_id)
            except OSError as e:
                log.warning("deregister failed: %s", e)
        log.info("DesktopAgent closed")

    async def _act(self, action: str, loc: Locator, **kw) -> ActionResult:
        request = self._legacy_request(action, parameters=kw)
        return self._action_result(action, await self.execute(request), loc)

    def _legacy_request(
        self,
        verb: str,
        *,
        target: Target | None = None,
        text: str | None = None,
        parameters: dict | None = None,
        side_effect: SideEffect | None = None,
        postconditions: tuple[Postcondition, ...] = (),
    ) -> ActRequest:
        effect = side_effect or (SideEffect.UNKNOWN if text is not None else SideEffect.REVERSIBLE)
        action_id = uuid.uuid4().hex
        return ActRequest(
            task_id="desktop-agent",
            action_id=action_id,
            idempotency_key=action_id,
            verb=verb,
            deadline=time.time() + self.cfg.step_timeout_ms / 1000.0,
            target=target,
            text=text,
            parameters=parameters or {},
            side_effect_class=effect,
            postconditions=postconditions,
        )

    def _action_result(self, action: str, result: ActResult, loc: Locator | None = None) -> ActionResult:
        ok = result.status is ActStatus.SUCCEEDED
        error_code = result.error_code
        error = (
            None
            if ok
            else f"{error_code or result.status.value}: {result.observed_effect.get('error', 'action did not complete')}"
        )
        meta = {"status": result.status.value, **result.observed_effect}
        if error_code:
            meta["error_code"] = error_code
        if loc is not None:
            meta["point"] = list(loc.as_point())
        return ActionResult(
            ok=ok,
            action=action,
            error=error,
            latency_ms=int(result.observed_effect.get("latency_ms", 0)),
            meta=meta,
        )

    def _record_policy(self, request: ActRequest, target: Target | None, result: ActResult) -> None:
        status = result.status
        if status is ActStatus.DENIED:
            self.metrics.inc("policy.denied")
        if status is ActStatus.HANDOFF_REQUIRED:
            self.metrics.inc("policy.handoff")
        if status is ActStatus.NEEDS_APPROVAL:
            self.metrics.inc("policy.needs_approval")
        log.warning(
            "policy blocked action=%s verb=%s status=%s code=%s",
            request.action_id,
            request.verb,
            status,
            result.error_code,
        )
        self.audit.record(
            "policy",
            action_id=request.action_id,
            task_id=request.task_id,
            action_kind=request.verb,
            side_effect=request.side_effect_class.value,
            tier=target.tier.value if target else "",
            ok=False,
            status=status.value,
            error_code=result.error_code,
        )

    def declarative_capabilities(self) -> dict[str, bool]:
        return {"file": False, "network": False, "process": False, "arbitrary_exec": False}

    async def execute_declarative_plan(
        self,
        plan: dict,
        *,
        allowed_verbs: set[str] | frozenset[str] = frozenset(),
        approvals: dict[str, ApprovalToken] | None = None,
    ) -> list[ActResult]:
        if not isinstance(plan, dict) or plan.get("schema_version") != "1.0":
            raise ValueError("declarative plan schema_version must be '1.0'")
        operations = plan.get("operations")
        supported = frozenset({"click", "type", "key", "scroll", "focus", "drag", "navigate"})
        allowlist = frozenset(allowed_verbs) & supported
        if not isinstance(operations, list) or not operations:
            raise ValueError("declarative plan requires a non-empty operations list")
        if not allowlist:
            raise ValueError("declarative operation is not allowlisted")
        results: list[ActResult] = []
        for index, operation in enumerate(operations):
            if not isinstance(operation, dict) or set(operation) != {"request"}:
                raise ValueError("only declarative operations containing an ActRequest are accepted")
            request = operation["request"]
            if not isinstance(request, ActRequest):
                raise ValueError("declarative operation request must be an ActRequest")
            if request.verb not in allowlist:
                log.warning("declarative operation denied index=%d verb=%s", index, request.verb)
                raise ValueError(f"declarative operation is not allowlisted: {request.verb}")
            log.info("declarative operation start index=%d action=%s verb=%s", index, request.action_id, request.verb)
            result = await self.execute(request, approval=(approvals or {}).get(request.action_id))
            results.append(result)
            if result.status is not ActStatus.SUCCEEDED:
                log.warning(
                    "declarative plan stopped index=%d action=%s status=%s remaining=%d",
                    index,
                    request.action_id,
                    result.status,
                    len(operations) - index - 1,
                )
                break
        return results

    async def execute(
        self,
        request: ActRequest,
        target: Target | None = None,
        approval: ApprovalToken | None = None,
    ) -> ActResult:
        actual_target = target or request.target
        t0 = time.monotonic()
        if request.side_effect_class not in (SideEffect.READ, SideEffect.REVERSIBLE):
            rejection = self.policy.authorize(request, actual_target, approval)
            if rejection is not None:
                self._record_policy(request, actual_target, rejection)
                return rejection
        fresh = await self.observe(task_id=request.task_id)
        browser_request = request.task_id.startswith("browser:")
        if browser_request and fresh.driver_id.startswith("browser") and actual_target is None:
            if request.verb not in {"navigate", "scroll"}:
                log.warning(
                    "browser action requires a typed node target action=%s verb=%s", request.action_id, request.verb
                )
                return ActResult(status=ActStatus.FAILED, error_code="ERR_BROWSER_TARGET_REQUIRED")
            locator = Locator(
                kind="ax",
                x=fresh.coordinate_space.width / 2,
                y=fresh.coordinate_space.height / 2,
                ax_role="AXWebArea",
                ax_identifier="browser-root",
            )
            actual_target = self.targets.issue(fresh, locator)
        elif actual_target is None:
            locator = Locator(kind="point", x=request.parameters.get("x", 0.0), y=request.parameters.get("y", 0.0))
            if request.verb == "drag":
                locator = Locator(
                    kind="point", x=request.parameters.get("x1", 0.0), y=request.parameters.get("y1", 0.0)
                )
        else:
            locator = None
        if locator is not None:
            try:
                actual_target = self.targets.issue(fresh, locator)
            except ContractError as exc:
                log.warning("execute cannot issue target action=%s error=%s", request.action_id, exc)
                self.metrics.inc(f"action.{request.verb}.total")
                self.metrics.inc(f"action.{request.verb}.fail")
                self.audit.record(
                    "action",
                    action_kind=request.verb,
                    action_id=request.action_id,
                    ok=False,
                    error_code="ERR_STALE_SNAPSHOT",
                )
                return ActResult(status=ActStatus.STALE_TARGET, error_code="ERR_STALE_SNAPSHOT")
        try:
            self.targets.validate(actual_target, fresh)
        except ContractError as exc:
            code = exc.code if isinstance(exc, StaleTargetError) else "ERR_STALE_SNAPSHOT"
            log.warning("execute stale action=%s code=%s error=%s", request.action_id, code, exc)
            self.audit.record(
                "action", action_kind=request.verb, action_id=request.action_id, ok=False, error_code=code
            )
            return ActResult(status=ActStatus.STALE_TARGET, error_code=code, next_observation=fresh)
        try:
            rejection = self.policy.authorize(request, actual_target, approval)
            if rejection is not None:
                self._record_policy(request, actual_target, rejection)
                return rejection
            identity_target = actual_target if request.target is not None or target is not None else None
            duplicate = await asyncio.to_thread(self.transactions.begin, request, validated_target=identity_target)
            if duplicate is not None:
                return duplicate
            await asyncio.to_thread(self.transactions.dispatched, request.action_id)
            res = await self._dispatch_request(request, actual_target)
        except ContractError as exc:
            log.error("transaction dispatch marker failed action=%s error=%s", request.action_id, exc)
            return ActResult(status=ActStatus.DENIED, error_code="ERR_TRANSACTION_JOURNAL")
        except Exception as exc:
            log.error(
                "execute dispatch failed after transaction marker action=%s error=%s",
                request.action_id,
                type(exc).__name__,
            )
            res = {"ok": False, "outcome": "unknown", "error": "dispatch outcome unavailable", "retryable": False}
        ms = int((time.monotonic() - t0) * 1000)
        outcome_unknown = res.get("outcome") == "unknown"
        status = (
            ActStatus.UNKNOWN_OUTCOME if outcome_unknown else ActStatus.SUCCEEDED if res.get("ok") else ActStatus.FAILED
        )
        error_code = (
            "ERR_UNKNOWN_OUTCOME"
            if outcome_unknown
            else None
            if res.get("ok")
            else str(res.get("error_code", "ERR_EXECUTOR_ACTION"))
        )
        retryable = (
            bool(res.get("retryable", error_code == "ERR_EXECUTOR_ACTION")) and status is not ActStatus.UNKNOWN_OUTCOME
        )
        postcondition_results: tuple[dict, ...] = ()
        after = fresh
        business_kinds = {"url_equals", "document_equals", "ax_equals", "ax_exists"}
        business_required = request.side_effect_class is SideEffect.EXTERNAL_COMMIT
        business_evidence_available = any(item.kind in business_kinds for item in request.postconditions)
        if status is ActStatus.SUCCEEDED and request.side_effect_class is not SideEffect.READ:
            from os_agent.verification import VerificationStatus, verify_all

            if business_required and not business_evidence_available:
                status = ActStatus.FAILED
                error_code = "ERR_BUSINESS_POSTCONDITION_REQUIRED"
                retryable = False
                res = {**res, "ok": False, "error": "external commit requires non-pixel business postconditions"}
            try:
                if request.postconditions:
                    postcondition_results, after = await verify_all(
                        self.verifier,
                        request.postconditions,
                        lambda: self.observe(task_id=request.task_id),
                        before=fresh,
                        deadline=request.deadline,
                    )
                else:
                    after = await self.observe(task_id=request.task_id)
            except Exception as exc:
                after = None
                log.error(
                    "execute post-action observation failed action=%s error=%s", request.action_id, type(exc).__name__
                )
                status = ActStatus.UNKNOWN_OUTCOME
                error_code = "ERR_POSTCONDITION_UNAVAILABLE"
                retryable = False
                res = {**res, "ok": False, "outcome": "unknown", "error": "post-action observation unavailable"}
            else:
                failed = [item for item in postcondition_results if item["status"] != VerificationStatus.PASSED.value]
                if business_required:
                    business_results = [item for item in postcondition_results if item["kind"] in business_kinds]
                    if not any(item["status"] == VerificationStatus.PASSED.value for item in business_results):
                        status = ActStatus.FAILED
                        error_code = "ERR_BUSINESS_POSTCONDITION_REQUIRED"
                        retryable = False
                        res = {**res, "ok": False, "error": "non-pixel business postcondition did not pass"}
                if failed and error_code != "ERR_BUSINESS_POSTCONDITION_REQUIRED":
                    status = ActStatus.FAILED
                    error_code = "ERR_POSTCONDITION_FAILED"
                    retryable = False
                    res = {**res, "ok": False, "error": "requested postcondition did not pass"}
        self.metrics.inc(f"action.{request.verb}.total")
        self.metrics.inc(
            f"action.{request.verb}.ok" if status is ActStatus.SUCCEEDED else f"action.{request.verb}.fail"
        )
        self.metrics.observe(f"action.{request.verb}.latency_ms", ms)
        if status is ActStatus.SUCCEEDED and request.side_effect_class is SideEffect.EXTERNAL_COMMIT:
            self.metrics.inc("policy.commit")
        observed_effect = {key: value for key, value in res.items() if key != "text"}
        observed_effect.update(
            {
                "element_token": actual_target.element_token,
                "snapshot_id": actual_target.snapshot_id,
                "validated_snapshot_id": fresh.snapshot_id,
                "latency_ms": ms,
            }
        )
        log.info("execute action=%s verb=%s status=%s latency_ms=%d", request.action_id, request.verb, status, ms)
        self.audit.record(
            "action",
            action_kind=request.verb,
            action_id=request.action_id,
            ok=status is ActStatus.SUCCEEDED,
            latency_ms=ms,
            error_code=error_code,
            status=status.value,
            side_effect=request.side_effect_class.value,
            approval_supplied=approval is not None,
            postcondition_count=len(request.postconditions),
        )
        result = ActResult(
            status=status,
            retryable=retryable,
            error_code=error_code,
            observed_effect=observed_effect,
            postcondition_results=postcondition_results,
            next_observation=after,
        )
        try:
            await asyncio.to_thread(self.transactions.complete, request.action_id, result=result)
        except Exception as exc:
            log.error("transaction result persistence failed action=%s error=%s", request.action_id, type(exc).__name__)
            self.audit.record(
                "action",
                action_kind=request.verb,
                action_id=request.action_id,
                ok=False,
                status=ActStatus.UNKNOWN_OUTCOME.value,
                error_code="ERR_TRANSACTION_RESULT_UNAVAILABLE",
            )
            return ActResult(
                status=ActStatus.UNKNOWN_OUTCOME,
                error_code="ERR_TRANSACTION_RESULT_UNAVAILABLE",
                observed_effect={
                    "error": "durable result unavailable; inspect before recovery",
                    "recovery_required": True,
                },
                next_observation=None,
            )
        return result

    async def _dispatch_request(self, request: ActRequest, target: Target) -> dict:
        if request.task_id.startswith("browser:"):
            if self.browser is None:
                return {"ok": False, "error_code": "ERR_UNSUPPORTED_BROWSER_ACTION", "error": "browser unavailable"}
            locator = target.locator_fallbacks[0]
            if request.verb == "navigate" and locator.ax_identifier == "browser-root":
                return await self.browser.navigate(request.text or "")
            if request.verb == "scroll" and locator.ax_identifier == "browser-root":
                return {
                    "ok": False,
                    "error_code": "ERR_UNSUPPORTED_BROWSER_ACTION",
                    "error": "official client lacks scroll_delta_y; upstream fusion-browser#45",
                }
            if request.verb == "click" and locator.ax_identifier not in (None, "browser-root"):
                return await self.browser.click(locator.ax_identifier)
            if request.verb == "type" and locator.ax_identifier not in (None, "browser-root"):
                return await self.browser.type_text(locator.ax_identifier, request.text or "")
            log.warning("browser action unsupported action=%s verb=%s", request.action_id, request.verb)
            return {
                "ok": False,
                "error_code": "ERR_UNSUPPORTED_BROWSER_ACTION",
                "error": "browser protocol exposes click, type_text, navigate and screenshot only",
            }
        locator = target.locator_fallbacks[0]
        parameters = request.parameters
        if request.verb == "click":
            trajectory = parameters.get("trajectory")
            if trajectory:
                moved = await self.executor.move_path(trajectory)
                if not moved.get("ok"):
                    return moved
            return await self.executor.click(locator, button=parameters.get("button", "left"))
        if request.verb == "type":
            return await self.executor.type_text(request.text or "")
        if request.verb == "key":
            return await self.executor.key_press(parameters.get("key", ""), parameters.get("modifiers"))
        if request.verb == "scroll":
            return await self.executor.scroll(locator, parameters.get("dx", 0.0), parameters.get("dy", 0.0))
        if request.verb == "focus":
            return await self.executor.focus_app(parameters.get("app", ""))
        if request.verb == "drag":
            destination = Locator(kind="point", x=parameters.get("x2"), y=parameters.get("y2"))
            return await self.executor.drag(locator, destination)
        log.warning("execute unsupported verb action=%s verb=%s", request.action_id, request.verb)
        return {"ok": False, "error_code": "ERR_UNSUPPORTED_ACTION", "error": "unsupported action verb"}

    async def _act_raw(self, action: str, fn) -> ActionResult:
        t0 = time.monotonic()
        res = await fn()
        ms = int((time.monotonic() - t0) * 1000)
        return ActionResult(ok=res.get("ok", False), action=action, latency_ms=ms, error=res.get("error"))

    async def health(self) -> dict:
        """Aggregate health of mlx + executor + browser. P0 fix: the CLI
        `health` command only pinged mlx, so a down executor/browser socket
        reported green. Returns a per-component dict + overall ok.
        """
        components = {"mlx": self.mlx.health()}
        if hasattr(self.executor, "health"):
            components["executor"] = self.executor.health()
        if self.browser is not None and hasattr(self.browser, "health"):
            components["browser"] = self.browser.health()
        results = {}
        for name, coro in components.items():
            try:
                results[name] = await coro
            except Exception as e:
                log.warning("health %s raised: %s", name, e)
                results[name] = False
        results["ok"] = all(results.values())
        return results

    def metrics_snapshot(self) -> dict:
        """Full production-view metrics in one call.

        An external Prometheus exporter or fusion-core monitor scrapes this to
        observe the agent without coupling to internal classes. Includes the
        masker's masked-region count + the reasoner vlm cache stats so the
        snapshot is a complete production-view in one call.
        """
        snap = self.metrics.snapshot()
        snap["masker_masked_total"] = getattr(self.masker, "masked_count", 0)
        snap["vlm_cache"] = self.reasoner.vlm_cache.stats()
        # Gap 3/2: surface the circuit breaker + cluster-health state so an
        # operator scraping metrics can see WHY every click_by fast-fails
        # (breaker OPEN / cluster OPEN) without reading log lines.
        breaker = getattr(self.mlx, "breaker", None)
        if breaker is not None:
            snap["breaker"] = breaker.snapshot()
        cluster = getattr(self, "cluster_health", None)
        if cluster is not None:
            try:
                snap["cluster_health"] = cluster.snapshot()
            except OSError as e:
                log.warning("cluster snapshot failed: %s", e)
                snap["cluster_health"] = {"error": str(e)}
        snap["coordination_enabled"] = getattr(self, "registry", None) is not None
        # P3 perf: this runs on every scrape; demote the full-digest log to
        # debug so a high-frequency exporter does not flood the INFO stream.
        log.debug("metrics snapshot: %s", {k: v for k, v in snap.items() if k != "histograms"})
        return snap
