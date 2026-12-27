"""One-shot real-capture recording session (CLI `record` backing).

Wires Recorder + an event source + a screen-capture callable into a finished
fusion-vla training set: recording.json + step frames + episodes.jsonl in a
single stop. The event source and capture callable are injectable so tests run
fully offline (ManualEventSource + fake capture); the CLI passes
CGEventTapSource + screencapture for real capture.
"""

from __future__ import annotations

from collections.abc import Callable

from fusion_core import get_logger

from os_agent.recorder import EventSource, Recorder
from os_agent.vla_episodes import DEFAULT_HISTORY_LEN, export_recording

log = get_logger("os_agent.record_session")


def record_session(
    source: EventSource,
    capture: Callable[[], str | None],
    task: str,
    out_root: str,
    source_wh: list[int],
    history_len: int = DEFAULT_HISTORY_LEN,
) -> dict:
    """Record until the source stops, then persist frames and export episodes.

    Returns {"episodes": n, "recording": path, "frames": dir}.
    """
    if not task.strip():
        raise ValueError("task is required")
    rec = Recorder(source, capture=capture).record()
    recording_path = f"{out_root.rstrip('/')}/recording.json"
    frame_dir = f"{out_root.rstrip('/')}/frames"
    Recorder.save(rec, recording_path, frame_dir=frame_dir)
    episodes = export_recording(
        recording_path,
        frame_dir=frame_dir,
        out_root=out_root,
        task=task,
        source_wh=source_wh,
        history_len=history_len,
    )
    log.info("record session done: %d steps, %d episodes", len(rec.steps), episodes)
    return {"episodes": episodes, "recording": recording_path, "frames": frame_dir}
