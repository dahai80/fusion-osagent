from __future__ import annotations

import json
from types import SimpleNamespace

from os_agent.adapters.base import Locator
from os_agent.adapters.executor import ExecutorAdapter, StubExecutorAdapter
from os_agent.adapters.vm_executor import StubVmExecutorAdapter, VmExecutorAdapter
from os_agent.api import DesktopAgent
from os_agent.capabilities import CAPABILITY_FIELDS
from os_agent.config import OsaConfig


def capability_payload(**overrides):
    payload = {
        "background_read": False,
        "background_write": False,
        "requires_focus": True,
        "guest_ax": False,
        "idempotency_support": False,
    }
    payload.update(overrides)
    return payload


async def test_vm_stub_is_guest_isolation_not_host_background():
    agent = DesktopAgent(OsaConfig(stub_mode=True, sandbox_mode="vm"))
    try:
        capabilities = await agent.capabilities()
        assert capabilities.execution_scope == "guest"
        assert capabilities.isolated_from_host is True
        assert capabilities.source == "stub"
        assert capabilities.error_code is None
        for field in CAPABILITY_FIELDS:
            assert isinstance(getattr(capabilities, field), bool)
        assert capabilities.background_read is False
        assert capabilities.background_write is False
        assert capabilities.requires_focus is True
        assert capabilities.guest_ax is False
        assert capabilities.idempotency_support is False
    finally:
        await agent.close()


async def test_host_executor_queries_upstream_instead_of_optimistic_defaults():
    adapter = ExecutorAdapter(OsaConfig())

    class FakeExecutor:
        def __init__(self):
            self.actions = []

        def gui_action(self, action):
            self.actions.append(action)
            return SimpleNamespace(ok=False, error="unknown action", node_tree=None)

    fake = FakeExecutor()
    adapter._ex = fake
    capabilities = await adapter.capabilities()
    assert fake.actions == [{"kind": "capabilities"}]
    assert capabilities.execution_scope == "host"
    assert capabilities.isolated_from_host is False
    assert capabilities.source == "unavailable"
    assert capabilities.error_code == "ERR_CAPABILITIES_UNAVAILABLE"
    for field in CAPABILITY_FIELDS:
        assert getattr(capabilities, field) is None


async def test_host_executor_accepts_only_complete_boolean_live_metadata():
    adapter = ExecutorAdapter(OsaConfig())

    class FakeExecutor:
        def __init__(self, payload):
            self.payload = payload
            self.calls = 0

        def capabilities(self):
            self.calls += 1
            return self.payload

    complete = FakeExecutor(capability_payload(background_read=True, idempotency_support=True))
    adapter._ex = complete
    capabilities = await adapter.capabilities()
    assert complete.calls == 1
    assert capabilities.source == "live"
    assert capabilities.error_code is None
    assert capabilities.background_read is True
    assert capabilities.background_write is False
    assert capabilities.idempotency_support is True

    partial = FakeExecutor({"background_read": True})
    adapter._ex = partial
    capabilities = await adapter.capabilities()
    assert partial.calls == 1
    assert capabilities.source == "unavailable"
    assert capabilities.error_code == "ERR_INVALID_CAPABILITIES"
    for field in CAPABILITY_FIELDS:
        assert getattr(capabilities, field) is None


async def test_executor_gui_result_capability_payload_is_json_object():
    adapter = ExecutorAdapter(OsaConfig())

    class FakeExecutor:
        def gui_action(self, action):
            assert action == {"kind": "capabilities"}
            return SimpleNamespace(ok=True, error=None, node_tree=json.dumps(capability_payload()))

    adapter._ex = FakeExecutor()
    capabilities = await adapter.capabilities()
    assert capabilities.source == "live"
    assert capabilities.background_read is False
    assert capabilities.requires_focus is True


async def test_vm_queries_running_guest_without_starting_or_restoring_it():
    adapter = VmExecutorAdapter(OsaConfig(sandbox_mode="vm", vm_name="task-vm"))

    class FakeMailbox:
        def __init__(self):
            self.calls = []

        def call(self, command, arguments, timeout):
            self.calls.append((command, arguments, timeout))
            return capability_payload()

    class FakeFleet:
        def __init__(self):
            self.mailbox_client = FakeMailbox()
            self.lifecycle_calls = []

        def mailbox(self, name):
            assert name == "task-vm"
            return self.mailbox_client

        def start(self, name):
            self.lifecycle_calls.append(("start", name))

        def restore(self, name, golden, force=False):
            self.lifecycle_calls.append(("restore", name, golden, force))

    fleet = FakeFleet()
    adapter._fleet = fleet
    capabilities = await adapter.capabilities()
    assert fleet.mailbox_client.calls == [("capabilities", {}, 5.0)]
    assert fleet.lifecycle_calls == []
    assert capabilities.execution_scope == "guest"
    assert capabilities.isolated_from_host is True
    assert capabilities.background_write is False
    assert capabilities.guest_ax is False


async def test_vm_unsupported_actions_fail_before_guest_dispatch(monkeypatch):
    adapter = VmExecutorAdapter(OsaConfig(sandbox_mode="vm"))

    def unexpected_dispatch():
        raise AssertionError("unsupported action reached the guest")

    monkeypatch.setattr(adapter, "_ensure", unexpected_dispatch)
    focused = await adapter.focus_app("Safari")
    scrolled = await adapter.scroll(Locator(kind="point", x=10, y=10), dx=5, dy=0)
    for result in (focused, scrolled):
        assert result["ok"] is False
        assert result["error_code"] == "ERR_UNSUPPORTED_CAPABILITY"
        assert result["retryable"] is False
        assert "outcome" not in result


async def test_host_and_vm_stubs_expose_the_same_typed_contract():
    host = await StubExecutorAdapter(OsaConfig(stub_mode=True)).capabilities()
    guest = await StubVmExecutorAdapter(OsaConfig(stub_mode=True, sandbox_mode="vm")).capabilities()
    assert host.execution_scope == "host"
    assert host.isolated_from_host is False
    assert guest.execution_scope == "guest"
    assert guest.isolated_from_host is True
    assert host.background_write is False
    assert guest.background_write is False
    assert host.guest_ax is False
    assert guest.guest_ax is False


async def test_executor_typed_capability_matrix_translated_to_live():
    adapter = ExecutorAdapter(OsaConfig())

    class MatrixModel:
        def model_dump(self):
            return {
                "schema_version": 1,
                "actions": {
                    "screenshot": {
                        "background_read": True,
                        "background_write": False,
                        "requires_focus": False,
                        "guest_ax": False,
                        "idempotency_support": False,
                    },
                    "click": {
                        "background_read": False,
                        "background_write": False,
                        "requires_focus": True,
                        "guest_ax": False,
                        "idempotency_support": False,
                    },
                },
            }

    class FakeExecutor:
        def capabilities(self):
            return MatrixModel()

    adapter._ex = FakeExecutor()
    capabilities = await adapter.capabilities()
    assert capabilities.source == "live"
    assert capabilities.error_code is None
    assert capabilities.background_read is True
    assert capabilities.background_write is False
    assert capabilities.requires_focus is True
    assert capabilities.guest_ax is False
    assert capabilities.idempotency_support is False


async def test_executor_all_false_matrix_stays_denied_and_live():
    adapter = ExecutorAdapter(OsaConfig())

    class MatrixModel:
        def model_dump(self):
            return {
                "schema_version": 1,
                "actions": {
                    "screenshot": {
                        "background_read": False,
                        "background_write": False,
                        "requires_focus": True,
                        "guest_ax": False,
                        "idempotency_support": False,
                    }
                },
            }

    class FakeExecutor:
        def capabilities(self):
            return MatrixModel()

    adapter._ex = FakeExecutor()
    capabilities = await adapter.capabilities()
    assert capabilities.source == "live"
    for field in CAPABILITY_FIELDS:
        value = getattr(capabilities, field)
        if field == "requires_focus":
            assert value is True
        else:
            assert value is False


async def test_vm_fleet_level_capability_metadata_translated():
    adapter = VmExecutorAdapter(OsaConfig(sandbox_mode="vm"))

    class FakeFleet:
        def capabilities(self):
            return {
                "schema_version": "1.0",
                "background_read": False,
                "background_write": False,
                "requires_focus": True,
                "guest_ax": False,
                "idempotency_support": False,
                "guest_helper_actions": ["status", "screenshot", "click", "type", "key", "scroll", "drag"],
            }

    def _no_mailbox(self, name):
        raise AssertionError("mailbox must not be touched for capability metadata")

    FakeFleet.mailbox = _no_mailbox
    adapter._fleet = FakeFleet()
    capabilities = await adapter.capabilities()
    assert capabilities.execution_scope == "guest"
    assert capabilities.isolated_from_host is True
    assert capabilities.source == "live"
    assert capabilities.error_code is None
    assert capabilities.background_write is False
    assert capabilities.guest_ax is False
    assert capabilities.requires_focus is True


async def test_vm_fleet_schema_11_metadata_translated():
    adapter = VmExecutorAdapter(OsaConfig(sandbox_mode="vm"))

    class FakeFleet:
        def capabilities(self):
            return {
                "schema_version": "1.1",
                "background_read": False,
                "background_write": False,
                "requires_focus": True,
                "guest_ax": False,
                "guest_ax_read": True,
                "horizontal_scroll": True,
                "focus_app": True,
                "scale_factor": 2.0,
                "idempotency_support": False,
            }

    adapter._fleet = FakeFleet()
    capabilities = await adapter.capabilities()
    assert capabilities.source == "live"
    assert capabilities.error_code is None
    assert capabilities.guest_ax_read is True
    assert capabilities.horizontal_scroll is True
    assert capabilities.focus_app is True
    assert capabilities.scale_factor == 2.0


async def test_vm_fleet_schema_11_new_fields_absent_default_false():
    adapter = VmExecutorAdapter(OsaConfig(sandbox_mode="vm"))

    class FakeFleet:
        def capabilities(self):
            return {
                "schema_version": "1.1",
                "background_read": False,
                "background_write": False,
                "requires_focus": True,
                "guest_ax": False,
                "idempotency_support": False,
            }

    adapter._fleet = FakeFleet()
    capabilities = await adapter.capabilities()
    assert capabilities.source == "live"
    assert capabilities.guest_ax_read is False
    assert capabilities.horizontal_scroll is False
    assert capabilities.focus_app is False
    assert capabilities.scale_factor is None


async def test_vm_fleet_invalid_scale_factor_rejected():
    adapter = VmExecutorAdapter(OsaConfig(sandbox_mode="vm"))

    class FakeFleet:
        def capabilities(self):
            return {
                "schema_version": "1.1",
                "background_read": False,
                "background_write": False,
                "requires_focus": True,
                "guest_ax": False,
                "idempotency_support": False,
                "scale_factor": "2.0",
            }

    adapter._fleet = FakeFleet()
    capabilities = await adapter.capabilities()
    assert capabilities.source == "unavailable"
    assert capabilities.error_code == "ERR_INVALID_CAPABILITIES"


async def test_matrix_missing_new_fields_aggregate_false():
    adapter = ExecutorAdapter(OsaConfig())

    class MatrixModel:
        def model_dump(self):
            return {
                "schema_version": 1,
                "actions": {
                    "click": {
                        "background_read": True,
                        "background_write": False,
                        "requires_focus": True,
                        "guest_ax": False,
                        "idempotency_support": False,
                    },
                },
            }

    class FakeExecutor:
        def capabilities(self):
            return MatrixModel()

    adapter._ex = FakeExecutor()
    capabilities = await adapter.capabilities()
    assert capabilities.source == "live"
    assert capabilities.guest_ax_read is False
    assert capabilities.horizontal_scroll is False
    assert capabilities.focus_app is False
    assert capabilities.scale_factor is None
    assert capabilities.background_read is True
