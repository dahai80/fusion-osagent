import time

import pytest

from os_agent.api import DesktopAgent
from os_agent.config import OsaConfig
from os_agent.contracts import ActRequest, ActStatus, SideEffect


async def test_controlled_bypass_denies_every_capability_by_default():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        capabilities = agent.declarative_capabilities()
        assert capabilities == {"file": False, "network": False, "process": False, "arbitrary_exec": False}
        with pytest.raises(ValueError, match="not allowlisted"):
            await agent.execute_declarative_plan(
                {"schema_version": "1.0", "operations": [{"request": "not-a-request"}]}
            )
    finally:
        await agent.close()


async def test_controlled_bypass_rejects_code_and_dangerous_operations():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        with pytest.raises(ValueError, match="declarative operations"):
            await agent.execute_declarative_plan(
                {"schema_version": "1.0", "operations": [{"code": "import os; os.system('id')"}]},
                allowed_verbs={"exec", "click"},
            )
        request = ActRequest(
            task_id="desktop-agent",
            action_id="network-1",
            idempotency_key="network-1",
            verb="http_request",
            deadline=time.time() + 10,
            side_effect_class=SideEffect.REVERSIBLE,
        )
        with pytest.raises(ValueError, match="not allowlisted"):
            await agent.execute_declarative_plan(
                {"schema_version": "1.0", "operations": [{"request": request}]},
                allowed_verbs={"http_request"},
            )
    finally:
        await agent.close()


async def test_controlled_bypass_uses_shared_transaction_path():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        request = ActRequest(
            task_id="desktop-agent",
            action_id="click-1",
            idempotency_key="click-1",
            verb="click",
            deadline=time.time() + 10,
            parameters={"x": 12, "y": 20},
            side_effect_class=SideEffect.REVERSIBLE,
        )
        results = await agent.execute_declarative_plan(
            {"schema_version": "1.0", "operations": [{"request": request}]},
            allowed_verbs={"click"},
        )
        assert [result.status for result in results] == [ActStatus.SUCCEEDED]
        assert any(call["kind"] == "click" for call in agent.executor.calls)
    finally:
        await agent.close()


async def test_controlled_bypass_stops_after_failed_operation_without_retry():
    agent = DesktopAgent(OsaConfig(stub_mode=True))
    try:
        first = ActRequest(
            task_id="desktop-agent",
            action_id="key-1",
            idempotency_key="key-1",
            verb="type",
            deadline=time.time() + 10,
            text="unapproved",
            side_effect_class=SideEffect.UNKNOWN,
        )
        second = ActRequest(
            task_id="desktop-agent",
            action_id="click-2",
            idempotency_key="click-2",
            verb="click",
            deadline=time.time() + 10,
            parameters={"x": 12, "y": 20},
            side_effect_class=SideEffect.REVERSIBLE,
        )
        results = await agent.execute_declarative_plan(
            {"schema_version": "1.0", "operations": [{"request": first}, {"request": second}]},
            allowed_verbs={"type", "click"},
        )
        assert len(results) == 1
        assert results[0].status is ActStatus.DENIED
        assert all(call["kind"] != "click" for call in agent.executor.calls)
    finally:
        await agent.close()
