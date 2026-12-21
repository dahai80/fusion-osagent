"""F5.3 autotest acceptance loop tests (offline, subprocess mocked)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from os_agent.config import OsaConfig
from os_agent.loops.autotest import AutotestLoop, DefectVerdict


class FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeAutotestLoop(AutotestLoop):
    def __init__(self, result: dict | None, returncode: int = 0):
        super().__init__(OsaConfig())
        self._result = result
        self._returncode = returncode
        self.calls: list[tuple] = []

    def _run_vlm(self, shot_path, prd_path, out_dir):
        self.calls.append((shot_path, prd_path, out_dir))
        if self._result is not None:
            Path(out_dir).mkdir(parents=True, exist_ok=True)
            Path(out_dir, "vlm_result.json").write_text(json.dumps(self._result))
        return FakeProc(returncode=self._returncode)


def _write_prd(tmp_path: Path) -> str:
    p = tmp_path / "prd.md"
    p.write_text("# PRD\n- button OK visible")
    return str(p)


def test_verify_no_defects_pass(tmp_path):
    prd = _write_prd(tmp_path)
    loop = FakeAutotestLoop(result={"schema_version": "1.0", "status": "PASS", "requirements_count": 1, "defects": []})
    v = loop.verify(b"PNG-bytes", prd, expected="OK button")
    assert v.ok is True
    assert v.match is True
    assert v.status == "PASS"
    assert len(loop.calls) == 1


def test_verify_with_defects_fail(tmp_path):
    prd = _write_prd(tmp_path)
    loop = FakeAutotestLoop(
        result={
            "schema_version": "1.0",
            "status": "FAIL",
            "requirements_count": 2,
            "defects": [{"severity": "major", "msg": "no OK button"}],
        },
        returncode=1,
    )
    v = loop.verify(b"PNG-bytes", prd)
    assert v.ok is False
    assert v.match is False
    assert v.status == "FAIL"
    assert len(v.defects) == 1
    assert "no OK button" in v.defects[0]["msg"]


def test_verify_prd_missing(tmp_path):
    loop = FakeAutotestLoop(result=None)
    v = loop.verify(b"PNG", "/no/such/prd.md")
    assert v.ok is False
    assert "prd not found" in v.reason
    assert len(loop.calls) == 0


def test_verify_vlm_exit_nonzero(tmp_path):
    prd = _write_prd(tmp_path)
    loop = FakeAutotestLoop(result=None, returncode=2)
    v = loop.verify(b"PNG", prd)
    assert v.ok is False
    assert "vlm exit 2" in v.reason


def test_verify_result_json_missing(tmp_path):
    prd = _write_prd(tmp_path)
    loop = FakeAutotestLoop(result=None, returncode=0)  # no json written
    v = loop.verify(b"PNG", prd)
    assert v.ok is False
    assert "vlm_result.json missing" in v.reason


def test_defectverdict_defaults():
    v = DefectVerdict(ok=False)
    assert v.defects == []
    assert v.raw == {}
    assert v.match is False


@pytest.mark.parametrize(("ok", "status"), [(True, "FAIL"), (False, "PASS")])
def test_defectverdict_rejects_contradictory_success_status(ok, status):
    with pytest.raises(ValueError, match="ok requires status=PASS"):
        DefectVerdict(ok=ok, status=status)


def test_verify_rejects_pass_without_verified_requirements(tmp_path):
    prd = _write_prd(tmp_path)
    loop = FakeAutotestLoop(result={"schema_version": "1.0", "status": "PASS", "requirements_count": 0, "defects": []})
    v = loop.verify(b"PNG-bytes", prd)
    assert v.ok is False
    assert v.match is False
    assert v.status == "ERROR"
    assert "requirements_count" in v.reason


def test_exit_mismatch_preserves_artifact_status_and_expected(tmp_path):
    prd = _write_prd(tmp_path)
    loop = FakeAutotestLoop(
        result={"schema_version": "1.0", "status": "FAIL", "requirements_count": 1, "defects": [{"msg": "missing"}]},
        returncode=0,
    )
    v = loop.verify(b"PNG-bytes", prd, expected="OK button")
    assert v.ok is False
    assert v.status == "ERROR"
    assert v.raw["artifact_status"] == "FAIL"
    assert v.raw["expected"] == "OK button"


@pytest.mark.parametrize(
    ("result", "returncode"),
    [
        ({"requirements_count": 1, "defects": []}, 0),
        ({"schema_version": "2.0", "status": "PASS", "defects": []}, 0),
        ({"schema_version": "1.0", "status": "DONE", "defects": []}, 0),
        ({"schema_version": "1.0", "status": "PASS", "defects": [{"msg": "missing"}]}, 0),
        ({"schema_version": "1.0", "status": "FAIL", "defects": []}, 1),
        ({"schema_version": "1.0", "status": "PASS", "defects": "none"}, 0),
        ({"schema_version": "1.0", "status": "PASS", "defects": ["missing"]}, 0),
        ({"schema_version": "1.0", "status": "ERROR", "defects": []}, 1),
        ({"schema_version": "1.0", "status": "UNKNOWN", "defects": []}, 0),
        ({"schema_version": "1.0", "status": "PASS", "defects": []}, 2),
    ],
)
def test_verify_rejects_invalid_or_inconsistent_typed_contract(tmp_path, result, returncode):
    prd = _write_prd(tmp_path)
    loop = FakeAutotestLoop(result=result, returncode=returncode)
    v = loop.verify(b"PNG-bytes", prd)
    assert v.ok is False
    assert v.match is False
    assert v.status == "ERROR"


@pytest.mark.parametrize(("status", "returncode"), [("ERROR", 2), ("UNKNOWN", 3)])
def test_verify_preserves_typed_nonzero_verdict(tmp_path, status, returncode):
    prd = _write_prd(tmp_path)
    loop = FakeAutotestLoop(
        result={"schema_version": "1.0", "status": status, "defects": [], "error": "not available"},
        returncode=returncode,
    )
    v = loop.verify(b"PNG-bytes", prd)
    assert v.ok is False
    assert v.match is False
    assert v.status == status
    assert v.reason == "not available"


def test_verify_malformed_json_is_error(tmp_path):
    prd = _write_prd(tmp_path)
    loop = FakeAutotestLoop(result=None)

    def write_malformed(shot_path, prd_path, out_dir):
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        Path(out_dir, "vlm_result.json").write_text("not-json")
        return FakeProc()

    loop._run_vlm = write_malformed
    v = loop.verify(b"PNG-bytes", prd)
    assert v.ok is False
    assert v.status == "ERROR"
    assert "json parse" in v.reason


def test_verify_non_object_json_is_error(tmp_path):
    prd = _write_prd(tmp_path)
    loop = FakeAutotestLoop(result=[])
    v = loop.verify(b"PNG-bytes", prd)
    assert v.ok is False
    assert v.status == "ERROR"


def test_run_vlm_uses_prd_option(tmp_path):
    loop = AutotestLoop(OsaConfig(), autotest_bin="test-autotest", config_path="test.toml")
    with patch("os_agent.loops.autotest.subprocess.run", return_value=FakeProc()) as run:
        loop._run_vlm("/tmp/shot.png", "/tmp/prd.md", "/tmp/out")
    command = run.call_args.args[0]
    assert command == [
        "test-autotest",
        "--config",
        "test.toml",
        "vlm",
        "/tmp/shot.png",
        "--prd",
        "/tmp/prd.md",
        "--output",
        "/tmp/out",
    ]
