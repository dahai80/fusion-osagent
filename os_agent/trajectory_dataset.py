from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fusion_core import get_logger

from os_agent.recorder import Recording, Step

log = get_logger("os_agent.trajectory_dataset")

SCHEMA_VERSION = "1.0"
KNOWN_OUTCOMES = ("success", "failure", "cancelled", "timeout")


def example_schema_version() -> str:
    return SCHEMA_VERSION


@dataclass(frozen=True)
class TrajectoryExample:
    schema_version: str
    instruction: str
    outcome: str
    app_bundle: str
    seq: int
    action: dict[str, Any]


def _action_for(step: Step) -> dict[str, Any]:
    if step.kind == "type":
        # Privacy invariant: typed text never enters datasets in plaintext — the
        # recorded characters are not recoverable from the example. Length plus a
        # coarse class hint keep the shape useful for training without the secret.
        return {"kind": "type", "text": f"[typed {len(step.text)} chars: generic]"}
    if step.kind == "key":
        return {"kind": "key", "key": step.key, "modifiers": list(step.modifiers)}
    if step.kind == "scroll":
        return {"kind": "scroll", "delta": step.drag_to}
    if step.kind in ("click", "double_click", "right_click"):
        return {"kind": step.kind, "at": step.at, "button": step.button}
    return {"kind": step.kind, "at": step.at}


def recording_to_examples(recording: Recording, *, instruction: str, outcome: str) -> list[dict[str, Any]]:
    if outcome not in KNOWN_OUTCOMES:
        raise ValueError(f"outcome must be one of {KNOWN_OUTCOMES}: {outcome!r}")
    if not instruction.strip():
        raise ValueError("instruction is required")
    bundle = str(recording.meta.get("app_bundle", ""))
    examples: list[dict[str, Any]] = []
    for step in recording.steps:
        examples.append(
            {
                "schema_version": SCHEMA_VERSION,
                "instruction": instruction,
                "outcome": outcome,
                "app_bundle": bundle,
                "seq": step.seq,
                "action": _action_for(step),
            }
        )
    log.info("trajectory examples built steps=%d outcome=%s bundle=%s", len(examples), outcome, bundle)
    return examples


def write_examples_jsonl(path: str | Path, recording: Recording, *, instruction: str, outcome: str) -> int:
    examples = recording_to_examples(recording, instruction=instruction, outcome=outcome)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        for example in examples:
            handle.write(json.dumps(example, ensure_ascii=False, separators=(",", ":")) + "\n")
    log.info("trajectory examples written path=%s count=%d", target, len(examples))
    return len(examples)
