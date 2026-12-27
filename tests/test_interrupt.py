import pytest

from os_agent.interrupt import CancelToken, InterruptController


def test_cancel_token_reason_recorded_once():
    token = CancelToken()
    assert token.cancelled is False
    token.cancel("barge-in")
    token.cancel("second reason")
    assert token.cancelled is True
    assert token.reason == "barge-in"


def test_barge_in_cancels_active_and_issues_fresh_token():
    ctrl = InterruptController()
    active = ctrl.active_token
    ctrl.barge_in("user spoke")
    assert active.cancelled is True
    fresh = ctrl.active_token
    assert fresh is not active
    assert fresh.cancelled is False


@pytest.mark.asyncio
async def test_drain_drops_queue_after_cancel():
    ctrl = InterruptController()
    await ctrl.enqueue("click #3")
    await ctrl.enqueue("type hello")
    ctrl.active_token.cancel("stop")
    drained = await ctrl.drain()
    assert drained == []


@pytest.mark.asyncio
async def test_drain_returns_and_clears_pending_when_not_cancelled():
    ctrl = InterruptController()
    await ctrl.enqueue("click #3")
    await ctrl.enqueue("type hello")
    drained = await ctrl.drain()
    assert drained == ["click #3", "type hello"]
    assert await ctrl.drain() == []


@pytest.mark.asyncio
async def test_stop_everything_cancels_and_clears():
    ctrl = InterruptController()
    await ctrl.enqueue("click #1")
    ctrl.active_token.cancel("esc")
    assert await ctrl.drain() == []
