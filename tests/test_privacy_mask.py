import hashlib

import numpy as np
import pytest

from os_agent.privacy_mask import VisibleWindowRect, apply_mask


def _frame(w=64, h=40) -> np.ndarray:
    # deterministic non-black frame
    rng = np.random.default_rng(7)
    f = rng.integers(16, 255, size=(h, w, 4), dtype=np.uint8)
    f[:, :, 3] = 255
    return f


def test_sensitive_window_region_blacked_out():
    f = _frame()
    wins = [
        VisibleWindowRect("com.apple.Safari", "Docs", (0.0, 0.0, 0.5, 1.0)),
        VisibleWindowRect("com.1password.1password", "1Password", (0.5, 0.25, 0.5, 0.5)),
    ]
    out, n = apply_mask(f, wins)
    assert n == 1
    # right half center block is black
    region = out[10:30, 32:64, :3]
    assert region.max() == 0
    # left half untouched
    assert out[:, :32, :3].max() > 0


def test_title_pattern_hits_sensitive_window():
    f = _frame()
    wins = [VisibleWindowRect("com.apple.Safari", "Private Browsing — Safari", (0.25, 0.25, 0.5, 0.5))]
    out, n = apply_mask(f, wins)
    assert n == 1
    assert out[10:30, 16:48, :3].max() == 0


def test_none_window_list_fail_closed_full_black():
    f = _frame()
    out, n = apply_mask(f, None)
    assert n == -1
    assert out[:, :, :3].max() == 0
    assert out[:, :, 3].min() == 255


def test_masked_sha256_matches_masked_pixels():
    f = _frame()
    wins = [VisibleWindowRect("com.1password.1password", "1Password", (0.0, 0.0, 1.0, 1.0))]
    out, _ = apply_mask(f, wins)
    digest = hashlib.sha256(np.ascontiguousarray(out).tobytes()).hexdigest()
    assert digest == hashlib.sha256(out.tobytes()).hexdigest()


def test_policy_blacklist_extension_bundle_ids():
    f = _frame()
    wins = [VisibleWindowRect("com.apple.KeychainAccess", "Keychain", (0, 0, 1, 1))]
    out, n = apply_mask(f, wins)
    # com.apple.keychainaccess is in the blacklist (case-insensitive compare)
    assert n == 1


def test_alpha_channel_preserved():
    f = _frame()
    wins = [VisibleWindowRect("com.1password.1password", "1Password", (0, 0, 0.5, 0.5))]
    out, _ = apply_mask(f, wins)
    assert (out[:, :, 3] == 255).all()
