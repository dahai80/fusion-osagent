"""fusion-osagent runtime config + coordinate primitives.

Config resolved from env (fusion-core pattern: env first, then sensible defaults).
Coordinate space: single logical-point space at the API layer; adapters convert
to/from physical pixels. scale_factor default 2.0 on Apple Silicon Retina until
fusion-executor E1 exposes a guaranteed scale_factor field.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from fusion_core import get_logger
from fusion_core.config import client_key

log = get_logger("os_agent.config")


def _env_int(key: str, default: int) -> int:
    raw = os.environ.get(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        log.warning("env %s=%r not int, fall back %d", key, raw, default)
        return default


def _env_float(key: str, default: float) -> float:
    raw = os.environ.get(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        log.warning("env %s=%r not float, fall back %s", key, raw, default)
        return default


def _env_bool(key: str, default: bool) -> bool:
    raw = os.environ.get(key)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class OsaConfig:
    fusion_mlx_url: str = field(default_factory=lambda: os.environ.get("FUSION_MLX_URL", "http://localhost:11434/v1"))
    fusion_mlx_api_key: str = field(default_factory=client_key)  # single-point: fusion_core.config (issue #5)
    fast_model: str = field(
        default_factory=lambda: os.environ.get("OSA_FAST_MODEL", "mlx-community/Qwen2.5-VL-7B-Instruct-4bit")
    )
    slow_model: str = field(
        default_factory=lambda: os.environ.get("OSA_SLOW_MODEL", "mlx-community/Qwen2.5-VL-32B-Instruct-4bit")
    )
    executor_sock: str = field(
        default_factory=lambda: os.environ.get(
            "FUSION_EXECUTOR_SOCK", os.path.join(os.path.expanduser("~"), ".fusion-executor", "fe.sock")
        )
    )
    executor_disable_bundle_allowlist: bool = field(
        default_factory=lambda: (
            os.environ.get("OSA_EXECUTOR_DISABLE_BUNDLE_ALLOWLIST", "").strip().lower() in ("1", "true", "yes", "on")
        )
    )
    browser_sock: str = field(
        default_factory=lambda: os.environ.get(
            "OSA_BROWSER_SOCK", os.path.join(os.path.expanduser("~"), ".fusion-browser", "fb.sock")
        )
    )
    browser_token: str = field(default_factory=lambda: os.environ.get("OSA_BROWSER_TOKEN", ""))
    agent_studio_url: str = field(
        default_factory=lambda: os.environ.get("OSA_AGENT_STUDIO_URL", "http://localhost:11440")
    )
    scale_factor: float = field(default_factory=lambda: _env_float("OSA_SCALE_FACTOR", 2.0))
    snapshot_ttl_l1_l2: float = field(default_factory=lambda: _env_float("OSA_SNAPSHOT_TTL_L1_L2", 15.0))
    snapshot_ttl_l3: float = field(default_factory=lambda: _env_float("OSA_SNAPSHOT_TTL_L3", 5.0))
    approval_secret: str = field(default_factory=lambda: os.environ.get("OSA_APPROVAL_SECRET", ""))
    external_commit_allowlist: frozenset[str] = field(
        default_factory=lambda: frozenset(
            item.strip().lower()
            for item in os.environ.get("OSA_EXTERNAL_COMMIT_ALLOWLIST", "").split(",")
            if item.strip()
        )
    )
    step_timeout_ms: int = field(default_factory=lambda: _env_int("OSA_STEP_TIMEOUT_MS", 5000))
    transaction_journal_path: str = field(
        default_factory=lambda: os.environ.get(
            "OSA_TRANSACTION_JOURNAL_PATH",
            os.path.join(os.path.expanduser("~"), ".fusion-osagent", "transactions", "actions.json"),
        )
    )
    step_latency_target_ms: int = field(default_factory=lambda: _env_int("OSA_LATENCY_TARGET_MS", 150))
    move_path_timeout_ms: int = field(
        default_factory=lambda: _env_int("OSA_MOVE_PATH_TIMEOUT_MS", 30000)
    )  # R3: whole-path budget
    assert_diff_threshold: float = field(default_factory=lambda: _env_float("OSA_ASSERT_DIFF_THRESHOLD", 0.002))  # R4
    vlm_concurrency: int = field(default_factory=lambda: _env_int("OSA_VLM_CONCURRENCY", 2))  # A4
    image_cache_max_entries: int = field(default_factory=lambda: _env_int("OSA_IMAGE_CACHE_MAX", 32))  # A5
    planner_max_heal_cycles: int = field(default_factory=lambda: _env_int("OSA_PLANNER_MAX_HEAL_CYCLES", 4))  # A2
    stub_mode: bool = field(default_factory=lambda: _env_bool("OSA_STUB_MODE", False))
    dual_track_arbitrate: bool = field(default_factory=lambda: _env_bool("OSA_DUAL_TRACK_ARBITRATE", True))
    fast_confidence_floor: float = field(default_factory=lambda: _env_float("OSA_FAST_CONF_FLOOR", 0.5))
    vlm_cache_ttl: float = field(default_factory=lambda: _env_float("OSA_VLM_CACHE_TTL", 3.0))  # seconds; 0 disables
    vlm_timeout: float = field(
        default_factory=lambda: _env_float("OSA_VLM_TIMEOUT", 60.0)
    )  # seconds; A2 bound on a single mlx inference
    chat_json_retries: int = field(
        default_factory=lambda: _env_int("OSA_CHAT_JSON_RETRIES", 2)
    )  # response-level retries on unparseable VLM JSON (0 disables; None still returned on exhaustion)
    inspect_timeout_ms: int = field(
        default_factory=lambda: _env_int("OSA_INSPECT_TIMEOUT_MS", 15000)
    )  # E5: AX tree walk needs longer than a click
    trajectory_seed: int | None = field(
        default_factory=lambda: _env_int("OSA_TRAJECTORY_SEED", 0) or None
    )  # N10: None = per-target derived seed
    # Gap 3: circuit breaker knobs for the mlx cluster.
    breaker_failure_threshold: int = field(default_factory=lambda: _env_int("OSA_BREAKER_FAILURE_THRESHOLD", 5))
    breaker_window_s: float = field(default_factory=lambda: _env_float("OSA_BREAKER_WINDOW_S", 30.0))
    breaker_failure_rate: float = field(default_factory=lambda: _env_float("OSA_BREAKER_FAILURE_RATE", 0.5))
    breaker_cooldown_s: float = field(default_factory=lambda: _env_float("OSA_BREAKER_COOLDOWN_S", 15.0))
    breaker_min_calls_for_rate: int = field(default_factory=lambda: _env_int("OSA_BREAKER_MIN_CALLS_FOR_RATE", 10))
    # GA ops: audit JSONL rotation + retention. An unbounded JSONL grows forever
    # on a long-running agent; enterprise compliance needs a cap + retention.
    # audit_rotate_max_bytes: rotate when the active file exceeds this (0 = no
    #   size-based rotation). audit_retention_files: keep at most N rotated
    #   archives (older ones deleted on rotation). audit_retention_days: drop
    #   archives older than this many days on rotation (0 = no age pruning).
    audit_rotate_max_bytes: int = field(default_factory=lambda: _env_int("OSA_AUDIT_ROTATE_MAX_BYTES", 50_000_000))
    audit_retention_files: int = field(default_factory=lambda: _env_int("OSA_AUDIT_RETENTION_FILES", 10))
    audit_retention_days: int = field(default_factory=lambda: _env_int("OSA_AUDIT_RETENTION_DAYS", 30))
    # Issue #9: sandbox execution backend. "host" = physical host via
    # fusion-executor (full capability). "vm" = disposable macOS guest via the
    # fusion-autotest VM fleet (issue #37): guest-helper capture/input, host
    # pointer/clipboard never touched, no host AX tree (visual track only).
    sandbox_mode: str = field(default_factory=lambda: os.environ.get("OSA_SANDBOX_MODE", "host"))
    vm_name: str = field(default_factory=lambda: os.environ.get("OSA_VM_NAME", "golden"))

    # Video-plane transport over the fusion-shm slot arena (gateway#953).
    # Off by default until the executor SCK frame source is wired end-to-end;
    # callers must degrade to the legacy UDS/base64 path when unavailable.
    frame_bus_enabled: bool = field(default_factory=lambda: os.environ.get("OSA_FRAME_BUS", "0") == "1")
    frame_bus_slots: int = field(default_factory=lambda: int(os.environ.get("OSA_FRAME_BUS_SLOTS", "32")))
    frame_bus_stride: int = field(
        default_factory=lambda: int(os.environ.get("OSA_FRAME_BUS_STRIDE", str(8 * 1024 * 1024)))
    )

    def __post_init__(self) -> None:
        # P1 fix: clamp/validate env-driven knobs so a misconfigured negative
        # value cannot silently invert behavior (e.g. breaker_failure_threshold
        # <= 0 opens on the first call; breaker_cooldown_s < 0 makes the breaker
        # never stay open; vlm_concurrency < 1 deadlocks the semaphore).
        c = self
        if c.vlm_concurrency < 1:
            log.warning("vlm_concurrency=%d clamped to 1", c.vlm_concurrency)
            c.vlm_concurrency = 1
        if c.image_cache_max_entries < 1:
            c.image_cache_max_entries = 1
        if c.planner_max_heal_cycles < 0:
            c.planner_max_heal_cycles = 0
        if c.step_timeout_ms <= 0:
            log.warning("step_timeout_ms=%d clamped to 5000", c.step_timeout_ms)
            c.step_timeout_ms = 5000
        if c.vlm_timeout <= 0:
            log.warning("vlm_timeout=%s clamped to 60.0", c.vlm_timeout)
            c.vlm_timeout = 60.0
        if c.assert_diff_threshold < 0:
            c.assert_diff_threshold = 0.0
        if c.fast_confidence_floor < 0:
            c.fast_confidence_floor = 0.0
        elif c.fast_confidence_floor > 1:
            c.fast_confidence_floor = 1.0
        if c.breaker_failure_threshold < 1:
            log.warning("breaker_failure_threshold=%d clamped to 1", c.breaker_failure_threshold)
            c.breaker_failure_threshold = 1
        if c.breaker_window_s <= 0:
            log.warning("breaker_window_s=%s clamped to 30.0", c.breaker_window_s)
            c.breaker_window_s = 30.0
        if c.breaker_cooldown_s < 0:
            log.warning("breaker_cooldown_s=%s clamped to 0.0", c.breaker_cooldown_s)
            c.breaker_cooldown_s = 0.0
        if c.breaker_failure_rate < 0:
            c.breaker_failure_rate = 0.0
        elif c.breaker_failure_rate > 1:
            c.breaker_failure_rate = 1.0
        if c.breaker_min_calls_for_rate < 1:
            c.breaker_min_calls_for_rate = 1
        # GA ops: clamp rotation/retention knobs so a misconfigured negative or
        # zero value cannot disable retention silently (rotate_max_bytes<=0
        # would mean never rotate = unbounded growth).
        if c.audit_rotate_max_bytes < 0:
            c.audit_rotate_max_bytes = 0
        if c.audit_retention_files < 0:
            c.audit_retention_files = 0
        if c.audit_retention_days < 0:
            c.audit_retention_days = 0
        if c.scale_factor <= 0:
            log.warning("scale_factor=%s clamped to 2.0", c.scale_factor)
            c.scale_factor = 2.0
        if c.snapshot_ttl_l1_l2 <= 0:
            log.warning("snapshot_ttl_l1_l2=%s clamped to 15.0", c.snapshot_ttl_l1_l2)
            c.snapshot_ttl_l1_l2 = 15.0
        if c.snapshot_ttl_l3 <= 0:
            log.warning("snapshot_ttl_l3=%s clamped to 5.0", c.snapshot_ttl_l3)
            c.snapshot_ttl_l3 = 5.0
        # Issue #9: sandbox_mode must be a known backend; a typo would silently
        # fall through to an unconstructed adapter.
        if c.sandbox_mode not in ("host", "vm"):
            log.warning("sandbox_mode=%r unknown, falling back to 'host'", c.sandbox_mode)
            c.sandbox_mode = "host"
        if not c.vm_name:
            log.warning("vm_name empty, falling back to 'golden'")
            c.vm_name = "golden"


def points_to_pixels(x: float, y: float, scale: float) -> tuple[float, float]:
    return x * scale, y * scale


def pixels_to_points(px: float, py: float, scale: float) -> tuple[float, float]:
    if scale == 0:
        log.warning("scale_factor=0, treat as 1.0")
        scale = 1.0
    return px / scale, py / scale
