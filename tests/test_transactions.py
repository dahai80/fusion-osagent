from __future__ import annotations

import json
import time
from dataclasses import replace

import pytest

from os_agent.adapters.base import Locator
from os_agent.api import DesktopAgent
from os_agent.config import OsaConfig
from os_agent.contracts import ActRequest, ActResult, ActStatus, ContractError, Postcondition, SideEffect
from os_agent.policy import ApprovalToken
from os_agent.recorder import Recording, Step
from os_agent.replayer import Replayer
from os_agent.transaction import TransactionJournal, TransactionState
from os_agent.translator import Script, ScriptStep

SECRET = "unit-test-transaction-secret"


def make_request(action_id: str = "action-1", side_effect: SideEffect = SideEffect.REVERSIBLE) -> ActRequest:
    return ActRequest(
        task_id="transaction-test",
        action_id=action_id,
        idempotency_key="transaction-key",
        verb="click",
        deadline=time.time() + 60.0,
        parameters={"x": 1.0, "y": 2.0},
        side_effect_class=side_effect,
    )


def test_journal_claim_and_result_transitions_are_atomic(tmp_path):
    path = str(tmp_path / "transactions.json")
    journal = TransactionJournal(path)
    request = make_request()
    assert journal.begin(request) is None
    journal.dispatched(request.action_id)
    reloaded = TransactionJournal(path)
    assert reloaded.get(request.action_id).state is TransactionState.DISPATCHED
    assert reloaded.begin(request).error_code == "ERR_TRANSACTION_RECOVERY_REQUIRED"


def test_duplicate_action_id_returns_completed_result(tmp_path):
    path = str(tmp_path / "transactions.json")
    journal = TransactionJournal(path)
    request = make_request()
    journal.begin(request)
    journal.complete(request.action_id, status=ActStatus.SUCCEEDED.value)
    duplicate = TransactionJournal(path).begin(request)
    assert duplicate.status is ActStatus.SUCCEEDED
    assert duplicate.observed_effect["duplicate"] is True
    assert journal.begin(make_request("different")) is None


async def test_duplicate_execute_never_dispatches_twice_or_logs_sensitive_text(tmp_path):
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    agent.transactions = TransactionJournal(str(tmp_path / "transactions.json"))
    calls = 0

    async def dispatch(request, target):
        nonlocal calls
        calls += 1
        return {"ok": True, "text": "private input"}

    agent._dispatch_request = dispatch
    try:
        request = make_request()
        first = await agent.execute(request)
        second = await agent.execute(request)
        assert first.status is ActStatus.SUCCEEDED
        assert second.status is ActStatus.SUCCEEDED
        assert second.observed_effect["duplicate"] is True
        assert calls == 1
        assert "private input" not in (tmp_path / "transactions.json").read_text()
    finally:
        await agent.close()


async def test_crash_before_dispatch_requires_recovery_not_reexecution(tmp_path):
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    path = str(tmp_path / "transactions.json")
    request = make_request()
    agent.transactions = TransactionJournal(path)
    calls = 0

    async def dispatch(request, target):
        nonlocal calls
        calls += 1
        return {"ok": True}

    agent._dispatch_request = dispatch
    try:
        agent.transactions.begin(request)
        recovered = await agent.execute(request)
        assert recovered.status is ActStatus.HANDOFF_REQUIRED
        assert recovered.error_code == "ERR_TRANSACTION_RECOVERY_REQUIRED"
        assert recovered.retryable is False
        assert calls == 0
    finally:
        await agent.close()


async def test_crash_after_dispatch_external_commit_never_reexecutes(tmp_path):
    agent = DesktopAgent(
        OsaConfig(stub_mode=True, approval_secret=SECRET, external_commit_allowlist=frozenset({"click"}))
    )
    path = str(tmp_path / "transactions.json")
    request = make_request(side_effect=SideEffect.EXTERNAL_COMMIT)
    observation = await agent.observe()
    target = agent.targets.issue(observation, (await agent.perception.locate("OK", observation.screenshot)).locator)
    approval = ApprovalToken.issue(request, target, SECRET, lifetime_s=10.0)
    agent.transactions = TransactionJournal(path)
    calls = 0

    async def dispatch(request, target):
        nonlocal calls
        calls += 1
        return {"ok": True}

    agent._dispatch_request = dispatch
    try:
        assert await agent.execute(request, target, approval)
        records = json.loads((tmp_path / "transactions.json").read_text())
        records[request.action_id]["state"] = TransactionState.DISPATCHED.value
        del records[request.action_id]["result"]
        (tmp_path / "transactions.json").write_text(json.dumps(records))
        agent.transactions = TransactionJournal(path)
        recovered = await agent.execute(request, target, approval)
        assert recovered.status is ActStatus.UNKNOWN_OUTCOME
        assert recovered.error_code == "ERR_TRANSACTION_OUTCOME_UNKNOWN"
        assert recovered.retryable is False
        assert calls == 1
    finally:
        await agent.close()


async def test_unknown_outcome_resume_requires_explicit_recovery(tmp_path):
    agent = DesktopAgent(
        OsaConfig(stub_mode=True, approval_secret=SECRET, external_commit_allowlist=frozenset({"click"}))
    )
    path = str(tmp_path / "transactions.json")
    request = make_request(side_effect=SideEffect.EXTERNAL_COMMIT)
    observation = await agent.observe()
    target = agent.targets.issue(observation, (await agent.perception.locate("OK", observation.screenshot)).locator)
    request = ActRequest(
        task_id=request.task_id,
        action_id=request.action_id,
        idempotency_key=request.idempotency_key,
        verb=request.verb,
        deadline=request.deadline,
        target=target,
        parameters=request.parameters,
        side_effect_class=request.side_effect_class,
    )
    approval = ApprovalToken.issue(request, target, SECRET, lifetime_s=10.0)
    journal = TransactionJournal(path)
    journal.begin(request)
    journal.dispatched(request.action_id)
    journal.complete(request.action_id, status=ActStatus.UNKNOWN_OUTCOME.value, error_code="ERR_UNKNOWN_OUTCOME")
    agent.transactions = TransactionJournal(path)
    try:
        result = await agent.execute(request, target, approval)
        assert result.status is ActStatus.UNKNOWN_OUTCOME
        assert result.error_code == "ERR_UNKNOWN_OUTCOME"
        assert result.retryable is False
        assert not any(
            call["kind"] in {"click", "type_text", "key_press", "scroll", "drag"} for call in agent.executor.calls
        )
    finally:
        await agent.close()


async def test_direct_target_argument_keeps_durable_identity(tmp_path):
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    agent.transactions = TransactionJournal(str(tmp_path / "transactions.json"))
    observation = await agent.observe()
    locator = (await agent.perception.locate("OK", observation.screenshot)).locator
    first_target = agent.targets.issue(observation, locator)
    request = ActRequest(
        task_id="transaction-test",
        action_id="targeted-action",
        idempotency_key="targeted-key",
        verb="click",
        deadline=time.time() + 60.0,
        parameters={"x": 1.0, "y": 2.0},
        side_effect_class=SideEffect.REVERSIBLE,
    )
    try:
        first = await agent.execute(request, first_target)
        assert first.status is ActStatus.SUCCEEDED
        stored = agent.transactions.get(request.action_id)
        assert stored.request_digest != TransactionJournal.request_digest(request)

        fresh = await agent.observe()
        rebound_target = agent.targets.issue(fresh, (await agent.perception.locate("OK", fresh.screenshot)).locator)
        duplicate = await agent.execute(request, rebound_target)
        assert duplicate.status is ActStatus.SUCCEEDED
        assert duplicate.observed_effect["duplicate"] is True
        assert [call["kind"] for call in agent.executor.calls].count("click") == 1

        changed_target = ActRequest(
            task_id=request.task_id,
            action_id=request.action_id,
            idempotency_key=request.idempotency_key,
            verb=request.verb,
            deadline=request.deadline,
            parameters={"x": 9.0, "y": 10.0},
            side_effect_class=request.side_effect_class,
        )
        changed = await agent.execute(changed_target)
        assert changed.status is ActStatus.DENIED
        assert changed.error_code == "ERR_TRANSACTION_ID_CONFLICT"
        assert [call["kind"] for call in agent.executor.calls].count("click") == 1
    finally:
        await agent.close()


async def test_explicit_recovery_requires_fresh_observation_and_decision(tmp_path):
    path = str(tmp_path / "transactions.json")
    journal = TransactionJournal(path)
    request = make_request()
    journal.begin(request)
    journal.dispatched(request.action_id)
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        observation = await agent.observe()
        try:
            journal.recover(request, "retry", observation)
            raise AssertionError("ambiguous recovery decision must be rejected")
        except ContractError as exc:
            assert "ERR_TRANSACTION_RECOVERY_REQUIRED" in str(exc)
        assert journal.recover(request, "approve_reexecution", observation) is None
        record = journal.get(request.action_id)
        assert record.state is TransactionState.CLAIMED
    finally:
        await agent.close()


async def test_recovery_rejects_different_target_and_preserves_interrupted_evidence(tmp_path):
    path = str(tmp_path / "transactions.json")
    journal = TransactionJournal(path)
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        observation = await agent.observe()
        located = await agent.perception.locate("OK", observation.screenshot)
        target = agent.targets.issue(observation, located.locator)
        request = replace(make_request(), target=target)
        journal.begin(request, validated_target=target)
        journal.dispatched(request.action_id)
        other = replace(target, element_token="different")
        with pytest.raises(ContractError, match="ERR_TRANSACTION_ID_CONFLICT"):
            journal.recover(replace(request, target=other), "approve_reexecution", observation, validated_target=other)
        record = journal.get(request.action_id)
        assert record is not None and record.state is TransactionState.DISPATCHED
        assert journal.recover(request, "approve_reexecution", observation, validated_target=target) is None
        assert journal.get(request.action_id).state is TransactionState.CLAIMED
    finally:
        await agent.close()


def test_transaction_result_sanitizes_observed_and_business_evidence(tmp_path):
    journal = TransactionJournal(str(tmp_path / "transactions.json"))
    request = make_request()
    journal.begin(request)
    secret = "sensitive-business-state"
    result = ActResult(
        status=ActStatus.SUCCEEDED,
        observed_effect={"url": f"https://oauth.test/callback#access_token={secret}"},
        postcondition_results=({"kind": "document_equals", "status": "FAILED", "evidence": {"actual": secret}},),
    )
    journal.complete(request.action_id, result=result)
    encoded = (tmp_path / "transactions.json").read_text()
    assert secret not in encoded
    assert journal.begin(request).status is ActStatus.SUCCEEDED


async def test_completed_result_write_failure_is_unknown_outcome(tmp_path):
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    path = str(tmp_path / "transactions.json")
    agent.transactions = TransactionJournal(path)
    request = make_request()

    def fail_complete(action_id, **fields):
        raise OSError("disk full")

    agent.transactions.complete = fail_complete
    try:
        result = await agent.execute(request)
        assert result.status is ActStatus.UNKNOWN_OUTCOME
        assert result.error_code == "ERR_TRANSACTION_RESULT_UNAVAILABLE"
        assert result.retryable is False
    finally:
        await agent.close()


async def test_replay_external_commit_cannot_bypass_approval():
    agent = DesktopAgent(OsaConfig(stub_mode=True, external_commit_allowlist=frozenset({"click"})))
    script = Script(
        steps=[ScriptStep(1, "click", "OK", "ax", {"at": [1.0, 2.0]})], meta={"side_effect": "EXTERNAL_COMMIT"}
    )
    try:
        report = await Replayer(agent).replay_script(script)
        assert report.failed == 1
        assert report.results[0].error_code == "ERR_APPROVAL_REQUIRED"
        assert not any(call["kind"] == "click" for call in agent.executor.calls)
        original = agent.perception.capture

        async def ax_capture(prefer_ax=True):
            return await original(prefer_ax=True)

        agent.perception.capture = ax_capture
        report = await Replayer(agent).replay_script(script)
        assert report.failed == 1
        assert report.results[0].error_code == "ERR_APPROVAL_REQUIRED"
        assert not any(call["kind"] == "click" for call in agent.executor.calls)
    finally:
        await agent.close()


async def test_replay_point_target_requires_same_snapshot_or_explicit_relocation():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    script = Script(steps=[ScriptStep(1, "click", "", "point", {"at": [1.0, 2.0]})])
    try:
        report = await Replayer(agent).replay_script(script)
        assert report.failed == 1
        assert report.results[0].error_code == "ERR_FINGERPRINT_DRIFT"
        assert not any(call["kind"] == "click" for call in agent.executor.calls)
    finally:
        await agent.close()


async def test_replay_interrupted_step_does_not_reexecute(tmp_path):
    agent = DesktopAgent(OsaConfig(stub_mode=True))

    class PassingAsserter:
        async def assert_changed(self, before, after, expected=None):
            from os_agent.action import FrameAssertion

            return FrameAssertion(ok=True, changed=True, changed_ratio=1.0)

    agent.asserter = PassingAsserter()
    script = Script(steps=[ScriptStep(1, "click", "OK", "ax", {"at": [1.0, 2.0]})])
    path = str(tmp_path / "replay.jsonl")
    try:
        first = await Replayer(agent).replay_script(script, idempotency_key="crash", ledger_path=path)
        assert first.passed == 1
        records = [json.loads(line) for line in open(path)]
        for record in records:
            if record["status"] == "done":
                record["status"] = "in_progress"
        with open(path, "w") as fh:
            for record in records:
                fh.write(json.dumps(record) + "\n")
        resumed = await Replayer(agent).replay_script(script, idempotency_key="crash", ledger_path=path)
        assert resumed.failed == 1
        assert resumed.results[0].error_code == "ERR_TRANSACTION_RECOVERY_REQUIRED"
        assert [call["kind"] for call in agent.executor.calls].count("click") == 1
    finally:
        await agent.close()


async def test_transaction_digest_includes_postconditions():
    request = make_request()
    changed = ActRequest(
        task_id=request.task_id,
        action_id=request.action_id,
        idempotency_key=request.idempotency_key,
        verb=request.verb,
        deadline=request.deadline,
        parameters=request.parameters,
        side_effect_class=request.side_effect_class,
        postconditions=(Postcondition(kind="ax_exists", path="AXWindow", expected=True),),
    )
    assert TransactionJournal.request_digest(request) != TransactionJournal.request_digest(changed)


async def test_replay_uses_durable_journal_without_idempotency_key(tmp_path):
    agent = DesktopAgent(OsaConfig(stub_mode=True))

    class PassingAsserter:
        async def assert_changed(self, before, after, expected=None):
            from os_agent.action import FrameAssertion

            return FrameAssertion(ok=True, changed=True, changed_ratio=1.0)

    agent.asserter = PassingAsserter()
    script = Script(steps=[ScriptStep(1, "click", "OK", "ax", {"at": [1.0, 2.0]})])
    try:
        first = await Replayer(agent).replay_script(script)
        second = await Replayer(agent).replay_script(script)
        assert first.passed == 1
        assert second.passed == 1
        assert [call["kind"] for call in agent.executor.calls].count("click") == 1
        assert agent.transactions.get("replay:anonymous:1:click").state is TransactionState.COMPLETED
    finally:
        await agent.close()


async def test_replay_ledger_key_scopes_durable_duplicate(tmp_path):
    agent = DesktopAgent(OsaConfig(stub_mode=True))

    class PassingAsserter:
        async def assert_changed(self, before, after, expected=None):
            from os_agent.action import FrameAssertion

            return FrameAssertion(ok=True, changed=True, changed_ratio=1.0)

    agent.asserter = PassingAsserter()
    script = Script(steps=[ScriptStep(1, "click", "OK", "ax", {"at": [1.0, 2.0]})])
    try:
        first = await Replayer(agent).replay_script(
            script, idempotency_key="run-a", ledger_path=str(tmp_path / "a.jsonl")
        )
        report = await Replayer(agent).replay_script(
            script, idempotency_key="run-b", ledger_path=str(tmp_path / "b.jsonl")
        )
        resumed = await Replayer(agent).replay_script(
            script, idempotency_key="run-b", ledger_path=str(tmp_path / "b.jsonl")
        )
        assert first.passed == 1
        assert report.passed == 1
        assert resumed.passed == 1
        assert [call["kind"] for call in agent.executor.calls].count("click") == 2
    finally:
        await agent.close()


async def test_recording_external_commit_requires_approval():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    recording = Recording(
        steps=[Step(seq=1, kind="click", at=[1.0, 2.0], ts=0.0)],
        meta={"side_effect": "EXTERNAL_COMMIT"},
    )
    try:
        report = await Replayer(agent).replay_recording(recording)
        assert report.failed == 1
        assert report.results[0].error_code in {"ERR_L3_COMMIT_HANDOFF", "ERR_ACTION_NOT_ALLOWLISTED"}
        assert not any(call["kind"] == "click" for call in agent.executor.calls)
    finally:
        await agent.close()


async def test_failed_replay_assertion_does_not_hide_transaction_error():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    script = Script(steps=[ScriptStep(1, "click", "OK", "ax", {"at": [1.0, 2.0]})], meta={"side_effect": "UNKNOWN"})
    try:
        report = await Replayer(agent).replay_script(script)
        assert report.failed == 1
        assert report.results[0].error_code == "ERR_SIDE_EFFECT_UNKNOWN"
        assert "unknown" in report.results[0].error.lower()
        assert not any(
            call["kind"] in {"click", "type_text", "key_press", "scroll", "drag"} for call in agent.executor.calls
        )
    finally:
        await agent.close()


async def test_replay_validates_original_target_instead_of_reissuing_point_target():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    original = await agent.observe()
    target = agent.targets.issue(original, Locator(kind="point", x=1.0, y=2.0))

    async def changed_observe(task_id=""):
        return replace(original, generation=original.generation + 1)

    agent.observe = changed_observe
    request = replace(make_request(), target=target, parameters={"x": 1.0, "y": 2.0, "replay": True})
    try:
        result = await agent.execute(request)
        assert result.status is ActStatus.STALE_TARGET
        assert result.error_code == "ERR_GENERATION_CHANGED"
        assert not any(call["kind"] == "click" for call in agent.executor.calls)
    finally:
        await agent.close()
