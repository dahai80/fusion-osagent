import json

import pytest

from os_agent.recorder import Recording, Step
from os_agent.trajectory_dataset import example_schema_version, recording_to_examples, write_examples_jsonl


def _recording() -> Recording:
    rec = Recording(meta={"app_bundle": "com.apple.TextEdit", "scale_factor": 2.0})
    rec.steps = [
        Step(seq=1, kind="click", at=[120.0, 88.0], button="left", ts=0.0),
        Step(seq=2, kind="type", text="hello world", ts=0.4),
        Step(seq=3, kind="type", text="hunter2-secret", ts=0.9),
        Step(seq=4, kind="key", key="return", ts=1.2),
        Step(seq=5, kind="scroll", drag_to=[300.0, 200.0], ts=1.5),
    ]
    return rec


def test_examples_carry_schema_action_and_redacted_text():
    examples = recording_to_examples(_recording(), instruction="open a note and type", outcome="success")
    assert example_schema_version() == "1.0"
    assert len(examples) == 5
    first = examples[0]
    assert first["schema_version"] == "1.0"
    assert first["instruction"] == "open a note and type"
    assert first["outcome"] == "success"
    assert first["app_bundle"] == "com.apple.TextEdit"
    assert first["action"] == {"kind": "click", "at": [120.0, 88.0], "button": "left"}
    typed = [e for e in examples if e["action"]["kind"] == "type"]
    assert all("hunter2" not in json.dumps(e) for e in typed)
    assert typed[0]["action"]["text"] == "[typed 11 chars: generic]"
    assert typed[1]["action"]["text"] == "[typed 14 chars: generic]"


def test_step_without_text_keeps_key_and_scroll_payload():
    examples = recording_to_examples(_recording(), instruction="i", outcome="success")
    key_step = examples[3]["action"]
    assert key_step == {"kind": "key", "key": "return", "modifiers": []}
    scroll_step = examples[4]["action"]
    assert scroll_step["kind"] == "scroll"


def test_write_examples_jsonl_roundtrip(tmp_path):
    path = tmp_path / "traj.jsonl"
    n = write_examples_jsonl(path, _recording(), instruction="i", outcome="success")
    assert n == 5
    lines = path.read_text().strip().splitlines()
    assert len(lines) == 5
    assert all(json.loads(line)["schema_version"] == "1.0" for line in lines)


def test_outcome_must_be_known_value():
    with pytest.raises(ValueError):
        recording_to_examples(_recording(), instruction="i", outcome="excellent")
