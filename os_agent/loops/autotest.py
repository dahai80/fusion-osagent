"""F5.3 autotest acceptance loop — osagent executes, autotest asserts.

osagent is the execution end (drives GUI via DesktopAgent), fusion-autotest
is the assertion end (VLM-verifies screenshot vs PRD requirement). This
module orchestrates: run a plan step → capture frame → hand (screenshot,
expected) to `fusion-autotest vlm` → parse defect JSON → pass/fail.

Protocol (local, typed acceptance contract):
- write screenshot PNG to a temp path
- invoke `fusion-autotest --config <cfg> vlm <shot> --prd <prd> --output <dir>`
- read `<dir>/vlm_result.json` → DefectVerdict
- require schema 1.0 and a recognized status; legacy empty defects are rejected
- osagent never patches fusion-autotest; only shells out to its CLI.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from fusion_core import get_logger

from os_agent.config import OsaConfig

log = get_logger("os_agent.loops.autotest")


@dataclass
class DefectVerdict:
    ok: bool
    match: bool = False
    reason: str = ""
    defects: list[dict] = field(default_factory=list)
    raw: dict = field(default_factory=dict)
    status: str = "ERROR"

    def __post_init__(self):
        if self.ok != (self.status == "PASS"):
            log.error("Invalid defect verdict: ok=%s status=%s", self.ok, self.status)
            raise ValueError("ok requires status=PASS; non-PASS requires ok=False")


class AutotestLoop:
    """Drive GUI + verify via fusion-autotest VLM assertion."""

    def __init__(self, cfg: OsaConfig, autotest_bin: str = "fusion-autotest", config_path: str = "config.toml") -> None:
        self.cfg = cfg
        self.autotest_bin = autotest_bin
        self.config_path = config_path

    def verify(self, shot_png_bytes: bytes, prd_path: str, expected: str | None = None) -> DefectVerdict:
        """Hand a screenshot + PRD to fusion-autotest vlm; parse verdict.

        Writes the screenshot to a temp PNG, shells out to `fusion-autotest vlm`,
        reads `<out>/vlm_result.json`. `expected` is logged for traceability
        but autotest asserts against the full PRD requirement set (the upstream
        issue AT1 will add a single-requirement mode).
        """
        if not os.path.isfile(prd_path):
            log.error("autotest verify: PRD not found: %s", prd_path)
            return DefectVerdict(ok=False, reason=f"prd not found: {prd_path}")
        with tempfile.TemporaryDirectory(prefix="osa_autotest_") as tmp:
            shot_path = str(Path(tmp) / "shot.png")
            Path(shot_path).write_bytes(shot_png_bytes)
            out_dir = str(Path(tmp) / "out")
            try:
                proc = self._run_vlm(shot_path, prd_path, out_dir)
            except FileNotFoundError as e:
                log.error("autotest bin missing: %s", e)
                return DefectVerdict(ok=False, reason=f"autotest bin missing: {e}")
            except subprocess.TimeoutExpired:
                log.error("autotest vlm timed out after 120s")
                return DefectVerdict(ok=False, reason="autotest vlm timed out")
            if proc.returncode != 0:
                log.error("autotest vlm exit %d: %s", proc.returncode, proc.stderr[:300] if proc.stderr else "")
            verdict = self._parse_verdict(out_dir, proc.stdout or "")
            if verdict.raw.get("contract_error"):
                if proc.returncode != 0 and not Path(out_dir, "vlm_result.json").is_file():
                    verdict.reason = f"vlm exit {proc.returncode}: {verdict.reason}"
                verdict.raw["expected"] = expected
                return verdict
            expected_exit = {"PASS": 0, "FAIL": 1, "ERROR": 2, "UNKNOWN": 3}.get(verdict.status)
            if expected_exit is not None and proc.returncode != expected_exit:
                log.error(
                    "autotest verdict exit mismatch: status=%s exit=%d expected=%d",
                    verdict.status,
                    proc.returncode,
                    expected_exit,
                )
                return DefectVerdict(
                    ok=False,
                    reason=f"verdict exit mismatch: {verdict.status} returned {proc.returncode}",
                    raw=dict(verdict.raw, artifact_status=verdict.status, expected=expected),
                )
            verdict.raw["expected"] = expected
            log.info(
                "autotest verify: status=%s ok=%s defects=%d expected=%r",
                verdict.status,
                verdict.ok,
                len(verdict.defects),
                expected,
            )
            return verdict

    def _run_vlm(self, shot_path: str, prd_path: str, out_dir: str) -> subprocess.CompletedProcess:
        cmd = [
            self.autotest_bin,
            "--config",
            self.config_path,
            "vlm",
            shot_path,
            "--prd",
            prd_path,
            "--output",
            out_dir,
        ]
        log.info("autotest vlm: %s", " ".join(cmd))
        return subprocess.run(cmd, capture_output=True, text=True, timeout=120)

    async def verify_async(self, shot_png_bytes: bytes, prd_path: str, expected: str | None = None) -> DefectVerdict:
        """R2: async wrapper — offloads the blocking verify() to a worker thread.

        verify() shells out to `fusion-autotest vlm` with subprocess.run(timeout=120),
        which blocks the event loop for up to 2 minutes if called from a coroutine.
        asyncio.to_thread lets the Agent loop keep running screenshots/clicks while
        the subprocess blocks in a worker thread.
        """
        import asyncio

        return await asyncio.to_thread(self.verify, shot_png_bytes, prd_path, expected)

    def _parse_verdict(self, out_dir: str, stdout: str) -> DefectVerdict:
        result_path = Path(out_dir) / "vlm_result.json"
        if not result_path.is_file():
            log.warning("autotest: vlm_result.json missing; stdout=%s", stdout[:200])
            return DefectVerdict(ok=False, reason="vlm_result.json missing", raw={"contract_error": True})
        try:
            data = json.loads(result_path.read_text())
        except json.JSONDecodeError as e:
            log.error("autotest: vlm_result.json parse failed: %s", e)
            return DefectVerdict(ok=False, reason=f"json parse: {e}", raw={"contract_error": True})
        if not isinstance(data, dict):
            log.error("autotest: verdict must be a JSON object")
            return DefectVerdict(ok=False, reason="verdict must be a JSON object", raw={"contract_error": True})
        if data.get("schema_version") != "1.0":
            log.error("autotest: unsupported verdict schema: %r", data.get("schema_version"))
            return DefectVerdict(ok=False, reason="unsupported or missing verdict schema", raw={"contract_error": True})
        status = data.get("status")
        if status not in {"PASS", "FAIL", "ERROR", "UNKNOWN"}:
            log.error("autotest: unrecognized verdict status: %r", status)
            return DefectVerdict(
                ok=False, reason="unrecognized or missing verdict status", raw={"contract_error": True}
            )
        defects = data.get("defects")
        if not isinstance(defects, list) or any(not isinstance(defect, dict) for defect in defects):
            log.error("autotest: verdict defects must be a list of objects")
            return DefectVerdict(
                ok=False, reason="verdict defects must be a list of objects", raw={"contract_error": True}
            )
        consistent = (status == "PASS" and not defects) or (status == "FAIL" and bool(defects))
        consistent = consistent or (status in {"ERROR", "UNKNOWN"} and not defects)
        if not consistent:
            log.error("autotest: inconsistent verdict status and defects: %s", status)
            return DefectVerdict(
                ok=False, reason=f"inconsistent verdict status and defects: {status}", raw={"contract_error": True}
            )
        error = data.get("error")
        if error is not None and not isinstance(error, str):
            log.error("autotest: verdict error must be a string or null")
            return DefectVerdict(
                ok=False, reason="verdict error must be a string or null", raw={"contract_error": True}
            )
        requirements_count = data.get("requirements_count")
        if status == "PASS" and (type(requirements_count) is not int or requirements_count < 1):
            log.error("autotest: PASS requires a positive requirements_count: %r", requirements_count)
            return DefectVerdict(
                ok=False,
                reason="PASS requires a positive requirements_count",
                raw={"contract_error": True},
            )
        ok = status == "PASS"
        return DefectVerdict(
            ok=ok,
            match=ok,
            status=status,
            reason=error or ("no defects" if ok else f"{len(defects)} defects"),
            defects=defects,
            raw={
                "requirements_count": data.get("requirements_count", 0),
                "source": data.get("source"),
                "model": data.get("model"),
                "error": error,
            },
        )
