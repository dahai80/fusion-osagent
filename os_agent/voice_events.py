from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

# Unified voice-control event contract (single source of truth) for
# fusion-speech <-> fusion-osagent <-> fusion-desk. See
# architecture/fusion-desk-osagent-speech-review-1230.md. Serialized as NDJSON
# over UDS locally and the same JSON over the fusion-desk WSS events channel.
#
# Race-safety: plan_epoch / new_plan_epoch follow the execution fence already
# implemented in os_agent.epoch_gate (contract also in fusion-gateway#946):
# stale-epoch commands are DROP_STALE, suspended epochs DROP_SUSPENDED until
# MANUAL_RESUME. A control.preempt bumps the epoch; all in-flight actions from
# older epochs are dropped.


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class BaseEvent(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    event_id: str = Field(..., min_length=8, description="globally unique event id (ULID/UUIDv7 recommended)")
    session_id: str = Field(..., min_length=1, description="single control session id")
    seq: int = Field(..., ge=0, description="monotonic per-session sequence number")
    ts_ms: int = Field(..., ge=0, description="UTC epoch milliseconds")
    trace_id: str | None = Field(default=None, description="cross-component trace id")


class ApprovalDecision(StrictModel):
    checkpoint_id: str = Field(..., min_length=1)
    decision: Literal["approve", "reject"]
    source: Literal["voice", "local_ui", "remote_ui"]


class ActionTarget(StrictModel):
    display_id: int = Field(default=0, ge=0, description="macOS display index")
    ax_id: str | None = Field(default=None, description="AX tree element path/id (preferred)")
    bundle_id: str | None = Field(default=None, description="target application bundle id")
    xy: tuple[float, float] | None = Field(
        default=None,
        description="normalized coordinates [x, y] in 0.0..1.0 (fallback when AX unavailable)",
    )

    @model_validator(mode="after")
    def validate_target(self) -> ActionTarget:
        if self.xy is not None:
            x, y = self.xy
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                raise ValueError("xy must be normalized in [0.0, 1.0]")
        return self


class ActionPreview(StrictModel):
    op: str
    target_app: str | None = None
    target_label: str | None = None
    command_or_text: str | None = None


class HumanActionTrace(StrictModel):
    op: Literal["click", "double_click", "right_click", "drag", "type", "hotkey", "scroll"]
    xy: tuple[float, float] | None = None
    keys: list[str] | None = None
    text_redacted: str | None = Field(default=None, description="redacted input text; never raw text")
    delta_ms: int = Field(..., ge=0, description="ms from preempt to human completing the correction")


class UserInputEvent(BaseEvent):
    type: Literal["user.input"] = "user.input"
    mode: Literal["act", "guide"] = Field(..., description="takeover execution or transparent overlay guidance")
    modality: Literal["audio_transcript", "text", "approval_decision"]
    utterance_id: str = Field(..., min_length=1, description="id linking all frames of one streamed utterance")
    text: str = Field(default="", max_length=4000, description="incremental or final text instruction")
    is_final: bool = Field(default=False, description="whether streaming recognition finished this clause")
    approval: ApprovalDecision | None = Field(
        default=None,
        description="required when modality=approval_decision",
    )

    @model_validator(mode="after")
    def check_modality_payload(self) -> UserInputEvent:
        if self.modality == "approval_decision" and self.approval is None:
            raise ValueError("approval is required when modality=approval_decision")
        return self


class ControlPreemptEvent(BaseEvent):
    type: Literal["control.preempt"] = "control.preempt"
    source: Literal["barge_in", "physical_input", "remote_stop", "hotkey_esc", "watchdog"]
    new_plan_epoch: int = Field(..., ge=1, description="epoch taking effect immediately after the preempt")
    cancel_before_seq: int = Field(..., ge=0, description="drop every pending action with seq <= this value")
    flush_tts: bool = Field(default=True, description="flush local and remote TTS playback buffers now")
    clear_overlay: bool = Field(default=True, description="clear the transparent overlay layer now")
    reason: str | None = Field(default=None, max_length=256)


class OsActionEvent(BaseEvent):
    type: Literal["os.action"] = "os.action"
    step_id: str = Field(..., min_length=1)
    # Must match the active epoch at dispatch time (EpochGate.admit), else the
    # command is dropped as DROP_STALE.
    plan_epoch: int = Field(..., ge=0, description="see os_agent.epoch_gate fence; stale epochs are dropped")
    speed: Literal["deliberate", "balanced", "fast"] = "balanced"
    op: Literal["click", "double_click", "right_click", "drag", "type", "hotkey", "scroll", "focus_app"]
    target: ActionTarget
    text: str | None = Field(default=None, max_length=4000)
    keys: list[str] | None = Field(default=None, max_length=8)
    scroll_delta: tuple[int, int] | None = Field(default=None, description="[dx, dy]")
    timeout_ms: int = Field(default=3000, ge=100, le=30000)


class OsOverlayEvent(BaseEvent):
    type: Literal["os.overlay"] = "os.overlay"
    overlay_id: str = Field(..., min_length=1)
    op: Literal["circle", "rect", "arrow", "pointer", "text", "clear"]
    display_id: int = Field(default=0, ge=0)
    bbox: tuple[float, float, float, float] | None = Field(
        default=None,
        description="normalized bounding box [x, y, w, h], each in 0.0..1.0",
    )
    label: str | None = Field(default=None, max_length=120)
    color_hex: str = Field(default="#00E5FF", pattern=r"^#[0-9A-Fa-f]{6}$")
    ttl_ms: int = Field(default=5000, ge=200, le=60000)

    @model_validator(mode="after")
    def validate_bbox(self) -> OsOverlayEvent:
        if self.op != "clear" and self.bbox is not None:
            if any(not (0.0 <= v <= 1.0) for v in self.bbox):
                raise ValueError("bbox components must be normalized in [0.0, 1.0]")
        return self


class SafetyApprovalRequiredEvent(BaseEvent):
    type: Literal["safety.approval_required"] = "safety.approval_required"
    checkpoint_id: str = Field(..., min_length=1)
    plan_epoch: int = Field(..., ge=0)
    risk_level: Literal["medium", "high", "critical"]
    risk_category: Literal[
        "external_send",
        "file_delete",
        "shell_exec",
        "system_setting",
        "payment",
        "credential_window",
    ]
    summary: str = Field(..., min_length=1, max_length=300, description="confirmation copy for popup and TTS")
    pending_action: ActionPreview
    expires_at_ms: int = Field(..., ge=0, description="approval deadline, UTC epoch ms")
    default_on_timeout: Literal["reject"] = "reject"


class VlaCorrectionCapturedEvent(BaseEvent):
    type: Literal["vla.correction_captured"] = "vla.correction_captured"
    shm_ring_name: str = Field(..., min_length=1, description="fusion-shm ring buffer segment name")
    shm_frame_slot: int = Field(..., ge=0, description="ring buffer slot index")
    frame_sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    ax_snapshot_sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    rejected_step_id: str | None = None
    human_action: HumanActionTrace
    privacy_masked: Literal[True] = Field(
        default=True,
        description="hard gate: only frames whose sensitive windows are already masked may enter training capture",
    )


FusionDeskEvent = Annotated[
    UserInputEvent
    | ControlPreemptEvent
    | OsActionEvent
    | OsOverlayEvent
    | SafetyApprovalRequiredEvent
    | VlaCorrectionCapturedEvent,
    Field(discriminator="type"),
]

EVENT_ADAPTER: TypeAdapter[FusionDeskEvent] = TypeAdapter(FusionDeskEvent)


def parse_event(raw: str | bytes) -> FusionDeskEvent:
    # Deserialize with strict contract validation (extra=forbid on all models).
    return EVENT_ADAPTER.validate_json(raw)


def export_json_schema(path: str | None = "contracts/fusion-desk-events.v1.schema.json") -> dict[str, Any]:
    # Export JSON Schema (Draft 2020-12) for Go/Rust/TS code generation.
    # path=None returns the dict without writing (used by the drift test).
    schema = EVENT_ADAPTER.json_schema(mode="validation")
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = "https://fusion.local/schemas/fusion-desk-events.v1.schema.json"
    if path is not None:
        out = json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        with open(path, "w", encoding="utf-8") as f:
            f.write(out)
    return schema
