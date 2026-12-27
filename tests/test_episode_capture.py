import base64
import io
import json

from os_agent.episode_capture import EpisodeCollector, capture_script_episodes, finish_episodes
from os_agent.translator import Script, ScriptStep


def _jpeg_b64() -> str:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (32, 24), (1, 2, 3)).save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode()


def test_collector_records_pointer_steps_with_seq_and_screenshots():
    shots = iter(["s1", "s2", "s3"])
    collector = EpisodeCollector(capture=lambda: next(shots))
    collector.observe("click", at=[10, 20], button="left")
    collector.observe("type", text="hello")
    collector.observe("scroll_down", at=[30, 40])
    rec = collector.recording()
    assert [s.seq for s in rec.steps] == [1, 2, 3]
    assert rec.steps[0].kind == "click"
    assert rec.steps[0].screenshot_b64 == "s1"
    assert rec.steps[1].kind == "type"
    assert rec.steps[1].text == "hello"
    assert rec.steps[2].kind == "scroll_down"
    assert rec.steps[2].screenshot_b64 == "s3"


def test_collector_explicit_screenshot_overrides_capture():
    collector = EpisodeCollector(capture=lambda: "auto")
    collector.observe("click", at=[1, 1], button="left", screenshot_b64="given")
    assert collector.recording().steps[0].screenshot_b64 == "given"


def test_finish_episodes_writes_recording_frames_and_episodes(tmp_path):
    collector = EpisodeCollector(capture=lambda: _jpeg_b64())
    collector.observe("click", at=[10, 20], button="left")
    collector.observe("scroll_up", at=[30, 40])
    summary = finish_episodes(
        collector.recording(),
        task="agent task",
        out_root=str(tmp_path / "out"),
        source_wh=[800, 600],
    )
    assert summary["episodes"] == 2
    assert (tmp_path / "out" / "recording.json").is_file()
    rows = [json.loads(line) for line in (tmp_path / "out" / "episodes.jsonl").read_text().splitlines()]
    assert rows[0]["task"] == "agent task"
    assert len(rows[0]["states"]) == 60


async def test_capture_script_episodes_records_pointer_skips_keyboard(tmp_path):
    class FakeExecutor:
        def __init__(self):
            self.calls = []

        async def click(self, locator, button="left"):
            self.calls.append(("click", locator.x, locator.y, button))
            return {"ok": True}

        async def scroll(self, locator, dx, dy):
            self.calls.append(("scroll", locator.x, locator.y, dy))
            return {"ok": True}

        async def type_text(self, text):
            self.calls.append(("type", text))
            return {"ok": True}

        async def key_press(self, key, modifiers=None):
            self.calls.append(("key", key))
            return {"ok": True}

    class FakeAgent:
        def __init__(self):
            self.executor = FakeExecutor()

    agent = FakeAgent()
    script = Script(
        steps=[
            ScriptStep(seq=1, verb="click", target_desc="button", guard_kind="point", action={"at": [10, 20]}),
            ScriptStep(seq=2, verb="type", target_desc="field", guard_kind="none", action={"text": "hi"}),
            ScriptStep(
                seq=3, verb="scroll", target_desc="page", guard_kind="point", action={"at": [30, 40], "dy": 3.0}
            ),
            ScriptStep(seq=4, verb="double-click", target_desc="icon", guard_kind="point", action={"at": [50, 60]}),
        ]
    )
    summary = await capture_script_episodes(
        agent,
        script,
        capture=lambda: _jpeg_b64(),
        task="script task",
        out_root=str(tmp_path / "out"),
        source_wh=[800, 600],
    )
    assert summary["episodes"] == 3
    rows = [json.loads(line) for line in (tmp_path / "out" / "episodes.jsonl").read_text().splitlines()]
    assert rows[0]["task"] == "script task"
    # scroll with dy > 0 exports as scroll_down (negative first scroll row)
    assert rows[1]["actions"][0][4] == -1
    # double click exported with the two-press pattern (presses in rows 0 and 2)
    assert rows[2]["actions"][0][2] == 1 and rows[2]["actions"][2][2] == 1
    assert ("click", 10.0, 20.0, "left") in agent.executor.calls
    assert ("type", "hi") in agent.executor.calls


async def test_capture_script_episodes_failed_step_not_recorded(tmp_path):
    class FakeExecutor:
        async def click(self, locator, button="left"):
            return {"ok": False, "error": "stale"}

        async def scroll(self, locator, dx, dy):
            return {"ok": True}

        async def type_text(self, text):
            return {"ok": True}

        async def key_press(self, key, modifiers=None):
            return {"ok": True}

    class FakeAgent:
        def __init__(self):
            self.executor = FakeExecutor()

    script = Script(
        steps=[
            ScriptStep(seq=1, verb="click", target_desc="x", guard_kind="point", action={"at": [1, 2]}),
            ScriptStep(seq=2, verb="scroll", target_desc="y", guard_kind="point", action={"at": [3, 4], "dy": -2.0}),
        ]
    )
    summary = await capture_script_episodes(
        FakeAgent(),
        script,
        capture=lambda: _jpeg_b64(),
        task="t",
        out_root=str(tmp_path / "out"),
        source_wh=[800, 600],
    )
    assert summary["episodes"] == 1
