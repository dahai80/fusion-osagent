"""Agent-driven episode capture (auto half of the record pipeline).

The CLI `record` command captures human demonstrations through a CGEventTap.
This module is the counterpart for agent-performed tasks: osagent executes a
semantic Script through its normal executor adapters and every successful
pointer action is observed into a Recording, then exported to fusion-vla
training episodes with the same shared tail as record_session. No desktop
event injection anywhere: the event source is the agent's own dispatch.
"""

from __future__ import annotations

from collections.abc import Callable

from fusion_core import get_logger

from os_agent.recorder import Recording, Step
from os_agent.translator import Script
from os_agent.vla_episodes import DEFAULT_HISTORY_LEN, export_recording

log = get_logger("os_agent.episode_capture")

_POINTER_KINDS = {
    "click": ("click", "left"),
    "double-click": ("double_click", "double"),
    "right-click": ("right_click", "right"),
}


class EpisodeCollector:
    # Accumulates agent actions as recorder Steps. The screenshot is taken at
    # observe time (post-action frame) unless the caller supplies one.

    def __init__(
        self,
        capture: Callable[[], str | None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.capture = capture
        self.clock = clock
        self._steps: list[Step] = []

    def observe(
        self,
        kind: str,
        at: list[float] | None = None,
        button: str = "",
        key: str = "",
        modifiers: list[str] | None = None,
        text: str = "",
        drag_to: list[float] | None = None,
        screenshot_b64: str | None = None,
    ) -> None:
        shot = screenshot_b64 if screenshot_b64 is not None else (self.capture() if self.capture else None)
        ts = self.clock() if self.clock else 0.0
        self._steps.append(
            Step(
                seq=len(self._steps) + 1,
                kind=kind,
                at=list(at) if at is not None else None,
                button=button,
                key=key,
                modifiers=list(modifiers) if modifiers else [],
                text=text,
                drag_to=list(drag_to) if drag_to is not None else None,
                screenshot_b64=shot,
                ts=ts,
            )
        )
        log.info("observed agent step %d: %s at=%s", len(self._steps), kind, at)

    def recording(self) -> Recording:
        rec = Recording()
        rec.steps = list(self._steps)
        return rec


def finish_episodes(
    recording: Recording,
    task: str,
    out_root: str,
    source_wh: list[int],
    history_len: int = DEFAULT_HISTORY_LEN,
) -> dict:
    # Shared persist + export tail for both capture paths.
    if not task.strip():
        raise ValueError("task is required")
    recording_path = f"{out_root.rstrip('/')}/recording.json"
    frame_dir = f"{out_root.rstrip('/')}/frames"
    from os_agent.recorder import Recorder

    Recorder.save(recording, recording_path, frame_dir=frame_dir)
    episodes = export_recording(
        recording_path,
        frame_dir=frame_dir,
        out_root=out_root,
        task=task,
        source_wh=source_wh,
        history_len=history_len,
    )
    log.info("episode capture done: %d steps, %d episodes", len(recording.steps), episodes)
    return {"episodes": episodes, "recording": recording_path, "frames": frame_dir}


async def _dispatch_executor(executor, verb: str, action: dict) -> bool:
    # Mirrors the replayer's legacy dispatch surface against the executor
    # adapter; returns success so failed steps are never recorded.
    from os_agent.adapters.base import Locator

    at = action.get("at")
    if verb in _POINTER_KINDS:
        if not at:
            return False
        kind, button = _POINTER_KINDS[verb]
        res = await executor.click(Locator(kind="point", x=at[0], y=at[1]), button=button)
        return bool(res.get("ok"))
    if verb == "type":
        return bool((await executor.type_text(action.get("text", ""))).get("ok"))
    if verb in ("press", "key"):
        return bool((await executor.key_press(action.get("key", ""), action.get("modifiers"))).get("ok"))
    if verb == "scroll":
        if not at:
            return False
        res = await executor.scroll(Locator(kind="point", x=at[0], y=at[1]), 0.0, action.get("dy", -3.0))
        return bool(res.get("ok"))
    if verb == "wait":
        await executor.wait(action.get("seconds", 0.5))
        return True
    log.warning("episode capture skips verb: %s", verb)
    return False


def _observed_kind(verb: str, action: dict) -> tuple[str, list[float], str] | None:
    if verb in _POINTER_KINDS:
        kind, button = _POINTER_KINDS[verb]
        at = action.get("at")
        if not at:
            return None
        return kind, [float(at[0]), float(at[1])], button
    if verb == "scroll":
        at = action.get("at")
        if not at:
            return None
        dy = float(action.get("dy", -3.0))
        kind = "scroll_down" if dy > 0 else "scroll_up"
        return kind, [float(at[0]), float(at[1])], ""
    return None


async def capture_script_episodes(
    agent,
    script: Script,
    capture: Callable[[], str | None],
    task: str,
    out_root: str,
    source_wh: list[int],
    history_len: int = DEFAULT_HISTORY_LEN,
) -> dict:
    # Run the script through the agent's executor and export pointer episodes.
    collector = EpisodeCollector(capture=capture)
    for step in script.steps:
        ok = await _dispatch_executor(agent.executor, step.verb, step.action)
        observed = _observed_kind(step.verb, step.action)
        if ok and observed is not None:
            kind, at, button = observed
            collector.observe(kind, at=at, button=button)
        elif not ok:
            log.warning("script step failed, not recorded: seq=%d verb=%s", step.seq, step.verb)
    return finish_episodes(collector.recording(), task, out_root, source_wh, history_len)
