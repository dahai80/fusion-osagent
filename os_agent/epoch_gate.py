from __future__ import annotations

import enum
from collections.abc import Callable

from fusion_core import get_logger

log = get_logger("os_agent.epoch_gate")

# Execution final fence (doc osagent-optim-1226.md §5.2, third gate of the
# triple-gate fencing design; contract also in fusion-gateway#946). Every GUI
# command carries the epoch_id that authorized it. Before physical dispatch we
# compare it against the local active epoch:
#   - stale (cmd.epoch_id < active)  -> DROP_STALE, ActionDropped audit upstream
#   - suspended (after HARD_ABORT)   -> DROP_SUSPENDED until MANUAL_RESUME
#   - newer (cmd.epoch_id > active)  -> PASS_ADVANCE, implicit local advance so
#     a legal command arriving ahead of the EpochFence tolerates reordering.


class FenceDecision(enum.Enum):
    PASS = "pass"
    PASS_ADVANCE = "pass_advance"
    DROP_STALE = "drop_stale"
    DROP_SUSPENDED = "drop_suspended"


class EpochGate:
    def __init__(self) -> None:
        self._epoch = 0
        self._suspended = False
        self._seal_reason: str | None = None
        self._cancel_before_seq = -1
        self._listeners: list[Callable[[int, str], None]] = []

    @property
    def active_epoch(self) -> int:
        return self._epoch

    @property
    def suspended(self) -> bool:
        return self._suspended

    @property
    def seal_reason(self) -> str | None:
        return self._seal_reason

    @property
    def cancel_before_seq(self) -> int:
        return self._cancel_before_seq

    def on_change(self, listener: Callable[[int, str], None]) -> None:
        self._listeners.append(listener)

    def admit_action(self, cmd_epoch: int, seq: int) -> FenceDecision:
        # Voice/plan_epoch fence (review-1230 Phase 2): combines the epoch
        # fence with the cancel_before_seq seq fence so an in-flight plan can
        # be truncated without bumping semantics beyond a single epoch bump.
        if self._suspended:
            log.info("fence drop suspended cmd_epoch=%d seq=%d active=%d", cmd_epoch, seq, self._epoch)
            return FenceDecision.DROP_SUSPENDED
        if cmd_epoch < self._epoch:
            log.info("fence drop stale cmd_epoch=%d seq=%d active=%d", cmd_epoch, seq, self._epoch)
            return FenceDecision.DROP_STALE
        if seq <= self._cancel_before_seq:
            log.info("fence drop cancelled seq=%d cancel_before_seq=%d", seq, self._cancel_before_seq)
            return FenceDecision.DROP_STALE
        if cmd_epoch > self._epoch:
            self._advance(cmd_epoch, "ACTIVE")
            return FenceDecision.PASS_ADVANCE
        return FenceDecision.PASS

    def is_epoch_current(self, cmd_epoch: int) -> bool:
        # Step-level poll for in-action interruption checks (hot path, no log).
        return cmd_epoch == self._epoch and not self._suspended

    def cancel(
        self,
        cancel_before_seq: int,
        reason: str,
        new_plan_epoch: int | None = None,
    ) -> int:
        # Preempt primitive: atomically bump the epoch and extend the seq
        # fence. Never regresses either value.
        self._cancel_before_seq = max(self._cancel_before_seq, cancel_before_seq)
        target = self._epoch + 1
        if new_plan_epoch is not None and new_plan_epoch > target:
            target = new_plan_epoch
        self._advance(target, "ACTIVE")
        log.info("cancel epoch=%d cancel_before_seq=%d reason=%s", target, self._cancel_before_seq, reason)
        return target

    def admit(self, cmd_epoch: int) -> FenceDecision:
        if self._suspended:
            log.info("fence drop suspended cmd_epoch=%d active=%d", cmd_epoch, self._epoch)
            return FenceDecision.DROP_SUSPENDED
        if cmd_epoch < self._epoch:
            log.info("fence drop stale cmd_epoch=%d active=%d", cmd_epoch, self._epoch)
            return FenceDecision.DROP_STALE
        if cmd_epoch > self._epoch:
            self._advance(cmd_epoch, "ACTIVE")
            return FenceDecision.PASS_ADVANCE
        return FenceDecision.PASS

    def observe(self, epoch_id: int) -> None:
        # Gateway-authoritative epoch seen on the bus; never regresses.
        if epoch_id > self._epoch:
            self._advance(epoch_id, "ACTIVE")

    def steer(self, reason: str) -> int:
        self._epoch += 1
        self._advance(self._epoch, "ACTIVE")
        log.info("steer epoch=%d reason=%s", self._epoch, reason)
        return self._epoch

    def hard_abort(self, reason: str) -> int:
        self._epoch += 1
        self._suspended = True
        if self._seal_reason is None:
            # Monotonic severity latch: first hard-abort reason seals the epoch.
            self._seal_reason = reason
        self._advance(self._epoch, "SUSPENDED")
        log.warning("hard_abort epoch=%d reason=%s suspended", self._epoch, reason)
        return self._epoch

    def resume(self) -> None:
        if not self._suspended:
            return
        self._suspended = False
        self._seal_reason = None
        log.info("manual_resume epoch=%d", self._epoch)
        self._notify("ACTIVE")

    def _advance(self, epoch: int, state: str) -> None:
        self._epoch = epoch
        self._notify(state)

    def _notify(self, state: str) -> None:
        for listener in self._listeners:
            try:
                listener(self._epoch, state)
            except Exception as e:
                log.error("epoch listener failed: %s", e)
