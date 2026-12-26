import pytest

from os_agent.decision import (
    DecisionAction,
    DecisionContext,
    LocalHeuristicDecisionBackend,
    ModelDecisionBackend,
    StaleGate,
)


def _ctx(**overrides):
    base = dict(
        task_text="open Notes and type hello",
        screen_fingerprint="f1",
        previous_fingerprint="f1",
        elapsed_ms=1000,
        matched_task=True,
    )
    base.update(overrides)
    return DecisionContext(**base)


@pytest.mark.asyncio
async def test_local_backend_screen_unchanged_marks_stale():
    verdict = await LocalHeuristicDecisionBackend().decide(_ctx())
    assert verdict.stale is True
    assert verdict.action is DecisionAction.CANCEL


@pytest.mark.asyncio
async def test_local_backend_progressing_task_proceeds():
    verdict = await LocalHeuristicDecisionBackend().decide(_ctx(previous_fingerprint="f0"))
    assert verdict.stale is False
    assert verdict.risky is False
    assert verdict.action is DecisionAction.PROCEED


@pytest.mark.asyncio
async def test_local_backend_risky_keyword_demands_confirmation():
    verdict = await LocalHeuristicDecisionBackend().decide(
        _ctx(task_text="delete Report 01", previous_fingerprint="f0")
    )
    assert verdict.risky is True
    assert verdict.action is DecisionAction.CONFIRM


@pytest.mark.asyncio
async def test_local_backend_foreign_task_stops():
    verdict = await LocalHeuristicDecisionBackend().decide(_ctx(matched_task=False, previous_fingerprint="f0"))
    assert verdict.for_me is False
    assert verdict.action is DecisionAction.STOP


@pytest.mark.asyncio
async def test_model_backend_parses_bounded_questions():
    class FakeMlx:
        async def chat_json(self, prompt, image_b64=None, model=None):
            assert "for_me" in prompt and "stale" in prompt
            return {"for_me": True, "done": False, "risky": False, "stale": False}

    verdict = await ModelDecisionBackend(FakeMlx(), model="m1").decide(_ctx(previous_fingerprint="f0"))
    assert verdict.action is DecisionAction.PROCEED
    assert verdict.source == "model:m1"


@pytest.mark.asyncio
async def test_model_backend_rejects_missing_question():
    class FakeMlx:
        async def chat_json(self, prompt, image_b64=None, model=None):
            return {"for_me": True, "done": False, "risky": False}

    with pytest.raises(ValueError, match="stale"):
        await ModelDecisionBackend(FakeMlx(), model="m1").decide(_ctx())


@pytest.mark.asyncio
async def test_stale_gate_blocks_dispatch_on_unchanged_screen():
    gate = StaleGate(backend=LocalHeuristicDecisionBackend())
    verdict = await gate.check(_ctx())
    assert verdict.action is DecisionAction.CANCEL


@pytest.mark.asyncio
async def test_stale_gate_passes_when_screen_advanced():
    gate = StaleGate(backend=LocalHeuristicDecisionBackend())
    verdict = await gate.check(_ctx(previous_fingerprint="f0", screen_fingerprint="f2"))
    assert verdict.action is DecisionAction.PROCEED
