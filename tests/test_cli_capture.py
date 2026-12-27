import json

import pytest

from os_agent.cli import main


def _script_json() -> str:
    return json.dumps(
        {
            "steps": [
                {"seq": 1, "verb": "click", "target_desc": "button", "guard_kind": "point", "action": {"at": [10, 20]}},
                {"seq": 2, "verb": "type", "target_desc": "field", "guard_kind": "none", "action": {"text": "hi"}},
            ]
        }
    )


def test_capture_script_cli_wires_stub_agent_to_episodes(tmp_path, monkeypatch, capsys):
    script_path = tmp_path / "script.json"
    script_path.write_text(_script_json())
    out = tmp_path / "out"
    monkeypatch.setattr(
        "sys.argv",
        [
            "fusion-osagent",
            "--stub",
            "capture-script",
            "--task",
            "cli task",
            "--script",
            str(script_path),
            "--out",
            str(out),
        ],
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["out"] == str(out)
    assert "episodes" in payload
    assert (out / "recording.json").is_file()


def test_capture_script_cli_requires_script_file(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "sys.argv",
        [
            "fusion-osagent",
            "--stub",
            "capture-script",
            "--task",
            "t",
            "--script",
            str(tmp_path / "missing.json"),
            "--out",
            str(tmp_path / "out"),
        ],
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code != 0
