import importlib
import sys

import pytest

from os_agent.config import OsaConfig


def _hide_client(monkeypatch):
    monkeypatch.setitem(sys.modules, "fusion_browser_client", None)


def _restore_and_reload():
    sys.modules.pop("fusion_browser_client", None)
    import os_agent.adapters.browser as browser_mod

    importlib.reload(browser_mod)


def test_browser_adapter_missing_client_raises_clear_error(monkeypatch):
    _hide_client(monkeypatch)
    import os_agent.adapters.browser as browser_mod

    importlib.reload(browser_mod)
    try:
        with pytest.raises(RuntimeError, match="fusion-browser-client"):
            browser_mod.BrowserAdapter(OsaConfig())
    finally:
        _restore_and_reload()


def test_api_real_mode_fails_soft_without_browser_client(monkeypatch):
    _hide_client(monkeypatch)
    import os_agent.adapters.browser as browser_mod

    importlib.reload(browser_mod)
    from os_agent.api import DesktopAgent

    try:
        agent = DesktopAgent(OsaConfig(stub_mode=False))
        assert agent.browser is None
    finally:
        _restore_and_reload()
    agent = DesktopAgent(OsaConfig(stub_mode=False))
    assert agent.browser is not None
    import asyncio

    asyncio.run(agent.close())
