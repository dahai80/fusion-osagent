from os_agent.epoch_gate import EpochGate, FenceDecision


def test_initial_epoch_admits_zero_and_equal():
    gate = EpochGate()
    assert gate.admit(0) is FenceDecision.PASS
    assert gate.admit(0) is FenceDecision.PASS


def test_stale_epoch_dropped():
    gate = EpochGate()
    gate.observe(3)
    assert gate.admit(2) is FenceDecision.DROP_STALE
    assert gate.admit(3) is FenceDecision.PASS


def test_newer_epoch_implicitly_advances_local_fence():
    gate = EpochGate()
    gate.observe(5)
    assert gate.active_epoch == 5
    # A legal newer command arriving ahead of the EpochFence tolerates
    # reordering: local fence advances (doc 5.2, triple-gate third fence).
    assert gate.admit(7) is FenceDecision.PASS_ADVANCE
    assert gate.active_epoch == 7
    assert gate.admit(6) is FenceDecision.DROP_STALE


def test_epoch_must_not_regress():
    gate = EpochGate()
    gate.observe(9)
    gate.observe(4)
    assert gate.active_epoch == 9


def test_hard_abort_suspends_and_bumps_epoch():
    gate = EpochGate()
    gate.observe(2)
    new_epoch = gate.hard_abort(reason="physical_mouse_takeover")
    assert new_epoch == 3
    assert gate.active_epoch == 3
    assert gate.suspended is True
    # While SUSPENDED everything is physically intercepted.
    assert gate.admit(3) is FenceDecision.DROP_SUSPENDED


def test_manual_resume_clears_suspension_only():
    gate = EpochGate()
    gate.hard_abort(reason="double_esc")
    gate.resume()
    assert gate.suspended is False
    assert gate.admit(gate.active_epoch) is FenceDecision.PASS


def test_steer_bumps_epoch_without_suspension():
    gate = EpochGate()
    gate.observe(1)
    new_epoch = gate.steer(reason="rephrase")
    assert new_epoch == 2
    assert gate.suspended is False
    assert gate.admit(1) is FenceDecision.DROP_STALE


def test_first_reason_wins_on_seal():
    gate = EpochGate()
    gate.hard_abort(reason="double_esc")
    gate.hard_abort(reason="mouse")
    assert gate.seal_reason == "double_esc"


async def test_gate_listener_notified_on_epoch_change():
    gate = EpochGate()
    events = []
    gate.on_change(lambda epoch, state: events.append((epoch, state)))
    gate.observe(1)
    gate.steer(reason="rephrase")
    gate.hard_abort(reason="double_esc")
    assert events == [
        (1, "ACTIVE"),
        (2, "ACTIVE"),
        (3, "SUSPENDED"),
    ]


# --- voice/plan_epoch extension (review-1230 Phase 2) ---
# cancel_before_seq fences every in-flight action by seq, not just by epoch.


def test_admit_action_passes_same_epoch_above_cancel_seq():
    gate = EpochGate()
    gate.observe(2)
    assert gate.admit_action(2, 10) is FenceDecision.PASS


def test_admit_action_drops_stale_epoch_and_cancelled_seq():
    gate = EpochGate()
    gate.observe(3)
    assert gate.admit_action(2, 99) is FenceDecision.DROP_STALE
    gate.cancel(cancel_before_seq=5, reason="remote_stop")
    # cancel() bumped the epoch, so old-epoch traffic is stale outright...
    assert gate.admit_action(3, 5) is FenceDecision.DROP_STALE
    # ...and inside the new active epoch the seq fence still applies.
    assert gate.admit_action(4, 5) is FenceDecision.DROP_STALE
    assert gate.admit_action(4, 6) is FenceDecision.PASS


def test_cancel_bumps_epoch_and_notifies_listeners():
    gate = EpochGate()
    gate.observe(4)
    events = []
    gate.on_change(lambda epoch, state: events.append((epoch, state)))
    new_epoch = gate.cancel(cancel_before_seq=12, reason="barge_in")
    assert new_epoch == 5
    assert gate.active_epoch == 5
    assert gate.cancel_before_seq == 12
    assert gate.suspended is False
    assert events == [(5, "ACTIVE")]


def test_cancel_keeps_max_cancel_before_seq():
    gate = EpochGate()
    gate.cancel(cancel_before_seq=7, reason="a")
    gate.cancel(cancel_before_seq=3, reason="b")
    assert gate.cancel_before_seq == 7


def test_cancel_honors_explicit_new_plan_epoch():
    gate = EpochGate()
    gate.observe(2)
    new_epoch = gate.cancel(cancel_before_seq=0, reason="remote_stop", new_plan_epoch=9)
    assert new_epoch == 9
    assert gate.admit_action(2, 100) is FenceDecision.DROP_STALE


def test_cancel_rejects_epoch_regression():
    gate = EpochGate()
    gate.observe(6)
    assert gate.cancel(cancel_before_seq=1, reason="x", new_plan_epoch=3) == 7


def test_is_epoch_current_polls_active_epoch_only():
    gate = EpochGate()
    gate.observe(2)
    assert gate.is_epoch_current(2) is True
    new_epoch = gate.cancel(cancel_before_seq=0, reason="barge_in")
    assert gate.is_epoch_current(2) is False
    assert gate.is_epoch_current(new_epoch) is True


def test_is_epoch_current_false_while_suspended():
    gate = EpochGate()
    gate.observe(1)
    gate.hard_abort(reason="double_esc")
    assert gate.is_epoch_current(2) is False


def test_admit_action_drops_while_suspended():
    gate = EpochGate()
    gate.hard_abort(reason="double_esc")
    epoch = gate.active_epoch
    assert gate.admit_action(epoch, 1) is FenceDecision.DROP_SUSPENDED
