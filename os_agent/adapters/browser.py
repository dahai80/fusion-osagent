from __future__ import annotations

import asyncio
import base64
import json
import threading
from typing import Any

from fusion_core import get_logger

from os_agent.adapters.base import Screenshot
from os_agent.config import OsaConfig
from os_agent.drivers import project_browser_nodes

log = get_logger("os_agent.adapters.browser")

try:
    from fusion_browser_client import FBError, FusionBrowserClient, SessionInfo

    BROWSER_CLIENT_AVAILABLE = True
except ImportError:
    FBError = Exception
    FusionBrowserClient = None
    SessionInfo = None
    BROWSER_CLIENT_AVAILABLE = False
    log.warning("fusion-browser-client not installed; browser adapter disabled (pip install 'fusion-osagent[browser]')")


def _node_dict(node: Any) -> dict[str, Any]:
    if isinstance(node, dict):
        return node
    bbox = getattr(node, "bbox", None)
    return {
        "node_id": getattr(node, "nodeId", ""),
        "role": getattr(node, "role", ""),
        "name": getattr(node, "name", ""),
        "current_value": getattr(node, "currentValue", ""),
        "is_disabled": getattr(node, "isDisabled", False),
        "bbox": {
            "x": getattr(bbox, "x", None),
            "y": getattr(bbox, "y", None),
            "width": getattr(bbox, "width", None),
            "height": getattr(bbox, "height", None),
        }
        if bbox is not None
        else None,
    }


def _browser_screenshot(state: SessionInfo) -> Screenshot:
    document, elements = project_browser_nodes([_node_dict(node) for node in state.interactiveNodes])
    document.update({"url": state.url, "title": state.title, "ax_tree_markdown": state.axTreeMarkdown})
    # fusion-browser#46: the engine reports the bbox coordinate space plus viewport /
    # screenshot dimensions. Bind L1 geometry only when the full evidence set is present;
    # otherwise keep the honest downgrade marker (old engines, error responses).
    dims_ok = all(
        isinstance(getattr(state, name, None), int) and getattr(state, name) > 0
        for name in ("viewportWidth", "viewportHeight", "screenshotWidth", "screenshotHeight")
    )
    dsf = getattr(state, "deviceScaleFactor", None)
    verified = (
        getattr(state, "bboxCoordinateSpace", None) == "css_pixels"
        and dims_ok
        and isinstance(dsf, (int, float))
        and not isinstance(dsf, bool)
        and dsf > 0
    )
    if verified:
        meta_status = "css_pixels_verified"
        width, height = state.screenshotWidth, state.screenshotHeight
        scale_factor = float(dsf)
        evidence = {
            "bbox_coordinate_space": state.bboxCoordinateSpace,
            "viewport_width": state.viewportWidth,
            "viewport_height": state.viewportHeight,
            "screenshot_width": state.screenshotWidth,
            "screenshot_height": state.screenshotHeight,
            "device_scale_factor": float(dsf),
        }
    else:
        meta_status = "protocol_dimensions_required"
        width, height, scale_factor = None, None, 1.0
        evidence = {}
    log.info(
        "browser screenshot coordinate_space=%s width=%s height=%s scale=%s",
        meta_status,
        width,
        height,
        scale_factor,
    )
    return Screenshot(
        png_b64=base64.b64encode(state.screenshotPng).decode() if state.screenshotPng else None,
        width=width,
        height=height,
        scale_factor=scale_factor,
        node_tree=json.dumps(document, ensure_ascii=False, separators=(",", ":")),
        meta={
            "driver_id": "browser",
            "page_id": state.url,
            "app_id": "fusion-browser",
            "window_id": state.sessionId,
            "elements": elements,
            "coordinate_space_status": meta_status,
            **evidence,
        },
    )


class BrowserAdapter:
    name = "browser"

    def __init__(self, cfg: OsaConfig) -> None:
        if not BROWSER_CLIENT_AVAILABLE:
            raise RuntimeError(
                "fusion-browser-client is not installed; install with pip install 'fusion-osagent[browser]'"
            )
        self.cfg = cfg
        self._client: FusionBrowserClient | None = None
        self._session: str | None = None
        self._rpc_lock = threading.Lock()

    def _ensure_session_sync(self) -> str:
        if self._session is not None:
            return self._session
        if self._client is None:
            self._client = FusionBrowserClient(socket_path=self.cfg.browser_sock, token=self.cfg.browser_token or None)
        self._session = self._client.create_session()
        log.info("browser session created session=%s", self._session)
        return self._session

    def _call_sync(self, operation: str, **kwargs: Any) -> Any:
        with self._rpc_lock:
            session = self._ensure_session_sync()
            assert self._client is not None
            method = getattr(self._client, operation)
            return method(session, **kwargs)

    async def _call(self, operation: str, **kwargs: Any) -> Any:
        try:
            return await asyncio.to_thread(self._call_sync, operation, **kwargs)
        except FBError as exc:
            log.error("browser operation=%s code=%s retryable=%s", operation, exc.code, exc.retryable)
            return {"ok": False, "outcome": "unknown", "error": exc.code, "retryable": False}
        except OSError as exc:
            log.error("browser operation=%s transport error=%s", operation, type(exc).__name__)
            return {"ok": False, "outcome": "unknown", "error": "transport failure", "retryable": False}

    async def screenshot(self) -> Screenshot:
        state = await self._call("screenshot")
        if isinstance(state, dict):
            return Screenshot(png_b64=None, width=None, height=None, scale_factor=1.0, node_tree=None)
        return _browser_screenshot(state)

    async def click(self, node_id: str) -> dict:
        state = await self._call("click", node_id=node_id)
        if isinstance(state, dict):
            return state
        log.info("browser click succeeded node=%s", node_id)
        return {"ok": True, "url": state.url}

    async def type_text(self, node_id: str, text: str) -> dict:
        state = await self._call("type_text", node_id=node_id, text=text)
        if isinstance(state, dict):
            return state
        log.info("browser type succeeded node=%s length=%d", node_id, len(text))
        return {"ok": True, "url": state.url}

    async def scroll(self, delta_y: float = 300.0) -> dict:
        # fusion-browser#45/#48: the official client takes an explicit vertical scroll
        # delta (wire key scroll_delta_y). A client older than the contract has no such
        # parameter and raises TypeError — fail closed rather than crash.
        try:
            state = await self._call("scroll", scroll_delta_y=float(delta_y))
        except TypeError:
            log.error(
                "browser scroll unavailable: installed official client lacks scroll_delta_y; upgrade fusion-browser-client"
            )
            return {"ok": False, "error_code": "ERR_UNSUPPORTED_BROWSER_ACTION", "error": "scroll contract unavailable"}
        if isinstance(state, dict):
            return state
        log.info("browser scroll succeeded delta_y=%s", delta_y)
        return {"ok": True, "url": state.url}

    async def navigate(self, url: str) -> dict:
        state = await self._call("navigate", url=url)
        if isinstance(state, dict):
            return state
        log.info("browser navigate succeeded url=%s", state.url)
        return {"ok": True, "url": state.url}

    def _close_sync(self) -> None:
        with self._rpc_lock:
            if self._client is not None and self._session:
                try:
                    self._client.close_session(self._session)
                except (FBError, OSError) as exc:
                    log.warning("browser session close failed error=%s", type(exc).__name__)
            if self._client is not None:
                self._client.close()
            self._session = None

    async def close(self) -> None:
        await asyncio.to_thread(self._close_sync)
        log.info("browser adapter closed")

    async def health(self) -> bool:
        try:
            await asyncio.to_thread(self._ensure_session_sync)
            return True
        except (FBError, OSError) as exc:
            log.warning("browser health failed error=%s", type(exc).__name__)
            return False


class StubBrowserAdapter:
    name = "browser-stub"

    def __init__(self, cfg: OsaConfig) -> None:
        self.cfg = cfg
        self.calls: list[dict] = []
        self._url = "about:blank"
        self._title = "stub"
        self._nodes = [
            {
                "node_id": "e1",
                "role": "link",
                "name": "Search",
                "bbox": {"x": 20, "y": 20, "width": 100, "height": 32},
            },
            {
                "node_id": "e2",
                "role": "textbox",
                "name": "Query",
                "current_value": "",
                "bbox": {"x": 20, "y": 70, "width": 200, "height": 32},
            },
        ]
        self._shot = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M8AAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
        log.info("stub browser ready")

    async def screenshot(self) -> Screenshot:
        self.calls.append({"kind": "screenshot"})
        document, elements = project_browser_nodes(self._nodes)
        document.update({"url": self._url, "title": self._title})
        return Screenshot(
            png_b64=self._shot,
            width=1280,
            height=800,
            scale_factor=1.0,
            node_tree=json.dumps(document, separators=(",", ":")),
            meta={
                "driver_id": self.name,
                "page_id": self._url,
                "app_id": "fusion-browser",
                "window_id": "stub-session",
                "elements": elements,
            },
        )

    async def click(self, node_id: str) -> dict:
        self.calls.append({"kind": "click", "node_id": node_id})
        return {"ok": True, "url": self._url}

    async def type_text(self, node_id: str, text: str) -> dict:
        self.calls.append({"kind": "type_text", "node_id": node_id})
        for node in self._nodes:
            if node["node_id"] == node_id:
                node["current_value"] = text
        log.info("stub browser type node=%s length=%d", node_id, len(text))
        return {"ok": True, "url": self._url}

    async def scroll(self, delta_y: float = 300.0) -> dict:
        self.calls.append({"kind": "scroll", "delta_y": delta_y})
        return {"ok": True, "url": self._url}

    async def navigate(self, url: str) -> dict:
        self.calls.append({"kind": "navigate", "url": url})
        self._url = url
        self._title = "stub next"
        return {"ok": True, "url": url}

    async def visual_click(self, query: str) -> dict:
        self.calls.append({"kind": "visual_click", "query": query})
        return {"ok": True, "x": 70, "y": 36}

    async def close(self) -> None:
        log.info("stub browser closed")

    async def health(self) -> bool:
        return True
