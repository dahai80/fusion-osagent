"""Voice event contract tests: parse dispatch, validators, schema drift gate."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from os_agent import voice_events
from os_agent.voice_events import parse_event


def _base(**over):
    fields = {
        "event_id": "evt-018f3c2a",
        "session_id": "sess-1",
        "seq": 3,
        "ts_ms": 1767072000000,
    }
    fields.update(over)
    return fields


def _sample(typ):
    if typ == "user.input":
        return {
            "type": "user.input",
            "mode": "act",
            "modality": "text",
            "utterance_id": "utt-1",
            "text": "open terminal",
            "is_final": True,
            **_base(),
        }
    if typ == "control.preempt":
        return {
            "type": "control.preempt",
            "source": "remote_stop",
            "new_plan_epoch": 2,
            "cancel_before_seq": 7,
            **_base(),
        }
    if typ == "os.action":
        return {
            "type": "os.action",
            "step_id": "s1",
            "plan_epoch": 2,
            "op": "click",
            "target": {"xy": [0.5, 0.25]},
            **_base(),
        }
    if typ == "os.overlay":
        return {"type": "os.overlay", "overlay_id": "o1", "op": "rect", "bbox": [0.1, 0.1, 0.3, 0.3], **_base()}
    if typ == "safety.approval_required":
        return {
            "type": "safety.approval_required",
            "checkpoint_id": "c1",
            "plan_epoch": 2,
            "risk_level": "high",
            "risk_category": "shell_exec",
            "summary": "run rm -rf",
            "pending_action": {"op": "hotkey"},
            "expires_at_ms": 1767072060000,
            **_base(),
        }
    return {
        "type": "vla.correction_captured",
        "shm_ring_name": "ring-1",
        "shm_frame_slot": 4,
        "frame_sha256": "a" * 64,
        "ax_snapshot_sha256": "b" * 64,
        "human_action": {"op": "click", "delta_ms": 1200},
        **_base(),
    }


ALL_TYPES = [
    "user.input",
    "control.preempt",
    "os.action",
    "os.overlay",
    "safety.approval_required",
    "vla.correction_captured",
]


@pytest.mark.parametrize("typ", ALL_TYPES)
def test_parse_event_dispatches_all_six(typ):
    ev = parse_event(json.dumps(_sample(typ)))
    assert ev.type == typ


def test_parse_event_rejects_unknown_type():
    raw = json.dumps({"type": "nonexistent.event", **_base()})
    with pytest.raises(ValidationError):
        parse_event(raw)


def test_parse_event_rejects_extra_fields():
    raw = json.dumps({**_sample("control.preempt"), "sneaky": 1})
    with pytest.raises(ValidationError):
        parse_event(raw)


def test_user_input_requires_approval_for_approval_modality():
    raw = json.dumps({**_sample("user.input"), "modality": "approval_decision"})
    with pytest.raises(ValidationError):
        parse_event(raw)
    ok = json.dumps(
        {
            **_sample("user.input"),
            "modality": "approval_decision",
            "approval": {"checkpoint_id": "c1", "decision": "reject", "source": "remote_ui"},
        }
    )
    assert parse_event(ok).approval.decision == "reject"


def test_action_target_xy_normalized():
    raw = json.dumps({**_sample("os.action"), "target": {"xy": [1.5, 0.2]}})
    with pytest.raises(ValidationError):
        parse_event(raw)


def test_overlay_bbox_normalized():
    raw = json.dumps({**_sample("os.overlay"), "bbox": [0.1, 0.1, 0.3, 1.2]})
    with pytest.raises(ValidationError):
        parse_event(raw)


def test_correction_privacy_masked_forced_true():
    raw = json.dumps({**_sample("vla.correction_captured"), "privacy_masked": False})
    with pytest.raises(ValidationError):
        parse_event(raw)


def test_events_are_frozen():
    ev = parse_event(json.dumps(_sample("control.preempt")))
    with pytest.raises(ValidationError):
        ev.seq = 99


def test_exported_schema_covers_all_six_and_matches_repo_file():
    repo_schema = Path("contracts/fusion-desk-events.v1.schema.json")
    assert repo_schema.exists(), "contracts/fusion-desk-events.v1.schema.json missing"
    schema = json.loads(repo_schema.read_text())
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    text = json.dumps(schema)
    for typ in ALL_TYPES:
        assert f'"{typ}"' in text
    # Drift gate: regenerated schema must be byte-identical to the committed one.
    regenerated = voice_events.export_json_schema(path=None)
    assert regenerated == schema


def test_epoch_semantics_documented_against_epoch_gate():
    # plan_epoch fields must state the os_agent.epoch_gate fence contract.
    src = Path("os_agent/voice_events.py").read_text()
    assert "epoch_gate" in src
