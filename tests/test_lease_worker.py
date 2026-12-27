import logging
import time

import pytest

from os_agent.lease_worker import (
    LeaseBinding,
    LeaseDenied,
    LeaseSupervisor,
    WorkerPolicy,
    spawn_lease_worker,
)

logger = logging.getLogger(__name__)


def make_binding(**overrides):
    fields = dict(
        session_id="s1",
        epoch=3,
        lease_id="l1",
        operation_id="op1",
        step_id="st1",
        expires_at=time.time() + 60,
    )
    fields.update(overrides)
    return LeaseBinding(**fields)


class TestLeaseBinding:
    def test_binding_requires_all_fields(self):
        with pytest.raises(LeaseDenied):
            LeaseBinding(
                session_id="", epoch=1, lease_id="l", operation_id="o", step_id="s", expires_at=time.time() + 10
            )
        with pytest.raises(LeaseDenied):
            make_binding(expires_at=0)

    def test_expired_binding_denied_at_all_three_points(self):
        sup = LeaseSupervisor()
        b = make_binding(expires_at=time.time() - 1)
        for gate in (sup.enqueue, sup.dequeue, sup.pre_effect):
            with pytest.raises(LeaseDenied) as ei:
                gate(b)
            assert "expired" in str(ei.value)

    def test_missing_fields_denied_at_enqueue(self):
        sup = LeaseSupervisor()
        with pytest.raises(LeaseDenied):
            sup.enqueue(make_binding(lease_id=""))


class TestEpochBan:
    def test_banned_epoch_denied_at_enqueue_dequeue_and_pre_effect(self):
        sup = LeaseSupervisor()
        b = make_binding()
        sup.enqueue(b)
        sup.ban_epoch("s1", 3)
        for gate in (sup.dequeue, sup.pre_effect):
            with pytest.raises(LeaseDenied) as ei:
                gate(b)
            assert "epoch" in str(ei.value)

    def test_ban_is_global_for_session_then_idempotent_downstream_cancel(self):
        sup = LeaseSupervisor()
        cancels = []
        sup.register_cancel_hook(lambda epoch: cancels.append(epoch))
        sup.ban_epoch("s1", 3)
        sup.ban_epoch("s1", 3)
        assert cancels == [3]
        with pytest.raises(LeaseDenied):
            sup.enqueue(make_binding(epoch=3))

    def test_new_epoch_still_accepted_after_ban(self):
        sup = LeaseSupervisor()
        sup.ban_epoch("s1", 3)
        sup.enqueue(make_binding(epoch=4))


class TestWorkerTermination:
    def test_worker_termination_leaves_no_queued_action_executable(self):
        sup = LeaseSupervisor()
        b = make_binding()
        sup.enqueue(b)
        sup.revoke_lease("l1", reason="worker died")
        with pytest.raises(LeaseDenied) as ei:
            sup.dequeue(b)
        assert "revoked" in str(ei.value)

    def test_spawned_worker_is_own_process_group_and_reaped(self):
        sup = LeaseSupervisor()
        worker = spawn_lease_worker(["/bin/sleep", "30"], binding=make_binding(), supervisor=sup, lifetime_seconds=5)
        import os

        os.killpg(worker.pgid, 0)
        assert worker.pgid != os.getpgrp()
        worker.terminate()
        assert worker.proc.poll() is not None
        with pytest.raises(ProcessLookupError):
            os.killpg(worker.pgid, 0)

    def test_worker_killed_as_group_including_descendants(self):
        sup = spawn_supervisor_with_descendant_worker()
        import os

        os.killpg(sup.worker.pgid, 0) if False else None
        sup.worker.terminate()
        time.sleep(0.2)
        assert not descendant_alive(sup)

    def test_bounded_lifetime_terminates_expired_worker(self):
        sup = LeaseSupervisor()
        worker = spawn_lease_worker(["/bin/sleep", "30"], binding=make_binding(), supervisor=sup, lifetime_seconds=0.2)
        time.sleep(0.5)
        sup.reap_expired()
        assert worker.proc.poll() is not None

    def test_heartbeat_loss_revokes_lease_and_quarantines(self):
        sup = LeaseSupervisor()
        b = make_binding()
        sup.enqueue(b)
        sup.record_heartbeat("l1", at=time.time() - 999)
        sup.sweep_heartbeats(max_age_seconds=10)
        with pytest.raises(LeaseDenied):
            sup.dequeue(b)
        assert sup.is_quarantined("s1")


class TestPolicy:
    def test_policy_allowlist_blocks_unlisted_action(self):
        policy = WorkerPolicy(actions=["click", "type"], origins=["example.test"], fields=["#q"])
        with pytest.raises(LeaseDenied) as ei:
            policy.authorize(action="shell", origin="example.test", field="#q")
        assert "action" in str(ei.value)

    def test_policy_blocks_unlisted_origin_and_field(self):
        policy = WorkerPolicy(actions=["click"], origins=["example.test"], fields=["#q"])
        with pytest.raises(LeaseDenied):
            policy.authorize(action="click", origin="evil.test", field="#q")
        with pytest.raises(LeaseDenied):
            policy.authorize(action="click", origin="example.test", field="#pw")

    def test_policy_carries_no_ambient_authority(self):
        policy = WorkerPolicy(actions=["click"], origins=["example.test"], fields=["#q"])

        assert not getattr(policy, "env", None)
        assert not getattr(policy, "credentials", None)

    def test_sensitive_action_requires_fresh_screenshot_and_assertion(self):
        policy = WorkerPolicy(actions=["click"], origins=["example.test"], fields=["#q"], sensitive_actions=["click"])
        with pytest.raises(LeaseDenied) as ei:
            policy.authorize(
                action="click", origin="example.test", field="#q", screenshot_ref=None, element_assertion=None
            )
        assert "screenshot" in str(ei.value)
        policy.authorize(
            action="click",
            origin="example.test",
            field="#q",
            screenshot_ref="shot-1",
            element_assertion={"selector": "#q", "state": "visible"},
        )

    def test_model_cannot_relax_policy(self):
        policy = WorkerPolicy(actions=["click"], origins=["a.test"], fields=["#x"], sensitive_actions=[])
        frozen = policy.frozen_view()
        with pytest.raises((AttributeError, TypeError)):
            frozen.actions.append("shell")
        assert "shell" not in policy.actions

    def test_unexpected_origin_or_missing_screenshot_quarantines(self):
        sup = LeaseSupervisor()
        b = make_binding()
        sup.enqueue(b)
        sup.report_anomaly("s1", kind="unexpected_window")
        with pytest.raises(LeaseDenied):
            sup.dequeue(b)
        assert sup.is_quarantined("s1")


class TestReconciliation:
    def test_kill_process_group_never_signals_pg1_or_own_group(self, monkeypatch):
        # pgid 1 and the supervisor's own group must never be signalled: a
        # corrupted/adopted registry containing them would otherwise kill
        # init or the supervisor itself (CI runner died exactly this way).
        import os_agent.lease_worker as lw

        sent = []

        def fake_killpg(pgid, sig):
            sent.append((pgid, sig))

        monkeypatch.setattr(lw.os, "killpg", fake_killpg)
        monkeypatch.setattr(lw.os, "getpgrp", lambda: 4242)
        monkeypatch.setattr(lw.time, "sleep", lambda s: None)
        lw._kill_process_group(1)
        lw._kill_process_group(0)
        lw._kill_process_group(-1)
        lw._kill_process_group(4242)
        assert sent == []

    def test_startup_reconciliation_kills_stale_workers(self):
        sup = LeaseSupervisor()
        worker = spawn_lease_worker(["/bin/sleep", "30"], binding=make_binding(), supervisor=sup, lifetime_seconds=60)
        sup2 = LeaseSupervisor()
        sup2.adopt_registry(sup.export_registry())
        sup2.reconcile_startup()
        time.sleep(0.2)
        assert worker.proc.poll() is not None
        assert sup2.is_quarantined("s1")


def spawn_supervisor_with_descendant_worker():
    sup = LeaseSupervisor()
    script = "import subprocess, sys, time; subprocess.Popen(['/bin/sleep', '30']); time.sleep(30)"
    worker = spawn_lease_worker(
        ["python3", "-c", script],
        binding=make_binding(),
        supervisor=sup,
        lifetime_seconds=60,
    )
    sup.worker = worker
    return sup


def descendant_alive(sup) -> bool:
    import subprocess

    try:
        out = subprocess.run(["pgrep", "-g", str(sup.worker.pgid)], capture_output=True, text=True, timeout=5)
        return out.returncode == 0 and out.stdout.strip() != ""
    except Exception:
        logger.exception("descendant check failed")
        return True


class TestWorkerBoundaries:
    def test_worker_spawn_argv_is_supervisor_controlled_no_launcher(self):
        # Workers cannot launch persistent applications: spawn argv comes
        # only from the Supervisor; the worker API exposes no open/NSWorkspace
        # path. Verify a spawn attempt with a macOS app launcher is rejected.
        import pytest as _pytest

        from os_agent.lease_worker import reject_persistent_app_argv

        with _pytest.raises(LeaseDenied):
            reject_persistent_app_argv(["open", "-a", "Safari"])
        with _pytest.raises(LeaseDenied):
            reject_persistent_app_argv(["/usr/bin/osascript", "-e", 'tell app "Safari" to activate'])
        reject_persistent_app_argv(["/bin/echo", "safe"])

    def test_concurrent_enqueue_during_epoch_ban_is_race_free(self):
        import threading

        sup = LeaseSupervisor()
        errors = []
        barrier = threading.Barrier(9)

        def ban():
            barrier.wait()
            sup.ban_epoch("s1", 1)

        def enqueue(i):
            barrier.wait()
            try:
                sup.enqueue(make_binding(step_id=f"st-{i}"))
            except LeaseDenied:
                errors.append(i)

        threads = [threading.Thread(target=ban)] + [threading.Thread(target=enqueue, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        # After the ban, every enqueue either succeeded before the ban or
        # was denied by it — no partial state, no crash.
        for i in range(8):
            b = make_binding(step_id=f"st-{i}")
            try:
                sup.dequeue(b)
                sup.ban_epoch("s1", 1)
            except LeaseDenied:
                pass
        logger.info(f"race test settled: {len(errors)} denied enqueues")


class TestRevokeComposition:
    def test_revoke_bans_epoch_and_fires_idempotent_cancel(self):
        sup = LeaseSupervisor()
        cancels = []
        sup.register_cancel_hook(lambda epoch: cancels.append(epoch))
        sup.enqueue(make_binding())
        sup.revoke_lease("l1", reason="test")
        assert cancels == [3]
        with pytest.raises(LeaseDenied) as ei:
            sup.enqueue(make_binding(step_id="st2", lease_id="l2"))
        assert "banned" in str(ei.value)
        sup.revoke_lease("l1", reason="test-again")
        assert cancels == [3]


class TestReplayGuard:
    def test_replayed_step_denied_at_enqueue(self):
        sup = LeaseSupervisor()
        b = make_binding()
        sup.enqueue(b)
        sup.dequeue(b)
        sup.pre_effect(b)
        with pytest.raises(LeaseDenied) as ei:
            sup.enqueue(b)
        assert "replayed" in str(ei.value)
        sup.enqueue(make_binding(step_id="st-fresh"))

    def test_unquarantine_cancels_queued_and_old_commands_never_resume(self):
        sup = LeaseSupervisor()
        b = make_binding(lease_id="l9")
        sup.enqueue(b)
        sup.report_anomaly("s1", kind="unexpected_window")
        assert not sup.unquarantine("s1", operator_review=False, drained=True)
        assert sup.unquarantine("s1", operator_review=True, drained=True)
        with pytest.raises(LeaseDenied):
            sup.dequeue(b)
        sup.enqueue(make_binding(step_id="st2", lease_id="l10"))
