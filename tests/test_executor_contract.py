import pytest

from os_agent.adapters.base import Locator
from os_agent.adapters.executor import ExecutorAdapter, StubExecutorAdapter
from os_agent.config import OsaConfig


class RecordingExecutor:
    # Stands in for FusionSandboxExecutor and records gui_action payloads.

    def __init__(self):
        self.actions = []

    def gui_action(self, action: dict):
        self.actions.append(action)

        class _R:
            ok = True
            error = None
            node_tree = None
            screenshot_png_b64 = None
            screenshot_width = None
            screenshot_height = None

        return _R()


def make_real() -> tuple[ExecutorAdapter, RecordingExecutor]:
    adapter = ExecutorAdapter(OsaConfig())
    fake = RecordingExecutor()
    adapter._ex = fake
    return adapter, fake


@pytest.mark.asyncio
async def test_click_sends_ax_position_in_logical_points():
    adapter, fake = make_real()
    await adapter.click(Locator(kind="point", x=50.0, y=60.0))
    assert fake.actions == [{"kind": "click", "ax_position": [50.0, 60.0]}]


@pytest.mark.asyncio
async def test_click_button_variants_map_to_executor_kinds():
    adapter, fake = make_real()
    await adapter.click(Locator(kind="point", x=1.0, y=2.0), button="double")
    await adapter.click(Locator(kind="point", x=1.0, y=2.0), button="right")
    await adapter.click(Locator(kind="point", x=1.0, y=2.0), button="hover")
    assert [a["kind"] for a in fake.actions] == ["double_click", "right_click", "hover"]
    assert all(a["ax_position"] == [1.0, 2.0] for a in fake.actions)


@pytest.mark.asyncio
async def test_scroll_sends_integer_deltas_and_logical_at():
    adapter, fake = make_real()
    await adapter.scroll(Locator(kind="point", x=30.0, y=40.0), 0.0, -3.5)
    assert fake.actions == [{"kind": "scroll", "dx": 0, "dy": -3, "at": [30.0, 40.0]}]


@pytest.mark.asyncio
async def test_drag_and_move_path_use_logical_points():
    adapter, fake = make_real()
    await adapter.drag(Locator(kind="point", x=1.0, y=2.0), Locator(kind="point", x=3.0, y=4.0))
    await adapter.move_path([(5.0, 6.0), (7.0, 8.0)])
    assert fake.actions[0] == {"kind": "drag", "from": [1.0, 2.0], "to": [3.0, 4.0]}
    assert fake.actions[1:] == [
        {"kind": "hover", "ax_position": [5.0, 6.0]},
        {"kind": "hover", "ax_position": [7.0, 8.0]},
    ]


@pytest.mark.asyncio
async def test_stub_executor_matches_real_contract():
    stub = StubExecutorAdapter(OsaConfig(stub_mode=True))
    await stub.click(Locator(kind="point", x=50.0, y=60.0))
    await stub.scroll(Locator(kind="point", x=30.0, y=40.0), 0.0, -3.0)
    await stub.move_path([(5.0, 6.0), (7.0, 8.0)])
    click = stub.calls[0]
    scroll = stub.calls[1]
    hovers = stub.calls[2:]
    assert click["kind"] == "click" and click["ax_position"] == [50.0, 60.0]
    assert "at" not in click
    assert scroll["dx"] == 0 and scroll["dy"] == -3 and scroll["at"] == [30.0, 40.0]
    assert all(h["ax_position"] == [x, y] for h, (x, y) in zip(hovers, [(5.0, 6.0), (7.0, 8.0)], strict=False))


def test_executor_disable_bundle_allowlist_from_env(monkeypatch):
    for val in ("1", "true", "YES", "on"):
        monkeypatch.setenv("OSA_EXECUTOR_DISABLE_BUNDLE_ALLOWLIST", val)
        assert OsaConfig().executor_disable_bundle_allowlist is True, val
    for val in ("", "0", "false", "off"):
        monkeypatch.setenv("OSA_EXECUTOR_DISABLE_BUNDLE_ALLOWLIST", val)
        assert OsaConfig().executor_disable_bundle_allowlist is False, val


def test_executor_disable_bundle_allowlist_default(monkeypatch):
    monkeypatch.delenv("OSA_EXECUTOR_DISABLE_BUNDLE_ALLOWLIST", raising=False)
    assert OsaConfig().executor_disable_bundle_allowlist is False


def test_executor_adapter_passes_disable_bundle_allowlist(monkeypatch):
    import sys
    import types

    captured = {}

    class FakeResult:
        ok = True
        error = None
        node_tree = None

    class FakeExecutor:
        def __init__(self, sock_path=None, disable_bundle_allowlist=False):
            captured["sock_path"] = sock_path
            captured["disable_bundle_allowlist"] = disable_bundle_allowlist

        def gui_action(self, action):
            return FakeResult()

    fake_mod = types.ModuleType("fusion_executor")
    fake_mod.FusionSandboxExecutor = FakeExecutor
    monkeypatch.setitem(sys.modules, "fusion_executor", fake_mod)
    cfg = OsaConfig(executor_disable_bundle_allowlist=True)
    adapter = ExecutorAdapter(cfg)
    adapter._ensure()
    assert captured["disable_bundle_allowlist"] is True
    cfg2 = OsaConfig()
    adapter2 = ExecutorAdapter(cfg2)
    adapter2._ensure()
    assert captured["disable_bundle_allowlist"] is False
