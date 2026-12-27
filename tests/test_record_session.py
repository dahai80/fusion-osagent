import base64
import io
import json

import pytest

from os_agent.record_session import record_session
from os_agent.recorder import ManualEventSource


def _jpeg_b64() -> str:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (32, 24), (1, 2, 3)).save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode()


def test_record_session_produces_recording_and_episodes(tmp_path):
    src = ManualEventSource(
        [
            {"kind": "click", "at": [10, 20], "button": "left"},
            {"kind": "scroll", "at": [30, 40], "text": "up"},
        ]
    )
    summary = record_session(
        src,
        capture=lambda: _jpeg_b64(),
        task="demo task",
        out_root=str(tmp_path / "out"),
        source_wh=[800, 600],
    )
    assert summary["episodes"] == 2
    assert (tmp_path / "out" / "recording.json").is_file()
    rows = [json.loads(line) for line in (tmp_path / "out" / "episodes.jsonl").read_text().splitlines()]
    assert rows[0]["task"] == "demo task"
    assert len(rows[0]["states"]) == 60


def test_record_session_rejects_empty_task(tmp_path):
    with pytest.raises(ValueError):
        record_session(
            ManualEventSource([]),
            capture=lambda: None,
            task="  ",
            out_root=str(tmp_path / "out"),
            source_wh=[800, 600],
        )


def test_record_session_wires_capture_none_frames(tmp_path):
    src = ManualEventSource([{"kind": "click", "at": [1, 1], "button": "left"}])
    summary = record_session(
        src,
        capture=lambda: None,
        task="t",
        out_root=str(tmp_path / "out"),
        source_wh=[800, 600],
    )
    assert summary["episodes"] == 0
