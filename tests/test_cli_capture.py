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
            # explicit source-wh: the default display lookup needs Quartz,
            # which hosted linux runners do not have
            "--source-wh",
            "800x600",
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


def test_capture_script_cli_missing_display_size_fails_gracefully(tmp_path, monkeypatch, capsys):
    script_path = tmp_path / "script.json"
    script_path.write_text(_script_json())

    def _no_quartz():
        raise SystemExit("record requires macOS (Quartz) for display size and event tap")

    monkeypatch.setattr("os_agent.cli._main_display_wh", _no_quartz)
    monkeypatch.setattr(
        "sys.argv",
        [
            "fusion-osagent",
            "--stub",
            "capture-script",
            "--task",
            "t",
            "--script",
            str(script_path),
            "--out",
            str(tmp_path / "out"),
        ],
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert "error" in payload
