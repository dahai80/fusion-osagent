import logging
import os
import signal
import subprocess
import time
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

REQUIRED_FIELDS = ("session_id", "epoch", "lease_id", "operation_id", "step_id", "expires_at")

PERSISTENT_APP_LAUNCHERS = ("open", "osascript", "launchctl", "nsworkspace")


def reject_persistent_app_argv(argv: list):
    # Workers submit authorized single-step commands only. Persistent-app
    # launchers (open / osascript / launchctl) are Supervisor-exclusive.
    base = os.path.basename(argv[0]).lower() if argv else ""
    if base in PERSISTENT_APP_LAUNCHERS:
        raise LeaseDenied(f"worker cannot launch persistent applications: {base}")
    return argv


class LeaseDenied(Exception):
    pass


@dataclass(frozen=True)
class LeaseBinding:
    session_id: str
    epoch: int
    lease_id: str
    operation_id: str
    step_id: str
    expires_at: float

    def __post_init__(self):
        for f in REQUIRED_FIELDS:
            if not getattr(self, f):
                raise LeaseDenied(f"lease binding missing field: {f}")


@dataclass
class _LeaseState:
    binding: LeaseBinding
    enqueued: bool = False
    last_heartbeat: float = field(default_factory=time.time)


class LeaseSupervisor:
    # Owns epoch bans, lease registry, quarantine and worker reaping.
    # Command execution never runs here: workers are separate process groups.

    def __init__(self, monotonic=time.time):
        self._monotonic = monotonic
        self._banned_epochs: set[tuple[str, int]] = set()
        self._leases: dict[str, _LeaseState] = {}
        self._revoked: set[str] = set()
        self._quarantined: set[str] = set()
        self._executed_steps: set[str] = set()
        self._cancelled_leases: set[str] = set()
        self._cancel_hooks: list = []
        self._workers: dict[str, dict] = {}

    def register_cancel_hook(self, hook):
        self._cancel_hooks.append(hook)

    def ban_epoch(self, session_id: str, epoch: int):
        key = (session_id, epoch)
        if key in self._banned_epochs:
            return
        logger.warning(f"lease epoch banned globally: session={session_id} epoch={epoch}")
        self._banned_epochs.add(key)
        for hook in self._cancel_hooks:
            hook(epoch)

    def revoke_lease(self, lease_id: str, reason: str):
        logger.warning(f"lease revoked: lease={lease_id} reason={reason}")
        self._revoked.add(lease_id)
        state = self._leases.get(lease_id)
        if state:
            session_id = state.binding.session_id
            self._quarantined.add(session_id)
            # Revocation composes epoch ban + idempotent downstream cancel
            # (contract: ban the old generation first, then cancel all
            # downstream consumers once).
            self.ban_epoch(session_id, state.binding.epoch)

    def enqueue(self, binding: LeaseBinding):
        self._check(binding, "enqueue")
        self._leases[binding.lease_id] = _LeaseState(binding=binding, enqueued=True)
        logger.info(f"lease step enqueued: lease={binding.lease_id} step={binding.step_id}")

    def dequeue(self, binding: LeaseBinding):
        self._check(binding, "dequeue")
        state = self._leases.get(binding.lease_id)
        if state:
            state.enqueued = False

    def pre_effect(self, binding: LeaseBinding):
        self._check(binding, "pre_effect")
        # A step that passed pre-effect has consumed its one execution slot:
        # re-gating the same step id is a replay and is denied (Task 22 C1).
        self._executed_steps.add(binding.step_id)

    def _check(self, binding: LeaseBinding, gate: str):
        if self._monotonic() >= binding.expires_at:
            raise LeaseDenied(f"lease expired at gate={gate}: lease={binding.lease_id}")
        # Most specific reason first: a revoked lease reports revocation even
        # though revocation also banned its epoch (composition, Task 21 I5).
        if binding.lease_id in self._revoked:
            raise LeaseDenied(f"lease revoked at gate={gate}: lease={binding.lease_id}")
        if (binding.session_id, binding.epoch) in self._banned_epochs:
            raise LeaseDenied(f"epoch banned at gate={gate}: session={binding.session_id} epoch={binding.epoch}")
        if binding.step_id in self._executed_steps:
            raise LeaseDenied(f"step replayed at gate={gate}: step={binding.step_id}")
        if binding.lease_id in self._cancelled_leases:
            raise LeaseDenied(f"lease cancelled at gate={gate}: lease={binding.lease_id}")
        if binding.session_id in self._quarantined:
            raise LeaseDenied(f"session quarantined at gate={gate}: session={binding.session_id}")

    def record_heartbeat(self, lease_id: str, at: float):
        state = self._leases.get(lease_id)
        if state:
            state.last_heartbeat = at

    def sweep_heartbeats(self, max_age_seconds: float):
        now = self._monotonic()
        for lease_id, state in list(self._leases.items()):
            if now - state.last_heartbeat > max_age_seconds:
                logger.warning(f"heartbeat lost, quarantining: lease={lease_id}")
                self.revoke_lease(lease_id, reason="heartbeat lost")

    def report_anomaly(self, session_id: str, kind: str):
        logger.warning(f"anomaly reported, quarantining session: session={session_id} kind={kind}")
        self._quarantined.add(session_id)

    def is_quarantined(self, session_id: str) -> bool:
        return session_id in self._quarantined

    def unquarantine(self, session_id: str, operator_review: bool, drained: bool) -> bool:
        # Recovery requires operator review AND drained queues/process
        # groups. Drain is verified from supervisor state, not the caller's
        # word (Task 22 I3): queued leases for the session are cancelled, and
        # cancelled leases can never execute afterwards. Old commands never
        # resume: epoch bans and revoked leases stay in force too.
        if not operator_review or not drained:
            logger.warning(f"unquarantine refused: session={session_id} review={operator_review} drained={drained}")
            return False
        for lease_id, state in list(self._leases.items()):
            if state.binding.session_id == session_id and state.enqueued:
                logger.warning(f"cancelling queued lease on unquarantine: lease={lease_id}")
                state.enqueued = False
                self._cancelled_leases.add(lease_id)
        pending = [
            lease_id
            for lease_id, state in self._leases.items()
            if state.binding.session_id == session_id and state.enqueued
        ]
        if pending:
            logger.warning(f"unquarantine refused, queued leases remain: session={session_id} pending={pending}")
            return False
        self._quarantined.discard(session_id)
        logger.info(f"session unquarantined: session={session_id}")
        return True

    def register_worker(self, lease_id: str, worker: "LeaseWorker", session_id: str | None = None):
        self._workers[lease_id] = {"pgid": worker.pgid, "worker": worker, "session": session_id}

    def export_registry(self) -> dict:
        return {
            lease_id: {
                "pgid": info["pgid"],
                "session": info.get("session")
                or (self._leases[lease_id].binding.session_id if lease_id in self._leases else None),
            }
            for lease_id, info in self._workers.items()
        }

    def adopt_registry(self, registry: dict):
        self._workers.update(
            {
                lease_id: {"pgid": entry["pgid"], "worker": None, "session": entry.get("session")}
                for lease_id, entry in registry.items()
            }
        )

    def reconcile_startup(self):
        # Stale workers from a previous supervisor run cannot be trusted:
        # terminate their process groups and quarantine their sessions.
        for lease_id, info in list(self._workers.items()):
            pgid = info["pgid"]
            session = info.get("session")
            if session is None:
                state = self._leases.get(lease_id)
                session = state.binding.session_id if state else None
            logger.warning(f"startup reconciliation killing stale worker: lease={lease_id} pgid={pgid}")
            _kill_process_group(pgid)
            if session:
                self._quarantined.add(session)
            self._workers.pop(lease_id, None)

    def reap_expired(self):
        now = self._monotonic()
        for lease_id, info in list(self._workers.items()):
            worker = info.get("worker")
            if worker is not None and now > worker.deadline:
                logger.warning(f"worker past bounded lifetime, terminating: lease={lease_id} pgid={worker.pgid}")
                worker.terminate()
                self._workers.pop(lease_id, None)


def _group_alive(pgid: int) -> bool:
    # macOS returns EPERM (not ESRCH) when probing a group we may signal
    # but not inspect — treat EPERM as alive.
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _kill_process_group(pgid: int, grace_seconds: float = 2.0):
    # SIGTERM the verified process group, then SIGKILL after the grace
    # window. Never signals outside the specific pgid. Never signals
    # pgid <= 1 (init / session leaders) or our own group: a corrupted or
    # adopted registry carrying those would otherwise kill the supervisor
    # (or, on CI, the runner hosting it).
    if pgid <= 1 or pgid == os.getpgrp():
        logger.error(f"refusing to kill protected process group: pgid={pgid}")
        return
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline:
        if not _group_alive(pgid):
            return
        time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


class LeaseWorker:
    def __init__(self, proc: subprocess.Popen, pgid: int, deadline: float):
        self.proc = proc
        self.pgid = pgid
        self.deadline = deadline

    def terminate(self):
        _kill_process_group(self.pgid)
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            logger.error("worker did not exit after group kill: pgid=%s", self.pgid)
            self.proc.kill()
            self.proc.wait(timeout=5)


def spawn_lease_worker(
    argv: list, binding: LeaseBinding, supervisor: LeaseSupervisor, lifetime_seconds: float
) -> LeaseWorker:
    # Independent short-lived process group per lease: start_new_session
    # detaches it from this supervisor's group so it can be killed as a whole.
    proc = subprocess.Popen(
        argv,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    pgid = proc.pid
    worker = LeaseWorker(proc=proc, pgid=pgid, deadline=time.time() + lifetime_seconds)
    supervisor.register_worker(binding.lease_id, worker, session_id=binding.session_id)
    logger.info(
        f"lease worker spawned: lease={binding.lease_id} pid={proc.pid} pgid={pgid} lifetime={lifetime_seconds}"
    )
    return worker


@dataclass(frozen=True)
class WorkerPolicy:
    # Immutable allowlist: the model can never widen it. No ambient
    # authority: no env, no credentials ride along.
    actions: tuple
    origins: tuple
    fields: tuple
    sensitive_actions: tuple = ()

    def __init__(self, actions: list, origins: list, fields: list, sensitive_actions: list = ()):
        object.__setattr__(self, "actions", tuple(actions))
        object.__setattr__(self, "origins", tuple(origins))
        object.__setattr__(self, "fields", tuple(fields))
        object.__setattr__(self, "sensitive_actions", tuple(sensitive_actions))

    def frozen_view(self):
        return _FrozenPolicyView(self)

    def authorize(
        self,
        action: str,
        origin: str,
        field: str,
        screenshot_ref: str | None = None,
        element_assertion: dict | None = None,
    ):
        if action not in self.actions:
            raise LeaseDenied(f"action not allowlisted: action={action}")
        if origin not in self.origins:
            raise LeaseDenied(f"origin not allowlisted: origin={origin}")
        if field not in self.fields:
            raise LeaseDenied(f"field not allowlisted: field={field}")
        if action in self.sensitive_actions:
            if not screenshot_ref:
                raise LeaseDenied("sensitive action requires fresh pre-effect screenshot")
            if not element_assertion:
                raise LeaseDenied("sensitive action requires deterministic element assertion")
        logger.info(f"policy authorized: action={action} origin={origin} field={field}")


class _FrozenPolicyView:
    def __init__(self, policy: WorkerPolicy):
        self.actions = tuple(policy.actions)
        self.origins = tuple(policy.origins)
        self.fields = tuple(policy.fields)
        self.sensitive_actions = tuple(policy.sensitive_actions)
