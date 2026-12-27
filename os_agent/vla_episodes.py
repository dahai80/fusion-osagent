"""Recording → fusion-vla episode JSONL converter (weight-evolution loop).

Closes the loop documented in fusion-vla README: osagent Recorder output is
converted into the episode format consumed by `dexter_train.dataset`
(src/server/dexter_train in fusion-vla), so recorded GUI trajectories can
fine-tune the Dexter-1 VLA policy.

Episode row contract (fusion-vla dexter_train.parse_episode):
  task str, status 0|1|2, source_wh [w, h], frames 2+ JPEG paths,
  states n_history_cursor_states rows of 5, actions n x 5 rows
  [x, y, left, right, scroll_v] in wire space (0/1 buttons, 1/0/-1 scroll),
  times one per state row, held bool.

Only pointer gestures export: click / double_click / right_click / scroll.
Keyboard steps (type/key) and drags are skipped — Dexter-1 models mouse
actions only. Frames come from Recorder.save(frame_dir=...); a step whose
frame file is missing is skipped with a warning (never silently dropped).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from fusion_core import get_logger

from os_agent.recorder import Recorder

log = get_logger("os_agent.vla_episodes")

POINTER_KINDS = ("click", "double_click", "right_click", "scroll", "scroll_up", "scroll_down")
CONTROL_HZ = 30
DEFAULT_HISTORY_LEN = 60


def _action_rows(kind: str, x: float, y: float) -> list[list[float]]:
    if kind == "click":
        return [[x, y, 1, 0, 0], [x, y, 0, 0, 0], [x, y, 0, 0, 0], [x, y, 0, 0, 0]]
    if kind == "double_click":
        return [[x, y, 1, 0, 0], [x, y, 0, 0, 0], [x, y, 1, 0, 0], [x, y, 0, 0, 0]]
    if kind == "right_click":
        return [[x, y, 0, 1, 0], [x, y, 0, 0, 0], [x, y, 0, 0, 0], [x, y, 0, 0, 0]]
    scroll = 1 if kind in ("scroll", "scroll_up") else -1 if kind == "scroll_down" else 0
    return [[x, y, 0, 0, scroll], [x, y, 0, 0, 0], [x, y, 0, 0, 0], [x, y, 0, 0, 0]]


def _states_for(history: list[tuple[float, float]], history_len: int) -> list[list[float]]:
    pad = [0.5, 0.5, 0, 0, 0]
    tail = history[-history_len:]
    rows = [[pad[0], pad[1], 0, 0, 0] for _ in range(history_len - len(tail))]
    rows.extend([[x, y, 0, 0, 0] for x, y in tail])
    return rows


def export_recording(
    recording_path: str,
    frame_dir: str,
    out_root: str,
    task: str,
    source_wh: list[int],
    history_len: int = DEFAULT_HISTORY_LEN,
) -> int:
    """Export pointer gestures of a saved recording as episodes. Returns count."""
    if not task.strip():
        raise ValueError("task is required")
    w, h = float(source_wh[0]), float(source_wh[1])
    if w <= 0 or h <= 0:
        raise ValueError(f"source_wh must be positive, got {source_wh}")
    recording = Recorder.load(recording_path)
    frames_src = Path(frame_dir)
    out = Path(out_root)
    out.mkdir(parents=True, exist_ok=True)
    jsonl = out / "episodes.jsonl"
    times = [i / CONTROL_HZ for i in range(history_len)]
    cursor_history: list[tuple[float, float]] = []
    exported = 0
    with jsonl.open("a", encoding="utf-8") as handle:
        for step in recording.steps:
            if step.at is None or step.kind not in POINTER_KINDS:
                if step.kind in ("drag_start", "drag_end", "type", "key"):
                    log.info("skipping step %d: kind=%s not modelable as pointer rows", step.seq, step.kind)
                continue
            x, y = step.at[0] / w, step.at[1] / h
            if step.kind == "scroll":
                direction = str(step.text).strip().lower()
                if direction not in ("up", "down"):
                    log.warning("skipping scroll step %d: direction=%r", step.seq, step.text)
                    continue
                rows = _action_rows("scroll_down" if direction == "down" else "scroll_up", x, y)
            else:
                rows = _action_rows(step.kind, x, y)
            frame_name = f"step-{step.seq}.jpg"
            src = frames_src / frame_name
            if not src.is_file():
                log.warning("skipping step %d: missing frame %s", step.seq, src)
                continue
            shutil.copyfile(src, out / frame_name)
            cursor_history.append((x, y))
            episode = {
                "task": task,
                "status": 1,
                "source_wh": [source_wh[0], source_wh[1]],
                "frames": [frame_name, frame_name],
                "states": _states_for(cursor_history, history_len),
                "actions": rows,
                "times": times,
                "held": False,
            }
            handle.write(json.dumps(episode, ensure_ascii=False) + "\n")
            exported += 1
            log.info("exported episode %d: kind=%s at=%s", step.seq, step.kind, step.at)
    log.info("export done: %d episodes from %s", exported, recording_path)
    return exported
