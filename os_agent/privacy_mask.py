"""Window-level privacy masking for the fusion-shm desk plane (review-1230 P2).

The AX-node masker in mask.py covers the VLM path. Frames published to
fusion-shm (read by fusion-desk and fusion-vla) need window-rect masking:
sensitive windows are blacked out of the BGRA frame before it enters the
ring, and when the visible-window list cannot be obtained the whole frame
is blacked (fail-closed — never raw pixels over the shared-memory plane).

The bundle-id blacklist extends the sensitive-window rules; matching is
case-insensitive on the full bundle id and on window titles.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from fusion_core import get_logger

log = get_logger("os_agent.privacy_mask")

DENIED_BUNDLE_IDS = frozenset(
    {
        "com.1password.1password",
        "com.agilebits.onepassword7",
        "com.bitwarden.desktop",
        "com.apple.keychainaccess",
        "com.apple.securityagent",
        "com.apple.systempreferences",
    }
)

DENIED_TITLE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(incognito|private browsing|无痕浏览|密码|网银|支付密码)"),
)


@dataclass(frozen=True, slots=True)
class VisibleWindowRect:
    bundle_id: str
    title: str
    # normalized bbox [x, y, w, h] relative to the display, each 0.0..1.0
    norm_bbox: tuple[float, float, float, float]


def is_sensitive(win: VisibleWindowRect) -> bool:
    if win.bundle_id.lower() in DENIED_BUNDLE_IDS:
        return True
    return any(p.search(win.title) for p in DENIED_TITLE_PATTERNS)


def apply_mask(
    bgra: np.ndarray,
    visible_windows: list[VisibleWindowRect] | None,
) -> tuple[np.ndarray, int]:
    """Mask sensitive windows in-place; returns (frame, masked_count).

    visible_windows=None means the window list is unavailable — fail closed
    and black the entire frame (masked_count=-1). The alpha channel is kept
    opaque so downstream consumers never see transparent leakage.
    """
    h, w, _ = bgra.shape
    if visible_windows is None:
        log.warning("privacy mask fail-closed: window list unavailable, full-frame black")
        bgra[:, :, :3] = 0
        bgra[:, :, 3] = 255
        return bgra, -1

    masked = 0
    for win in visible_windows:
        if not is_sensitive(win):
            continue
        nx, ny, nw, nh = win.norm_bbox
        x0 = max(0, min(w, int(nx * w)))
        y0 = max(0, min(h, int(ny * h)))
        x1 = max(x0, min(w, int((nx + nw) * w)))
        y1 = max(y0, min(h, int((ny + nh) * h)))
        if x1 > x0 and y1 > y0:
            bgra[y0:y1, x0:x1, :3] = 0
            bgra[y0:y1, x0:x1, 3] = 255
            masked += 1
    if masked:
        log.info("privacy mask: %d sensitive window(s) blacked out", masked)
    return bgra, masked
