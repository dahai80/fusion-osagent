from __future__ import annotations

from typing import Any

from fusion_core import get_logger

log = get_logger("os_agent.drivers")

DEFAULT_BROWSER_ELEMENT_LIMIT = 256


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def project_browser_nodes(
    nodes: list[dict[str, Any]], *, max_elements: int = DEFAULT_BROWSER_ELEMENT_LIMIT
) -> tuple[dict[str, Any], tuple[dict[str, Any], ...]]:
    limit = max(1, max_elements)
    projected = []
    elements = []
    for node in nodes[:limit]:
        if not isinstance(node, dict):
            continue
        node_id = node.get("node_id", node.get("nodeId"))
        if not isinstance(node_id, str) or not node_id:
            continue
        role = str(node.get("role") or "").strip()
        name = str(node.get("name") or "")
        bbox = node.get("bbox") if isinstance(node.get("bbox"), dict) else {}
        frame = [_number(bbox.get(key)) for key in ("x", "y", "width", "height")]
        if any(value is None or value < 0 for value in frame) or frame[2] <= 0 or frame[3] <= 0:
            frame = None
        value = node.get("current_value", node.get("currentValue", ""))
        item = {
            "role": f"AX{role[:1].upper()}{role[1:]}",
            "label": name,
            "title": name,
            "value": str(value),
            "identifier": node_id,
        }
        if frame is not None:
            item["frame"] = frame
        projected.append(item)
        elements.append(
            {
                "node_id": node_id,
                "role": role,
                "name": name,
                "disabled": bool(node.get("is_disabled", node.get("isDisabled", False))),
                "bbox": frame,
            }
        )
    if len(nodes) > limit:
        log.warning("browser element projection capped total=%d limit=%d", len(nodes), limit)
    return {
        "role": "AXWebArea",
        "identifier": "browser-root",
        "children": projected,
    }, tuple(elements)
