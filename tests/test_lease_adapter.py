import asyncio
import logging
import time

import pytest

from os_agent.lease_adapter import (
    FakeInputDaemon,
    LeaseGuardedExecutor,
)
from os_agent.lease_worker import LeaseBinding, LeaseDenied, LeaseSupervisor, WorkerPolicy

logger = logging.getLogger(__name__)


def make_binding(**overrides):
    fields = dict(
        session_id="s1",
        epoch=1,
        lease_id="l1",
        operation_id="op1",
        step_id="st1",
        expires_at=time.time() + 30,
    )
    fields.update(overrides)
    return LeaseBinding(**fields)


@pytest.fixture
async def daemon(tmp_path):
    import uuid

    d = FakeInputDaemon(socket_path=f"/tmp/osa-lease-{uuid.uuid4().hex[:8]}.sock")
    await d.start()
    yield d
    await d.stop()


@pytest.fixture
async def guarded(daemon):
    sup = LeaseSupervisor()
    policy = WorkerPolicy(actions=["click", "type_text"], origins=["example.test"], fields=["#q"])
    ex = LeaseGuardedExecutor(daemon=daemon, supervisor=sup, policy=policy)
    yield ex


async def test_command_carry_binding_to_endpoint(guarded, daemon):
    b = make_binding()
    await guarded.submit(b, action="click", origin="example.test", field="#q")
    await guarded.drain()
    assert daemon.executed_steps() == ["st1"]
    sent = daemon.last_payload()
    assert sent["session_id"] == "s1" and sent["epoch"] == 1 and sent["lease_id"] == "l1"
    assert sent["operation_id"] == "op1" and sent["step_id"] == "st1" and sent["expires_at"]


async def test_revoked_lease_before_dispatch_executes_zero_steps(guarded, daemon):
    b = make_binding(step_id="st-revoke")
    await guarded.submit(b, action="click", origin="example.test", field="#q")
    guarded.supervisor.revoke_lease("l1", reason="worker terminated")
    await guarded.drain()
    assert daemon.executed_steps() == []
    assert guarded.step_states()["st-revoke"] == "cancelled"


async def test_cancel_between_send_and_ack_is_unknown_until_daemon_replies(guarded, daemon):
    b = make_binding(step_id="st-flight")
    daemon.set_latency(0.3)
    await guarded.submit(b, action="click", origin="example.test", field="#q")
    task = asyncio.create_task(guarded.drain())
    await asyncio.sleep(0.05)
    guarded.supervisor.ban_epoch("s1", 1)
    await task
    states = guarded.step_states()
    assert states["st-flight"] == "executed"
    assert daemon.executed_steps() == ["st-flight"]


async def test_duplicate_step_not_replayed(guarded, daemon):
    b = make_binding(step_id="st-dup")
    await guarded.submit(b, action="click", origin="example.test", field="#q")
    await guarded.drain()
    await guarded.submit(b, action="click", origin="example.test", field="#q")
    await guarded.drain()
    assert daemon.executed_steps() == ["st-dup"]
    assert guarded.step_states()["st-dup"] == "executed"


async def test_policy_denial_at_submit_reaches_no_endpoint(guarded, daemon):
    with pytest.raises(LeaseDenied):
        await guarded.submit(make_binding(step_id="st-x"), action="shell", origin="example.test", field="#q")
    assert daemon.executed_steps() == []


async def test_sensitive_action_requires_fresh_screenshot(guarded, daemon):
    policy = WorkerPolicy(actions=["click"], origins=["example.test"], fields=["#pay"], sensitive_actions=["click"])
    guarded.policy = policy
    with pytest.raises(LeaseDenied) as ei:
        await guarded.submit(make_binding(step_id="st-s"), action="click", origin="example.test", field="#pay")
    assert "screenshot" in str(ei.value)
    await guarded.submit(
        make_binding(step_id="st-s2"),
        action="click",
        origin="example.test",
        field="#pay",
        screenshot_ref="shot-fresh",
        element_assertion={"selector": "#pay", "state": "visible"},
    )
    await guarded.drain()
    assert daemon.executed_steps() == ["st-s2"]


async def test_endpoint_restart_invalidates_old_queue(guarded, daemon):
    await guarded.submit(make_binding(step_id="st-old"), action="click", origin="example.test", field="#q")
    daemon.restart_epoch()
    await guarded.drain()
    assert daemon.executed_steps() == []
    assert guarded.step_states()["st-old"] == "cancelled"


async def test_transport_failure_marks_unknown_and_never_replays(guarded, daemon):
    import uuid as _uuid

    dead = f"/tmp/osa-lease-{_uuid.uuid4().hex[:8]}.sock"
    guarded.daemon.socket_path = dead
    await guarded.submit(make_binding(step_id="st-dead"), action="click", origin="example.test", field="#q")
    await guarded.drain()
    assert guarded.step_states()["st-dead"] == "result_unknown"
    await guarded.drain()
    assert guarded.step_states()["st-dead"] == "result_unknown"
    # In-flight unknown quarantines the session: a fresh lease stays denied.
    with pytest.raises(LeaseDenied) as ei:
        guarded.supervisor.enqueue(make_binding(step_id="st-fresh", lease_id="l2"))
    assert "quarantin" in str(ei.value)
