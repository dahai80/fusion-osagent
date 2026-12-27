import base64
import json

import pytest

from os_agent.recorder import ManualEventSource, Recorder
from os_agent.vla_episodes import export_recording


def _png_b64() -> str:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (10, 20, 30)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _recording(events, meta=None) -> Recorder:
    shot = _png_b64()

    def capture() -> str:
        return shot

    rec = Recorder(ManualEventSource(events), capture=capture, clock=lambda: 1.0)
    return rec.record(), meta


def test_recorder_save_persists_frames(tmp_path):
    rec, _ = _recording([{"kind": "click", "at": [100, 200], "button": "left"}])
    rec_path = str(tmp_path / "rec.json")
    frame_dir = str(tmp_path / "frames")
    Recorder.save(rec, rec_path, frame_dir=frame_dir)
    assert (tmp_path / "frames" / "step-1.jpg").is_file()
    loaded = Recorder.load(rec_path)
    assert loaded.steps[0].kind == "click"


def test_export_click_episode(tmp_path):
    rec, _ = _recording([{"kind": "click", "at": [100, 200], "button": "left"}])
    frame_dir = tmp_path / "frames"
    Recorder.save(rec, str(tmp_path / "rec.json"), frame_dir=str(frame_dir))
    out = tmp_path / "out"
    n = export_recording(
        str(tmp_path / "rec.json"),
        frame_dir=str(frame_dir),
        out_root=str(out),
        task="open safari",
        source_wh=[1440, 900],
    )
    assert n == 1
    rows = [json.loads(line) for line in (out / "episodes.jsonl").read_text().splitlines()]
    ep = rows[0]
    assert ep["task"] == "open safari"
    assert ep["status"] == 1
    assert ep["source_wh"] == [1440, 900]
    assert len(ep["states"]) == 60
    assert len(ep["times"]) == 60
    assert ep["held"] is False
    nx, ny = 100 / 1440, 200 / 900
    assert ep["actions"][0] == [pytest.approx(nx), pytest.approx(ny), 1, 0, 0]
    assert ep["actions"][1][2] == 0
    assert len(ep["actions"]) == 4
    for f in ep["frames"]:
        assert (out / f).is_file()


def test_export_double_click_and_right_click_and_scroll(tmp_path):
    rec, _ = _recording(
        [
            {"kind": "double_click", "at": [10, 10], "button": "left"},
            {"kind": "right_click", "at": [20, 20], "button": "right"},
            {"kind": "scroll", "at": [30, 30], "button": "", "text": "up"},
        ]
    )
    Recorder.save(rec, str(tmp_path / "rec.json"), frame_dir=str(tmp_path / "frames"))
    out = tmp_path / "out"
    n = export_recording(
        str(tmp_path / "rec.json"),
        frame_dir=str(tmp_path / "frames"),
        out_root=str(out),
        task="task",
        source_wh=[1000, 1000],
    )
    assert n == 3
    rows = [json.loads(line) for line in (out / "episodes.jsonl").read_text().splitlines()]
    lefts = [row[2] for row in rows[0]["actions"]]
    assert lefts == [1, 0, 1, 0]
    rights = [row[3] for row in rows[1]["actions"]]
    assert rights == [1, 0, 0, 0]
    scrolls = [row[4] for row in rows[2]["actions"]]
    assert scrolls[0] == 1 and set(scrolls[1:]) == {0}


def test_keyboard_steps_skipped(tmp_path):
    rec, _ = _recording(
        [
            {"kind": "type", "text": "hello"},
            {"kind": "click", "at": [5, 5], "button": "left"},
            {"kind": "key", "key": "enter"},
        ]
    )
    Recorder.save(rec, str(tmp_path / "rec.json"), frame_dir=str(tmp_path / "frames"))
    out = tmp_path / "out"
    n = export_recording(
        str(tmp_path / "rec.json"),
        frame_dir=str(tmp_path / "frames"),
        out_root=str(out),
        task="t",
        source_wh=[1000, 1000],
    )
    assert n == 1


def test_drag_steps_skipped(tmp_path):
    rec, _ = _recording(
        [
            {"kind": "drag_start", "at": [1, 1]},
            {"kind": "drag_end", "at": [9, 9]},
        ]
    )
    Recorder.save(rec, str(tmp_path / "rec.json"), frame_dir=str(tmp_path / "frames"))
    n = export_recording(
        str(tmp_path / "rec.json"),
        frame_dir=str(tmp_path / "frames"),
        out_root=str(tmp_path / "out"),
        task="t",
        source_wh=[1000, 1000],
    )
    assert n == 0


def test_state_history_tracks_previous_cursor_positions(tmp_path):
    rec, _ = _recording(
        [
            {"kind": "click", "at": [100, 100], "button": "left"},
            {"kind": "click", "at": [200, 200], "button": "left"},
        ]
    )
    Recorder.save(rec, str(tmp_path / "rec.json"), frame_dir=str(tmp_path / "frames"))
    out = tmp_path / "out"
    export_recording(
        str(tmp_path / "rec.json"),
        frame_dir=str(tmp_path / "frames"),
        out_root=str(out),
        task="t",
        source_wh=[1000, 1000],
    )
    rows = [json.loads(line) for line in (out / "episodes.jsonl").read_text().splitlines()]
    second = rows[1]["states"]
    assert second[-2][:2] == [0.1, 0.1]
    assert second[-1][:2] == [0.2, 0.2]
    assert rows[0]["states"][-1][:2] == [0.1, 0.1]
